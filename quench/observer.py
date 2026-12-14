"""Independent v3 validation. A proposal carries source material, never signing instructions."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

from eth_abi import encode
from eth_utils import keccak, to_checksum_address

from . import anchor, escrow_poller as chain, job, judge, receipts, round as rnd

ESCROW = job.ESCROW_V3_Q2
SIGNATURES = {"accept": "uint256,uint256", "reject": "uint256,uint256",
              "kill": "uint256,uint256,address,bytes,uint32", "auditKill": "uint256,uint256,bytes,uint32"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def call_data(action, args):
    types = SIGNATURES[action]
    return chain._sel(f"{action}({types})") + encode(types.split(","), args).hex()


def rpc_number(method, args=()):
    return int(anchor._rpc(method, list(args)), 16)


def check_network():
    require(rpc_number("eth_chainId") == 945, "Bittensor EVM testnet required")
    require(int(chain._eth_call(ESCROW, chain._sel("quorum()")), 16) == 2, "wrong quorum")


def bond_salt(jid, hashes):
    """A fixed cohort, all on-chain bonds. Neither driver nor voter picks the block."""
    require(isinstance(hashes, list), "missing bond receipts")
    count = int(chain._eth_call(ESCROW, chain.SEL_BOND_COUNT + chain._u256(jid)), 16)
    require(0 < count == len(hashes) <= 64, "incomplete bond list")
    indices, last = set(), 0
    for tx in hashes:
        require(re.fullmatch(r"0x[0-9a-fA-F]{64}", tx), "bad receipt hash")
        rec = anchor.read_transaction(tx, receipt=True)
        require(rec and rec["status"] == "0x1" and rec["transactionHash"] == tx, "unconfirmed bond")
        for name, key, fields in receipts._events(rec, ESCROW.lower()):
            if name == "Bonded" and key == jid:
                indices.add(fields[0])
                last = max(last, int(rec["blockNumber"], 16))
    require(indices == set(range(count)), "bond receipts do not cover job")
    block = anchor._rpc("eth_getBlockByNumber", [hex(last + 1), False])
    if not block:
        raise BlockingIOError("waiting for the next EVM block")
    require(int(block["number"], 16) == last + 1 and re.fullmatch(r"0x[0-9a-fA-F]{64}", block["hash"]),
            "invalid EVM salt block")
    return {"block": last + 1, "hash": block["hash"]}


def evaluate(proposal, material, state, bond, salt, height, beneficiary):
    """Recreate gate, hidden cases and witness verdict using operator-owned C and examples."""
    jid, idx, action = proposal["job"], proposal["idx"], proposal["action"]
    require(proposal["escrow"] == ESCROW and state["job_id"] == jid and bond["idx"] == idx,
            "wrong escrow, job or bond")
    require(not state["closed"] and (action not in ("accept", "reject") or height < state["deadline"]),
            "closed job or expired admission")
    require(proposal["salt"] == salt, "salt mismatch")
    c = (material / "job.c").read_text()
    examples = job.load_examples((material / "examples.txt").read_text())
    rust = proposal["rust"]
    require("0x" + hashlib.sha256(c.encode()).hexdigest() == state["c_hash"], "C hash mismatch")
    require("0x" + hashlib.sha256(rust.encode()).hexdigest() == bond["rust_hash"], "Rust hash mismatch")
    require(0 < len(examples) < job.HIDDEN_TESTS and all(0 <= c <= 4096 and len(d) <= 4096 for d,c in examples)
            and [[d.hex(), cap] for d, cap in examples] == proposal["examples"], "examples mismatch")
    cases = job.hidden_tests(c, examples, salt["hash"])
    require(len(cases) == job.HIDDEN_TESTS, "incomplete test set")
    gate, fail = job.run_tests(c, rust, cases)
    passed = gate.code == judge.ACCEPTED and not fail
    if action in ("accept", "reject"):
        require(bond["state"] == "Bonded", "bond no longer awaiting review")
        decision = "accept" if passed else "reject"
        require(action == decision, f"independent result is {decision}")
        return call_data(decision, [jid, idx])
    require(passed and bond["state"] == "Accepted", "bond is not an accepted candidate")
    end = bond["accepted_at"] + state["window"]
    kill = proposal["witness"]
    require(job._replay_kill(c, rust, kill), "witness did not reproduce")
    data, cap = bytes.fromhex(kill["hex"]), kill["cap"]
    if action == "kill":
        require(height < end, "break window over")
        require(beneficiary and beneficiary.lower() == proposal["breaker"].lower(), "unapproved breaker payee")
        return call_data(action, [jid, idx, beneficiary, data, cap])
    require(action == "auditKill" and end <= height < end + state["audit_window"], "outside audit window")
    target = f"{jid}:{proposal['uid']}"
    tid = f"job{jid}"
    hits = rnd.audit([{"id": target, "task_id": tid, "rust": rust}], {tid: SimpleNamespace(c_src=c)},
                     salt["hash"], corpus=examples)
    require(hits.get(target) == (kill["hex"], cap), "audit did not reproduce")
    return call_data(action, [jid, idx, data, cap])


def validate(proposal, material, beneficiary):
    jid, idx = proposal["job"], proposal["idx"]
    require(type(jid) is int and jid >= 0 and type(idx) is int and 0 <= idx < 64, "invalid job or bond")
    state = chain.read_job(ESCROW, jid)
    bond = chain.read_bond(ESCROW, jid, idx)
    salt = bond_salt(jid, proposal["bond_txs"])
    return evaluate(proposal, material, state, bond, salt, rpc_number("eth_blockNumber"), beneficiary)


def send_vote(account, data):
    """Only locally constructed, zero-value calls on testnet. No key in command arguments."""
    check_network()
    tx = {"from": account.address, "to": ESCROW, "data": data, "value": "0x0"}
    gas = rpc_number("eth_estimateGas", [tx])
    require(gas <= 1500000, "gas estimate too high")
    signed = account.sign_transaction({"chainId": 945, "value": 0, "to": to_checksum_address(ESCROW),
        "data": data, "gas": gas * 12 // 10, "gasPrice": rpc_number("eth_gasPrice"),
        "nonce": rpc_number("eth_getTransactionCount", [account.address, "pending"])})
    return anchor._rpc("eth_sendRawTransaction", ["0x" + signed.raw_transaction.hex()])


def atomic(path, data):
    import tempfile
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(data, f, sort_keys=True)
    Path(f.name).replace(path)


def proposal_for(st, sig, args):
    jid, idx, *rest = args
    uid = next(u for u, b in st["bonds"].items() if b["idx"] == idx)
    proposal = dict(job=jid, escrow=st["escrow"], idx=idx, uid=uid, action=sig.split("(")[0],
                    examples=st["examples"], salt=st["salt"], rust=st["translations"][uid],
                    bond_txs=st["bond_txs"])
    if rest:
        proposal["witness"] = dict(hex=rest[-2].removeprefix("0x"), cap=rest[-1])
        if len(rest) == 3:
            proposal["breaker"] = rest[0]
        rest[-2] = bytes.fromhex(proposal["witness"]["hex"])
    return proposal, call_data(proposal["action"], [jid, idx, *rest])


def request_id(proposal):
    return hashlib.sha256(json.dumps(proposal, sort_keys=True).encode()).hexdigest()


def collect(folder, proposal, data, timeout=240):
    """Driver only publishes material and verifies receipts. Responses can arrive in either order."""
    folder.mkdir(parents=True, exist_ok=True)
    key = request_id(proposal)
    atomic(folder / f"{key}.request", proposal)
    deadline = time.monotonic() + timeout
    votes = {}
    while time.monotonic() < deadline:
        for file in sorted(folder.glob(f"{key}.*.vote")):
            tx = json.loads(file.read_text())["tx"]
            require(re.fullmatch(r"0x[0-9a-fA-F]{64}", tx), "bad vote transaction hash")
            if any(t == tx for _, t in votes.values()):
                continue
            receipt = anchor.read_transaction(tx, receipt=True)
            if not receipt:
                continue
            obj = anchor.read_transaction(tx)
            require(receipt["status"] == "0x1" and obj["to"].lower() == ESCROW.lower() and
                    obj["input"].lower() == data.lower(), "vote does not match request")
            for name, _, args in receipts._events(receipt, ESCROW.lower()):
                if name == "Attested":
                    uid, n = args
                    votes[n] = uid, tx
            if set(votes) == {1, 2} and votes[1][0] != votes[2][0]:
                return [votes[1], votes[2]]
        time.sleep(3)
    raise TimeoutError("independent votes incomplete, preserve the record and mailbox for resume")


def scan(folder, jid, material, beneficiary=None, account=None):
    check_network()
    state = chain.read_job(ESCROW, jid)
    if state["closed"]:
        print(f"job {jid} closed, no votes", flush=True)
        return
    for request in sorted(folder.glob("*.request")):
        try:
            require(request.stat().st_size < 2_000_000, "oversized request")
            p = json.loads(request.read_text())
            if p["job"] != jid:
                continue
            key = request_id(p)
            require(key == request.stem, "request digest mismatch")
            who = account.address if account else "observer"
            response = folder / f"{key}.{who}.vote"
            if account and response.exists():
                continue
            if account:
                # Persist one intent per action and bond outside the shared mailbox.
                # Alternate encodings or a removed response file cannot trigger another send.
                journal = anchor.KEYS.parent / "quench-votes"
                journal.mkdir(mode=0o700, exist_ok=True)
                require(p["action"] in SIGNATURES and type(p["idx"]) is int, "bad action")
                phase = "admission" if p["action"] in ("accept", "reject") else "kill"
                intent = journal / f"{who}-{jid}-{p['idx']}-{phase}.json"
                if intent.exists():
                    saved = json.loads(intent.read_text())
                    if saved["key"] == key and saved.get("tx"):
                        atomic(response, {"tx":saved["tx"]})
                    continue
            data = validate(p, material, beneficiary)
            print(f"job {jid} bond {p['idx']} verified {p['action']}", flush=True)
            if account:
                with intent.open("x") as f:
                    json.dump({"key":key}, f)
                tx = send_vote(account, data)
                atomic(intent, {"key":key, "tx":tx})
                atomic(response, {"tx": tx})
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            print(f"no vote for {request.stem[:12]} ({type(exc).__name__})", flush=True)


def main(args):
    from .v4_cert import ESCROW as V4, RUNTIME
    version = getattr(args, "version", "all")
    require(not args.mailbox or version != "4", "use v4-review for v4 proposals")
    account = None
    if args.sign:
        from eth_account import Account
        require(anchor.RPC == "https://test.chain.opentensor.ai", "signing uses only the testnet RPC")
        key = json.loads(anchor.KEYS.read_text())
        require(set(key) == {args.sign}, "use an isolated account with only the selected test role")
        account = Account.from_key(key[args.sign]["private_key"])
        del key
    if args.mailbox:
        require(args.job is not None and args.job >= 0 and args.material is not None and args.mailbox.is_dir(),
                "a job number, local material directory and existing mailbox are required")
    else:
        require(account is None, "signing requires a mailbox")
    while True:
        try:
            if args.mailbox:
                scan(args.mailbox, args.job, args.material, args.breaker, account)
            else:
                require(rpc_number("eth_chainId") == 945, "wrong network")
                for label, addr in (("4", V4), ("3", ESCROW)):
                    if version not in (label,"all"):
                        continue
                    if label == "4":
                        require(keccak(hexstr=anchor._rpc("eth_getCode",[addr,"latest"])).hex() == RUNTIME,
                                "wrong v4 runtime")
                    require(int(chain._eth_call(addr,chain._sel("quorum()")),16)==2,"wrong quorum")
                    count = int(chain._eth_call(addr, chain.SEL_JOB_COUNT), 16)
                    print(f"testnet 692 · escrow v{label} · quorum 2 · {count} jobs", flush=True)
                    for jid in range(max(0, count - 16), count):
                        state = chain.read_job(addr, jid)
                        print(f"job {jid} · {'closed' if state['closed'] else 'open'} · {state['c_hash']}", flush=True)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"monitor unavailable ({type(exc).__name__})", flush=True)
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(10 if args.mailbox else 60)
