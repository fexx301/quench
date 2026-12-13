import pytest
from eth_abi import encode
from eth_utils import keccak

from quench import receipts


def test_verifies_quorum_and_withdrawals_against_contract_events():
    address = "0x" + "11" * 20
    payee = "0x" + "22" * 20
    rec = {"job": 5, "quorum": 2, "escrow": address, "txs": [],
           "bonds": {"1": {"idx": 0, "state": "Survived", "rust_sha256": "00" * 32}}}
    data = {}

    def event(name, types, values):
        sig = name + "(" + ",".join(types) + ")"
        return {"address": address, "topics": ["0x" + keccak(text=sig).hex(),
                "0x" + encode(types[:1], values[:1]).hex()], "data": "0x" + encode(types[1:], values[1:]).hex()}

    def tx(label, *logs):
        h = f"0x{len(data):064x}"
        data[h] = {"status": "0x1", "from": payee, "to": address, "transactionHash": h,
                   "logs": logs, "blockNumber": hex(len(data)), "transactionIndex": "0x0"}
        rec["txs"].append((label, h))

    u, a, b = "uint256", "address", "bytes32"
    tx("post", event("JobPosted", [u, a, b, u, "uint32", "uint32"], [5, payee, bytes(32), 20, 60, 20]))
    tx("bond", event("Bonded", [u, u, a, b, u], [5, 0, payee, bytes(32), 1]))
    vote = lambda uid, n: event("Attested", [b, "uint16", "uint8"], [bytes(32), uid, n])
    tx("(validator uid 0, vote 1 of 2)", vote(0, 1))
    tx("(validator uid 3, vote 2 of 2)", vote(3, 2), event("Accepted", [u, u], [5, 0]))
    tx("close", event("Closed", [u]*4, [5, 1, 18, 2]), event("Credited", [a, u], [payee, 19]))
    tx("key withdraws 0.0000 τ", event("Withdrawn", [a, u], [payee, 19]))

    def verify(txs):
        return receipts.verify(dict(rec, txs=txs), v3=True, read=data.get)

    txs = rec["txs"]
    assert "2 votes" in verify(txs)
    for bad in (txs[:2] + txs[3:], txs[:-1], txs + txs[-1:],
                txs[:-1] + [("key withdraws 1.0000 τ", txs[-1][1])]):
        with pytest.raises(ValueError):
            verify(bad)
    data[txs[2][1]]["status"] = "0x0"
    with pytest.raises(ValueError, match="reverted"):
        verify(txs)
