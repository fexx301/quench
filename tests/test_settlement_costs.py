"""Encoding, local v5 quorum and receipt-accounting regressions."""
import json
import shutil
from pathlib import Path

import pytest
from eth_abi import encode
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak

from quench import v5
from scripts.settlement_gas import Bench, PLAN, anvil, digest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("n", [1, 2, 5, 10, 20, 31, 32])
def test_ordered_tree(n):
    ds = [digest("c", i) for i in range(n)]
    root, proofs = v5.tree(ds)
    for index, path in enumerate(proofs):
        h = keccak(bytes([0,index]) + ds[index])
        for depth, peer in enumerate(path):
            pair = peer+h if index >> depth & 1 else h+peer
            h = keccak(b"\x01"+pair)
        assert h == root
    if n > 1:
        assert v5.tree(ds[::-1])[0] != root
    for invalid in ([], [v5.ZERO], [ds[0]] * 33):
        with pytest.raises(ValueError):
            v5.tree(invalid)


def test_typed_quorum_rejects_different_domains_actions_and_repeated_signers():
    x, y = Account.create(), Account.create()

    def sign(acct, chain=31337, batch=0, action=digest("vote", 1)):
        msg = v5.ballot(chain, "0x"+"21"*20, batch, 0, action, keccak(text=acct.address))
        sig = acct.sign_message(encode_typed_data(full_message=msg)).signature
        return acct.address, msg, bytes(sig)

    one = sign(x)
    assert v5.quorum([one, sign(y)]) == v5.quorum([sign(y), one])
    for pair in ([one], [one, one], [one, sign(y, chain=945)], [one, sign(y, batch=1)],
                 [one, sign(y, action=digest("vote",2))]):
        with pytest.raises(ValueError):
            v5.quorum(pair)


def test_accumulated_credit_receipts():
    escrow, who = "0x"+"11"*20, "0x"+"22"*20
    ledger = v5.CreditLedger(escrow)

    def event(n, kind, amount):
        keys = ["0x"+keccak(text=kind).hex()]
        if kind.startswith("Credit("):
            keys.append(hex(n))
        keys.append("0x"+encode(["address"],[who]).hex())
        log = dict(address=escrow, topics=keys, data="0x"+encode(["uint256"],[amount]).hex())
        return dict(status="0x1",blockNumber=hex(n),transactionIndex="0x0",logs=[log])

    ledger.apply(event(1,"Credit(uint256,address,uint256)",120))
    ledger.apply(event(2,"Credit(uint256,address,uint256)",80))
    with pytest.raises(ValueError):
        ledger.apply(event(3,"Withdrawn(address,uint256)",80))
    assert ledger.outstanding == {who:200}
    withdrawal = event(3,"Withdrawn(address,uint256)",200)
    ledger.apply(withdrawal)
    assert not ledger.outstanding and ledger.paid == {who:200}
    with pytest.raises(ValueError):
        ledger.apply(withdrawal)


@pytest.mark.skipif(not shutil.which("forge") or not shutil.which("anvil"), reason="requires Foundry")
def test_archived_jobs_batch_on_private_anvil():
    records = [json.loads((ROOT / f"docs/jobs/{name}_multi_v4.json").read_text()) for name in ("redis","dns")]
    inputs = v5.archived_inputs(records)
    with anvil() as rpc:
        b = Bench(rpc,5)
        b.v5(2,inputs)
        assert sum(map(len,b.gas.values())) == 9
        assert sorted(b.ledger.paid.values()) == [6*10**15,6*10**15,68*10**15]
        assert not b.ledger.outstanding
    assert PLAN["targets_percent_reduction"] == [70,85]


@pytest.mark.skipif(not shutil.which("forge") or not shutil.which("anvil"), reason="requires Foundry")
def test_five_function_gas_budget():
    gas = {}
    for version in (4,5):
        with anvil() as rpc:
            b = Bench(rpc,version)
            if version == 4:
                b.v4(5,True)
            else:
                b.v5(5)
            gas[version] = sum(sum(items) for items in b.gas.values())
    assert gas[5]*100 <= gas[4]*(100-PLAN["targets_percent_reduction"][0])
