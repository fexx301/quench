"""Read-only checks for the customer_job driver's v2 and v3 escrow transactions."""
from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from decimal import Decimal
from urllib.error import HTTPError

from eth_abi import decode
from eth_utils import keccak

from . import anchor

# Each event has one indexed field (job ID, action digest or payee).
_EVENTS = {}
for signature in (
    "JobPosted(uint256,address,bytes32,uint256,uint32)",
    "JobPosted(uint256,address,bytes32,uint256,uint32,uint32)",
    "Bonded(uint256,uint256,address,bytes32,uint256)",
    "Attested(bytes32,uint16,uint8)",
    "Accepted(uint256,uint256)",
    "Rejected(uint256,uint256)",
    "Killed(uint256,uint256,address,bytes,uint32)",
    "AuditKilled(uint256,uint256,bytes,uint32,uint256)",
    "Closed(uint256,uint256,uint256,uint256)",
    "Credited(address,uint256)",
    "Withdrawn(address,uint256)",
):
    name, args = signature[:-1].split("(")
    _EVENTS["0x" + keccak(text=signature).hex()] = name, args.split(",")


def read_receipt(tx):
    for attempt in range(4):
        try:
            return anchor._rpc("eth_getTransactionReceipt", [tx])
        except HTTPError as exc:
            if exc.code != 429 or attempt == 3:
                raise
            time.sleep(2 ** attempt)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _events(receipt, escrow):
    for log in receipt["logs"]:
        if log["address"].lower() != escrow:
            continue
        topic, key = log["topics"]
        name, types = _EVENTS[topic]
        indexed, = decode(types[:1], bytes.fromhex(key[2:]))
        yield name, indexed, decode(types[1:], bytes.fromhex(log["data"][2:]))


def verify(rec, *, v3, read=read_receipt):
    """Bind each quorum to the action executed in its final transaction. Check withdrawals
    against credits by payee, since the contract pools credits across jobs for each address."""
    escrow, jid = rec["escrow"].lower(), rec["job"]
    quorum = rec.get("quorum", 1)
    bonds = {b["idx"]: b for b in rec["bonds"].values()}
    votes, completed = defaultdict(set), set()
    credits, paid = Counter(), Counter()
    seen, bonded, decisions = set(), set(), set()
    closed = posted = False
    previous = (-1, -1)
    for label, tx in rec["txs"]:
        _require(re.fullmatch(r"0x[0-9a-fA-F]{64}", tx) and tx not in seen, "invalid or repeated transaction")
        seen.add(tx)
        receipt = read(tx)
        _require(receipt and receipt["status"] == "0x1" and receipt["transactionHash"] == tx
                 and receipt["to"].lower() == escrow, f"missing, reverted or wrong escrow: {tx}")
        order = (int(receipt["blockNumber"], 16), int(receipt["transactionIndex"], 16))
        _require(order > previous, "transactions out of order")
        previous = order
        events = list(_events(receipt, escrow))
        _require(events, f"no escrow events: {tx}")
        action = None
        for name, key, args in events:
            if name == "Attested":
                uid, count = args
                action = key
                votes[action].add(uid)
                _require(len(votes[action]) == count <= quorum, "missing or repeated quorum vote")
                if quorum > 1:
                    _require(f"(validator uid {uid}, vote {count} of {quorum})" in label, "vote label mismatch")
                continue
            if name == "Credited":
                credits[key] += args[0]
                continue
            if name == "Withdrawn":
                _require(v3 and closed and receipt["from"].lower() == key and credits[key] > 0,
                         "withdrawal without a matching credit")
                _require(label.endswith(f"withdraws {Decimal(args[0]) / 10**18:.4f} τ"), "withdrawal amount mismatch")
                paid[key] += args[0]
                continue
            _require(key == jid and not closed, "wrong job or event after close")
            if name == "JobPosted":
                _require(not posted and len(seen) == 1, "unexpected job posting")
                posted = True
            elif name == "Bonded":
                idx, _, rust_hash, _ = args
                _require(idx not in bonded and bonds[idx]["rust_sha256"] == rust_hash.hex(), "bond hash mismatch")
                bonded.add(idx)
            elif name == "Closed":
                _require(args[0] == sum(b["state"] == "Survived" for b in bonds.values()), "survivor count mismatch")
                closed = True
            else:
                idx = args[0]
                _require(idx in bonded and action not in completed and len(votes[action]) == quorum,
                         f"{name} without its quorum")
                completed.add(action)
                decisions.add((idx, name))
                if name in ("Killed", "AuditKilled"):
                    witness, cap = args[2:4] if name == "Killed" else args[1:3]
                    kill = bonds[idx]["killed"]
                    _require((witness.hex(), cap) == (kill["hex"], kill["cap"]), "on-chain witness mismatch")

    expected = set()
    for idx, bond in bonds.items():
        state = bond["state"]
        if state != "Expired":
            expected.add((idx, "Rejected" if state == "Rejected" else "Accepted"))
        if state == "Killed":
            audit = v3 and bond["killed"]["by"] == "audit"
            expected.add((idx, "AuditKilled" if audit else "Killed"))
    _require(posted and closed and bonded == set(bonds), "incomplete job history")
    _require(decisions == expected and set(votes) == completed, "missing or unrelated decisions")
    _require(not v3 or (credits and all(paid[k] >= amount for k, amount in credits.items())),
             "missing withdrawal for a credited payee")
    return f"{len(seen)} receipts, {sum(map(len, votes.values()))} votes, {len(paid)} withdrawing payees"
