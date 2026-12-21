import copy
import json
import shutil

import pytest
from eth_utils import keccak

from quench import dns_batch as dns, v5, v5_cert
from scripts import v5_dns


def test_dns_sources_match_three_archived_survivors():
    items = dns.material()
    c, rust = dns.roots(items)
    assert c.hex() == "a2c762b376eac586ba0e77ef9d4ed184038789987d8f4da23a0215441ef9ef46"
    assert rust.hex() == "0bc61ae38adadec23df78a0e143692e632b350dafb211edd3cc44d21b6bc5906"
    assert dns.roots(items[::-1]) != (c, rust)
    modules = dns.review(items, "0x" + "01" * 32)
    assert len(set(modules)) == 3
    with pytest.raises(ValueError, match="DNS review failed"):
        dns.review([(items[0][0], dns.CONTROL, items[0][2])], "0x" + "01" * 32)


@pytest.mark.skipif(not shutil.which("forge") or not shutil.which("anvil"), reason="requires Foundry")
def test_v5_batch_on_anvil_and_signed_replay():
    with v5_dns.anvil() as rpc:
        chain = v5_dns.Local(rpc)
        record = v5_dns.settle(chain)
        assert record["chain_id"] == 31337
        assert len(record["transactions"]) == 9
        assert sum(record["paid"].values()) == 3 * (dns.BOND + dns.FEE)
        assert int(rpc("eth_getBalance", [record["escrow"], "latest"]), 16) == 0
        for index, field in enumerate(("c_root", "rust_root")):
            leaves = [dns.sha(pair[index]) for pair in dns.material()]
            root, paths = v5.tree(leaves)
            assert root.hex() == record[field]
            for i, path in enumerate(paths):
                result = chain.bench.call(
                    "verifyLeaf(bytes32,uint8,uint8,bytes32,bytes32[])", root, 3, i, leaves[i], path
                )
                assert int(result, 16) == 1
    assert len(record["responses"]) == 3
    assert dns.coverage(dns.material(), record).hex() == record["evidence"]
    for mutate in (
        lambda r: r["responses"]["1"].pop("5"),
        lambda r: r["responses"]["0"]["2"].update(returned=r["end"]),
        lambda r: r.update(caller=r["hotkeys"]["2"]),
        lambda r: r.update(batch=1),
        lambda r: r["responses"]["2"]["5"]["transcript"].update(response="{}"),
    ):
        bad = copy.deepcopy(record)
        mutate(bad)
        with pytest.raises(ValueError):
            dns.coverage(dns.material(), bad)
    assert not v5_cert.check(record)[0][1]


def test_gas_guard_before_signing(monkeypatch):
    transport = object.__new__(v5_dns.Live)
    transport.state = {"transactions": {}}
    transport.addresses = v5_dns.ADDRESSES
    transport.receipts = {}
    transport.cost = v5_dns.GAS_LIMIT - 1
    calls = []

    def rpc(method, params):
        calls.append(method)
        return {"eth_chainId": hex(945), "eth_estimateGas": hex(21000), "eth_gasPrice": hex(10**10)}[method]

    transport.rpc = rpc
    monkeypatch.setattr(v5_dns.v4_live, "wallet", lambda _: pytest.fail("should not load signer"))
    with pytest.raises(ValueError, match="gas ceiling"):
        transport.send("fund", "breaker", transport.addresses["customer"], "0x", v5_dns.FUND)
    assert "eth_sendRawTransaction" not in calls


def test_resume_checks_original_hash_and_never_sends_again(monkeypatch):
    transport = object.__new__(v5_dns.Live)
    sender = v5_dns.ADDRESSES["breaker"]
    customer = v5_dns.ADDRESSES["customer"]
    original = dict(sender=sender, target=customer, value=v5_dns.FUND, data_hash=keccak(hexstr="0x").hex())
    transport.state = {"transactions": {"fund": dict(hash="0x01", request=original)}}
    transport.addresses = v5_dns.ADDRESSES
    transport.receipts = {}
    transport.cost = 0

    def rpc(method, params):
        assert method == "eth_chainId"
        return hex(945)

    transport.rpc = rpc

    def receipt(tx):
        assert tx == "0x01"
        return {"gasUsed": hex(21000), "effectiveGasPrice": hex(10**10), "blockNumber": "0x01"}

    monkeypatch.setattr(v5_dns.v4_testnet, "receipt", receipt)
    transport.send("fund", "breaker", customer, "0x", v5_dns.FUND)
    transport.send("fund", "breaker", customer, "0x", v5_dns.FUND)
    assert transport.cost == 21000 * 10**10
    with pytest.raises(ValueError, match="journal mismatch"):
        transport.send("fund", "breaker", customer, "0x", v5_dns.FUND + 1)


def test_v5_pinned_creation_and_contract_profile():
    assert keccak(hexstr=v5_dns.creation()).hex() == v5_cert.DEPLOYMENT["creation_keccak256"]
    assert v5_cert.ROLES == v5_dns.ADDRESSES
    assert v5_cert.GAS_CAP == v5_dns.GAS_LIMIT
    assert v5_cert.VALUES["fund"] == v5_dns.FUND


def test_completed_dns_batch_certificate():
    record = json.loads((dns.ROOT / "docs/jobs/dns_batch_v5.json").read_text())
    assert "3 DNS functions" in v5_cert.offline(record)
    assert len(record["transactions"]) == 11
    assert record["gas_wei"] <= 125 * 10**15
    assert record["settlement_gas"] == 7_582_619
    assert record["gas"]["close"] == 6_730_778
    assert record["settlement_gas"] > 3 * 1_628_939
    assert sum(record["paid"].values()) == 3 * (dns.FEE + dns.BOND)
    assert record["receipts"]["post"]["blockHash"] != record["salt"]
    assert len({t["hash"] for t in record["transactions"].values()}) == 11
    from neurons import dashboard

    row = next(
        j for j in dashboard._load_customer_jobs(dns.ROOT / "docs/jobs") if j["name"] == "dns_batch_v5"
    )
    assert len(row["steps"]) == 9 and row["steps"][-1][0] == "Withdrawn"
    assert row["steps"][0][2] == record["transactions"]["post"]["hash"]


def test_dns_batch_rejects_inconsistent_evidence():
    original = json.loads((dns.ROOT / "docs/jobs/dns_batch_v5.json").read_text())
    for mutate in (
        lambda r: r.update(chain_id=1),
        lambda r: r.update(salt="0x" + "10" * 32),
        lambda r: r.update(rust_root="00" * 32),
        lambda r: r["modules"].reverse(),
        lambda r: r["votes"]["review"][0].__setitem__(2, "11" * 32),
        lambda r: r["votes"]["coverage"].reverse(),
        lambda r: r["responses"]["1"]["2"]["transcript"].update(response="{}"),
        lambda r: r["payees"].reverse(),
        lambda r: r.update(paid={}),
        lambda r: r.update(gas_wei=0),
        lambda r: r["transactions"]["bond"]["request"].update(value=1),
        lambda r: r["receipts"]["withdraw-breaker"].update(logs=[]),
        lambda r: r["receipts"]["review"].update(status="0x0"),
    ):
        bad = copy.deepcopy(original)
        mutate(bad)
        assert v5_cert.check(bad)[0][1] is False
