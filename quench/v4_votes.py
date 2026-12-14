"""Rebuild v4 ballots from operator-approved material, miner signatures and contract state."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from bittensor_core import Keypair
from eth_utils import keccak, to_checksum_address

from . import anchor, build, coverage, escrow_poller as ep, job, judge, protocol, round as rnd
from .v4_cert import exchange
from .v4_jobs import META, RUNTIME, plan, bond_index, data, material, posted_id, receipt_event, require, sha


def task_id(plan, jid):
    return f"v4:{plan['chain_id']}:{plan['escrow']}:{jid}"


def translation(proof, caller, miner, task, source):
    request, commit = exchange(proof["commit"], "/commit", miner, caller)
    require(request == dict(task_id=task, c_src=source), "wrong translation request")
    request, reveal = exchange(proof["reveal"], "/reveal", miner, caller)
    rust = reveal["rust"]
    require(request == dict(task_id=task) and isinstance(rust, str) and rust and
            commit["commit"] == protocol.commitment(rust, miner, task), "wrong translation reveal")
    return rust


def collect(task, c_src, caller, miners):
    """Wait for the whole cohort to commit before requesting any reveal."""
    proofs = {}
    for uid, (url, hk) in miners.items():
        proof = proofs[str(uid)] = {"commit": {}, "reveal": {}}
        response = protocol.call(url, "/commit", dict(task_id=task, c_src=c_src), caller, hk,
                                 timeout=600, transcript=proof["commit"])
        require(response.get("commit"), f"no commitment from UID {uid}")
    for uid, (url, hk) in miners.items():
        proof = proofs[str(uid)]
        protocol.call(url, "/reveal", dict(task_id=task), caller, hk, transcript=proof["reveal"])
        translation(proof, caller.ss58_address, hk, task, c_src)
    return proofs


def assignment(task, source, examples, rust, control, block_hash):
    targets = {"paid": rust}
    if control is not None:
        require(build.compile_rust(control) != build.compile_rust(rust), "control duplicates paid module")
        targets["control"] = control
    public, back = rnd.blind(targets, block_hash)
    item = dict(task_id=task, c_src=source, examples=[[d.hex(), c] for d, c in examples], targets=public)
    return dict(jobs=[item], block_hash=block_hash, budget_s=10), back


def check_response(transcript, caller, hotkey, task, source, examples, rust, control, block_hash):
    req, response = exchange(transcript, "/break", hotkey, caller)
    expected, back = assignment(task, source, examples, rust, control, block_hash)
    require(req == expected, "breaker request does not match job")
    hits = {}
    for witness in response["witnesses"]:
        label = back[witness["target"]]
        if job._replay_kill(source, rust if label == "paid" else control, witness):
            hits.setdefault(label, (witness["hex"], witness["cap"]))
    return hits


class Reviewer:
    """All constructor inputs belong to the validator. Requests never select an RPC or contract."""

    def __init__(self, rpc, plan, runtime, jid, source, examples, caller, control=None):
        require(sha(source) == plan["c_sha256"] and sha(examples) == plan["examples_sha256"],
                "unapproved input files")
        self.rpc, self.p, self.runtime = rpc, plan, runtime
        self.jid, self.escrow = jid, plan["escrow"]
        self.c, self.examples = source, material(source, examples)
        self.task = task_id(plan, jid)
        self.caller, self.control = caller, control
        self.customer = plan["participants"][0]["address"]
        self.roles = {role: {m["uid"]: m["address"] for m in plan["participants"] if m["role"] == role}
                      for role in ("translator", "breaker", "validator")}

    def block_hash(self, n):
        return self.rpc("eth_getBlockByNumber", [hex(n), False])["hash"]

    def call(self, address, sig, *args):
        return self.rpc("eth_call", [{"to": address, "data": data(sig, *args)}, "latest"])

    def hotkey(self, role, uid):
        require(type(uid) is int and uid in self.roles[role], "unapproved miner")
        addr = self.roles[role][uid]
        value = self.call(self.escrow, "minerUid(address,uint8)", addr, 1 if role == "translator" else 2)
        require(int(value, 16) == uid, "wrong miner association")
        raw = self.call(META, "getHotkey(uint16,uint16)", self.p["netuid"], uid)
        require(int(raw, 16) != 0, "missing registered hotkey")
        return Keypair(public_key=bytes.fromhex(raw[2:])).ss58_address

    def receipt(self, tx, sender):
        rec = self.rpc("eth_getTransactionReceipt", [tx])
        require(rec and rec["transactionHash"] == tx and to_checksum_address(rec["from"]) == sender,
                "missing receipt or wrong sender")
        return rec

    def validate(self, request, voter):
        """Return the only acceptable calldata for this vote and a one-vote journal slot."""
        jid, idx, uid = self.jid, request["idx"], request["uid"]
        require(type(request["job"]) is int and request["job"] == jid and request["escrow"] == self.escrow and
                type(idx) is int and 0 <= idx < 64, "wrong job or index")
        require(int(self.rpc("eth_chainId", []), 16) == self.p["chain_id"], "wrong chain")
        code = self.rpc("eth_getCode", [self.escrow, "latest"])
        require(keccak(hexstr=code).hex() == self.runtime, "wrong runtime")
        require(int(self.call(self.escrow, "quorum()"),16) == len(self.roles["validator"]), "wrong quorum")
        voter_uid = int(self.call(self.escrow, "validatorUid(address)", voter), 16)
        require(self.roles["validator"].get(voter_uid) == voter, "wrong validator")
        lookup = lambda method, args, url: self.rpc(method, args)
        state = ep.read_job(self.escrow, jid, rpc_fn=lookup)
        bond = ep.read_bond(self.escrow, jid, idx, rpc_fn=lookup)
        post = self.receipt(request["post"], self.customer)
        require(posted_id(self.p, post) == jid and not state["closed"] and
                state["deadline"] == int(post["blockNumber"], 16) + self.p["ttl"] and
                state["c_hash"] == "0x" + sha(self.c), "incorrect job state")
        rust = translation(request["proof"], self.caller, self.hotkey("translator", uid), self.task, self.c)
        sender = self.roles["translator"][uid]
        source_hash = bytes.fromhex(sha(rust))
        commitment = coverage.bond_commitment(self.p["chain_id"], self.escrow, jid, sender,
                                              source_hash, bytes.fromhex(request["nonce"]))
        bonded = self.receipt(request["bond"], sender)
        disclosed = self.receipt(request["disclose"], sender)
        require(bond_index(self.p, jid, sender, commitment, bonded) == idx and
                receipt_event(disclosed, self.escrow, "Disclosed(uint256,uint256,bytes32)") ==
                (jid, (idx, source_hash)), "bond disclosure mismatch")
        require(bond["rust_hash"] == "0x"+source_hash.hex() and bond["translator"].lower() == sender.lower()
                and bond["amount_wei"] == self.p["bond_wei"], "bond does not match miner")
        review = state["deadline"] + 32
        require(int(bonded["blockNumber"], 16) < state["deadline"] <=
                int(disclosed["blockNumber"], 16) < review, "wrong disclosure phase")
        now = int(self.rpc("eth_blockNumber", []), 16)
        require(now >= review, "review has not opened")
        salt = self.block_hash(review)
        cases = job.hidden_tests(self.c, self.examples, salt)
        require(len(cases) == job.HIDDEN_TESTS, "incomplete comparison set")
        gate, fail = job.run_tests(self.c, rust, cases)
        passed = gate.code == judge.ACCEPTED and fail is None
        action = request["action"]
        if action in ("acceptModule", "reject"):
            require(bond["state"] == "Bonded" and now+1 < review+32, "admission closed")
            require((action == "acceptModule") == passed, "incorrect admission decision")
            if passed:
                module = hashlib.sha256(build.compile_rust(rust)).digest()
                result = data("acceptModule(uint256,uint256,bytes32)", jid, idx, module)
            else:
                result = data("reject(uint256,uint256)", jid, idx)
            return result, f"admission-{idx}"

        require(passed and bond["state"] == "Accepted", "not an accepted bond")
        start = bond["accepted_at"]
        end = start + self.p["window"]
        if action == "kill":
            require(now+1 < end, "breaker window closed")
        else:
            require(action in ("auditKill", "attestCoverage") and end <= now and
                    now+1 < end+self.p["audit"], "audit window closed")
            entry = dict(id=f"{jid}:{uid}", task_id=self.task, rust=rust)
            findings = rnd.audit([entry], {self.task: SimpleNamespace(c_src=self.c)}, salt, corpus=self.examples)
            if action == "auditKill":
                require(entry["id"] in findings, "audit did not reproduce")
                hx, cap = findings[entry["id"]]
                return data("auditKill(uint256,uint256,bytes,uint32)", jid, idx, bytes.fromhex(hx), cap), f"kill-{idx}"
            require(not findings and self.control is not None, "no audited survivor or approved control")

        require(1 <= len(request["responses"]) <= self.p["window"], "invalid evidence count")
        rows = []
        identities = {}
        for attempt in request["responses"]:
            n, breaker = attempt["block"], attempt["uid"]
            require(type(n) is int and start <= n < end and n <= now, "response outside window")
            require(type(breaker) is int, "invalid breaker UID")
            if breaker not in identities:
                identities[breaker] = self.hotkey("breaker", breaker)
            hits = check_response(attempt["transcript"], self.caller, identities[breaker], self.task,
                                  self.c, self.examples, rust, self.control, self.block_hash(n))
            if action == "kill":
                require(len(request["responses"]) == 1 and "paid" in hits, "invalid break")
                hx, cap = hits["paid"]
                payee = self.roles["breaker"][breaker]
                return data("kill(uint256,uint256,address,bytes,uint32)", jid, idx, payee,
                            bytes.fromhex(hx), cap), f"kill-{idx}"
            require("paid" not in hits and "control" in hits, "invalid coverage evidence")
            hx, cap = hits["control"]
            rows.append(dict(block=n, uid=breaker, hex=hx, cap=cap, canary=self.control))
        require(action == "attestCoverage" and rows, "missing evidence")
        root, payees = coverage.job_slate(chain_id=self.p["chain_id"], escrow=self.escrow, job_id=jid, idx=idx,
                                         c_src=self.c, start=start, end=end, registry=self.roles["breaker"],
                                         excluded=[self.customer, *self.roles["translator"].values(),
                                                   *self.roles["validator"].values()], rounds=rows)
        return data("attestCoverage(uint256,uint256,bytes32,address[])", jid, idx, root, payees), "coverage"


def proposal(flow, signature, idx):
    """Carry only the relevant bond proof. Never expose other miners' pending nonces."""
    s = flow.state
    uid = next(k for k, i in s["indexes"].items() if i == idx)
    action = signature.split("(")[0]
    request = dict(action=action, job=s["job"], escrow=flow.p["escrow"], uid=int(uid), idx=idx,
                   proof=s["proofs"][uid], nonce=s["nonces"][uid], post=s["transactions"]["post"]["tx"],
                   bond=s["transactions"][f"bond-{uid}"]["tx"],
                   disclose=s["transactions"][f"disclose-{uid}"]["tx"])
    if action in ("kill", "attestCoverage"):
        request["responses"] = s["responses"][f"{action}-{idx}"]
    return request


def snapshot(height, read):
    """Use pre-vote state for every contract read. Never fall back to current state."""
    def rpc(method, params):
        if method == "eth_blockNumber":
            return hex(height)
        if method in {"eth_call", "eth_getCode"}:
            return read(method, [params[0], hex(height)])
        if method == "eth_getTransactionReceipt":
            result = read(method, params)
            require(result and int(result["blockNumber"], 16) <= height, "receipt from the future")
            return result
        if method == "eth_getBlockByNumber":
            require(int(params[0], 16) <= height, "block from the future")
        else:
            require(method == "eth_chainId", "unsupported read")
        return read(method, params)
    return rpc


def review_file(args, read=anchor._rpc):
    """Review a proposal without loading any wallet, signing, or broadcasting."""
    c, examples = args.c.read_text(), args.examples.read_text()
    roster = json.loads(args.roster.read_text())
    # Read-only review has no gas allocation. Rebuild the public roles from approved inputs.
    p = plan(c, examples, roster, gas_per_tx=1, gas_price=1, ttl=args.ttl, window=args.window, audit=args.audit)
    voters = {v["uid"]:v["address"] for v in roster["validators"]}
    require(args.voter_uid in voters and args.caller_uid in voters, "caller and reviewer must be approved voters")
    require(args.job >= 0 and args.proposal.stat().st_size <= 8*1024*1024, "invalid job or oversized proposal")
    height = args.block if args.block is not None else int(read("eth_blockNumber", []),16)
    require(height >= 0, "invalid block")
    rpc = snapshot(height, read)
    caller_key = rpc("eth_call", [{"to": META, "data":data("getHotkey(uint16,uint16)",p["netuid"],args.caller_uid)},
                                  "latest"])
    caller = Keypair(public_key=bytes.fromhex(caller_key[2:])).ss58_address
    reviewer = Reviewer(rpc, p, RUNTIME, args.job, c, examples, caller,
                        args.control.read_text() if args.control else None)
    caller_uid = reviewer.call(p["escrow"], "validatorUid(address)", voters[args.caller_uid])
    require(int(caller_uid,16) == args.caller_uid, "caller UID mismatch")
    request = json.loads(args.proposal.read_text())
    require(isinstance(request, dict), "expected proposal object")
    payload, slot = reviewer.validate(request, to_checksum_address(voters[args.voter_uid]))
    return dict(read_only=True, chain_id=p["chain_id"], escrow=p["escrow"], job=args.job, block=height,
                validator_uid=args.voter_uid, action=request["action"], slot=slot,
                calldata_keccak256="0x"+keccak(hexstr=payload).hex())
