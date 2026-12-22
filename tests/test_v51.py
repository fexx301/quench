"""V5.1 client, historical simulations and gas accounting, no live operations."""

import json
from pathlib import Path

from eth_abi import encode
import pytest

from quench import v5
from scripts import v5_stake_read as probe

ROOT = Path(__file__).resolve().parents[1]


def test_staking_simulation_is_a_read_only_contract_creation():
    def read(method, params):
        tx, block = params
        assert method == "eth_call" and block == hex(probe.BLOCK)
        assert "to" not in tx and tx["value"] == hex(5 * 10**15)
        return (
            "0x"
            + encode(
                ["bool", "uint256", "uint256", "uint256"], [True, 5 * 10**15, 2_900_000 * 10**9, 78999]
            ).hex()
        )

    row = probe.simulate("0x01", probe.BLOCK, 2_100_000, 200000, read=read)
    assert row["call_success"] and row["debit_wei"] == 2_100_000 * 10**9


def test_v51_typed_domain_does_not_change_v5():
    args = (31337, "0x" + "21" * 20, 0, 0, bytes(32), bytes(32))
    assert v5.ballot(*args)["domain"]["version"] == "5"
    assert v5.ballot(*args, version="5.1")["domain"]["version"] == "5.1"
    with pytest.raises(ValueError):
        v5.ballot(*args, version="foo")


def test_recorded_staking_threshold_and_separate_flush():
    groups = {}
    for line in (ROOT / "docs/v51-staking.jsonl").read_text().splitlines():
        item = json.loads(line)
        if "block" in item:
            assert item["chain_id"] == 945 and item["netuid"] == 692
            rows = groups[item["block"]] = {}
        else:
            rows[item["rao"], item["allowance"]] = item
    assert sorted(groups) == [8708853, 8708923]
    for rows in groups.values():
        assert len(rows) == 10
        for (rao, gas), row in rows.items():
            if rao <= 2_000_000:
                assert not row["call_success"] and row["debit_wei"] == 0 and row["call_gas"] >= gas
            else:
                assert row["call_success"] and row["debit_wei"] == rao * 10**9 and row["call_gas"] < gas
    meta, sim = [json.loads(line) for line in (ROOT / "docs/v51-historical.jsonl").read_text().splitlines()]
    assert meta["block"] == probe.BLOCK
    assert sim["pending_before"] == sim["debit_wei"] == 2_100_000 * 10**9
    assert sim["pending_after"] == 0 and sim["close_inner_gas"] < 500_000
    assert (
        sim["translator_credit"] + sim["first_breaker_credit"] + sim["second_breaker_credit"] == 327 * 10**14
    )


def test_v51_local_receipt_totals():
    sample = json.loads((ROOT / "docs/v51-local.json").read_text())
    assert sample["chain_id"] == 31337 and len(sample["batches"]) == 7
    for i, row in enumerate(sample["batches"]):
        assert row["batch"] == i and row["pending_wei"] == (i + 1) * 300_000 * 10**9
        assert row["settlement_gas"] == sum(row["gas"].values())
        assert len(row["gas"]) == 9 and row["gas"]["close"] < 500000
    assert sample["settlement_gas"] == sum(r["settlement_gas"] for r in sample["batches"])


def test_comparison_caps_and_destinations():
    from scripts import v51_dns as pilot
    from quench import v5_cert
    from eth_utils import keccak

    chain = object.__new__(pilot.Candidate)
    chain.state = {"transactions": {}, "escrow": v5_cert.POOLED.escrow, "runtime": pilot.RUNTIME}
    chain.addresses = v5_cert.ROLES
    assert chain.gas_limit == 60 * 10**15
    assert pilot.TOP_UP == 18 * 10**14
    assert keccak(hexstr=pilot.base.creation("5.1")).hex() == pilot.INIT
    args = ("flush", "breaker", chain.state["escrow"], pilot.TOP_UP, v5.encode_call("flushStake()"))
    chain.validate_intent(*args)
    for idx, wrong in [
        (0, "extra"),
        (1, "customer"),
        (2, "0x" + "cd" * 20),
        (3, pilot.TOP_UP + 1),
        (4, "0x"),
    ]:
        altered = list(args)
        altered[idx] = wrong
        with pytest.raises(ValueError):
            chain.validate_intent(*altered)


def test_deployment_profiles_and_observed_accounting():
    from quench import v5_cert
    from scripts import v51_dns as pilot
    from neurons import dashboard

    profile = v5_cert.POOLED
    assert profile.escrow != v5_cert.ESCROW and profile.version == "5.1"
    assert profile.values["flush"] == pilot.TOP_UP and profile.gas_cap == pilot.Candidate.gas_limit
    assert profile.deployment["runtime_keccak256"] == pilot.RUNTIME
    assert profile.deployment["creation_keccak256"] == pilot.INIT
    record = json.loads((ROOT / "docs/jobs/dns_batch_v51.json").read_text())
    assert v5_cert.profile(record) is profile
    assert "2100000000000000 wei staked" in v5_cert.offline(record)
    assert len(record["receipts"]) == 12 and record["gas"]["flush"] > 0
    assert record["settlement_gas"] == sum(record["gas"][k] for k in profile.steps[2:])
    assert record["gas_wei"] <= profile.gas_cap
    assert sum(record["paid"].values()) == 327 * 10**14
    assert record["paid"][v5_cert.ROLES["translator"]] == 321 * 10**14
    rows = {r["name"]: r for r in dashboard._load_customer_jobs(ROOT / "docs/jobs")}
    assert len(rows["dns_batch_v51"]["steps"]) == 10
    assert rows["dns_batch_v51"]["steps"][6][2] == record["transactions"]["flush"]["hash"]
    assert len(rows["dns_batch_v5"]["steps"]) == 9


def test_v51_replay_rejects_changed_subsidy_signers_and_payouts():
    import copy
    from quench import v5_cert

    original = json.loads((ROOT / "docs/jobs/dns_batch_v51.json").read_text())
    for alter in (
        lambda rec: rec.update(kind="v5-dns"),
        lambda rec: rec.update(escrow=v5_cert.ESCROW),
        lambda rec: rec.update(runtime=v5_cert.DEPLOYMENT["runtime_keccak256"]),
        lambda rec: rec["transactions"]["flush"]["request"].update(value=0),
        lambda rec: rec["receipts"]["flush"].update(logs=[]),
        lambda rec: rec["receipts"]["close"].update(logs=[]),
        lambda rec: rec["votes"]["review"].reverse(),
        lambda rec: rec["votes"]["coverage"][1].__setitem__(2, "00" * 32),
        lambda rec: rec["responses"]["2"].pop("2"),
        lambda rec: rec.update(paid={}),
        lambda rec: rec.update(settlement_gas=rec["settlement_gas"] - rec["gas"]["flush"]),
    ):
        altered = copy.deepcopy(original)
        alter(altered)
        assert not v5_cert.check(altered)[0][1]


def test_v51_report_matches_both_certificates():
    from scripts.v51_report import report

    docs = ROOT / "docs/jobs"
    a, b = (json.loads((docs / f"dns_batch_v{version}.json").read_text()) for version in ("5", "51"))
    assert report(a, b) == (docs / "dns_batch_v51.md").read_text()
    with pytest.raises(ValueError):
        report(b, a)
