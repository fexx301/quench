"""V4 job coordination with an injected transport. No wallet or network defaults."""
import hashlib
import secrets
from types import SimpleNamespace

from . import build, coverage, job, judge, round as rnd
from .v4_jobs import Journal, data, require, sha, material, posted_id, bond_index, receipt_event


class Flow:
    def __init__(self, plan, path, transport, c_src, examples, submissions):
        require(sha(c_src) == plan["c_sha256"] and sha(examples) == plan["examples_sha256"],
                "job material changed")
        self.examples = material(c_src, examples)
        self.c = c_src
        self.p = plan
        self.transport = transport
        self.journal = Journal(path, plan)
        self.state = self.journal.record
        self.customer = plan["participants"][0]["address"]
        self.group = {role: {m["uid"]: m["address"] for m in plan["participants"] if m["role"] == role}
                      for role in ("translator", "breaker", "validator")}
        if submissions is not None:
            self.bind_sources(submissions)

    def bind_sources(self, submissions):
        require(set(submissions) == set(self.group["translator"]), "unexpected translation cohort")
        self.sources = submissions
        hashes = {str(uid): sha(rust) for uid, rust in submissions.items()}
        if "sources" not in self.state:
            self.state.update(sources=hashes, nonces={u: secrets.token_hex(32) for u in hashes})
            self.journal.save()
        require(self.state["sources"] == hashes, "submitted Rust changed")

    def tx(self, name, addr, signature, *args, value=0, start=0, end=None):
        prior = self.state["transactions"].get(name)
        if prior is None:
            self.transport.wait_until(start)
            # The next transaction cannot be included before the next block.
            require(end is None or self.transport.height() + 1 < end, f"{name} window closed")
        rec = self.journal.transact(name, addr, data(signature, *args), value, self.transport)
        n = int(rec["blockNumber"], 16)
        require(n >= start and (end is None or n < end), f"{name} outside phase")
        return rec

    def vote(self, name, signature, *args, start, end):
        for uid, addr in self.group["validator"].items():
            receipt = self.tx(f"{name}-{uid}", addr, signature, self.state["job"], *args, start=start, end=end)
        return receipt

    def post(self):
        p = self.p
        rec = self.tx("post", self.customer, "postJobWithAudit(bytes32,uint32,uint32,uint64)",
                      bytes.fromhex(p["c_sha256"]), p["window"], p["audit"], p["ttl"], value=p["fee_wei"])
        jid = posted_id(p, rec)
        require(self.state.get("job", jid) == jid, "job ID changed")
        self.state.update(job=jid, deadline=int(rec["blockNumber"], 16) + p["ttl"])
        self.journal.save()

    def bond_and_disclose(self):
        jid, deadline = self.state["job"], self.state["deadline"]
        indexes = {}
        for uid, addr in self.group["translator"].items():
            salt = bytes.fromhex(self.state["nonces"][str(uid)])
            source = bytes.fromhex(self.state["sources"][str(uid)])
            commitment = coverage.bond_commitment(self.p["chain_id"], self.p["escrow"], jid, addr, source, salt)
            rec = self.tx(f"bond-{uid}", addr, "bond(uint256,bytes32)", jid, commitment,
                          value=self.p["bond_wei"], end=deadline)
            indexes[str(uid)] = bond_index(self.p, jid, addr, commitment, rec)
        require(len(set(indexes.values())) == len(indexes), "duplicate bond index")
        self.state["indexes"] = indexes
        self.journal.save()
        for uid, addr in self.group["translator"].items():
            idx = indexes[str(uid)]
            source = bytes.fromhex(self.state["sources"][str(uid)])
            salt = bytes.fromhex(self.state["nonces"][str(uid)])
            rec = self.tx(f"disclose-{uid}", addr, "disclose(uint256,uint256,bytes32,bytes32)",
                          jid, idx, source, salt, start=deadline, end=deadline+32)
            require(receipt_event(rec, self.p["escrow"], "Disclosed(uint256,uint256,bytes32)") ==
                    (jid, (idx, source)), "disclosure mismatch")

    def review(self):
        start = self.state["deadline"] + 32
        self.transport.wait_until(start)
        salt = self.transport.block_hash(start)
        require(self.state.get("salt", salt) == salt, "review block changed")
        self.state["salt"] = salt
        self.journal.save()
        cases = job.hidden_tests(self.c, self.examples, salt)
        require(len(cases) == job.HIDDEN_TESTS, "incomplete test set")
        targets, decisions = {}, {}
        for uid in self.group["translator"]:
            src = self.sources[uid]
            idx = self.state["indexes"][str(uid)]
            gate, fail = job.run_tests(self.c, src, cases)
            if gate.code != judge.ACCEPTED or fail:
                rec = self.vote(f"reject-{idx}", "reject(uint256,uint256)", idx, start=start, end=start+32)
                require(receipt_event(rec, self.p["escrow"], "Rejected(uint256,uint256)") ==
                        (self.state["job"], (idx,)), "rejection mismatch")
                decisions[str(uid)] = "Rejected"
                continue
            module = hashlib.sha256(build.compile_rust(src)).digest()
            rec = self.vote(f"accept-{idx}", "acceptModule(uint256,uint256,bytes32)", idx, module,
                            start=start, end=start+32)
            jid, fields = receipt_event(rec, self.p["escrow"], "ModuleReviewed(uint256,uint256,bytes32,bool)")
            require(jid == self.state["job"] and fields[:2] == (idx, module), "module receipt mismatch")
            duplicate = fields[2]
            require(duplicate == (module.hex() in targets), "unexpected duplicate decision")
            decisions[str(uid)] = "DuplicateRefund" if duplicate else "Accepted"
            if not duplicate:
                n = int(rec["blockNumber"], 16)
                targets[module.hex()] = dict(uid=uid, idx=idx, start=n, end=n + self.p["window"])
        for digest, previous in self.state.get("targets", {}).items():
            if "kill" in previous:
                targets[digest]["kill"] = previous["kill"]
        self.state.update(decisions=decisions, targets=targets)
        self.journal.save()
        return targets

    def assignments(self, height):
        """Only open, accepted modules, one copy per eligible breaker."""
        targets = {digest: self.sources[t["uid"]] for digest, t in self.state["targets"].items()
                   if t["start"] <= height < t["end"] and "kill" not in t}
        return {uid: targets.copy() for uid in self.group["breaker"]}

    def witness(self, digest, breaker, hx, cap):
        t = self.state["targets"][digest]
        require(breaker in self.group["breaker"] and "kill" not in t, "ineligible witness")
        require(job._replay_kill(self.c, self.sources[t["uid"]], {"hex": hx, "cap": cap}),
                "witness did not reproduce")
        payee = self.group["breaker"][breaker]
        self.vote(f"kill-{t['idx']}", "kill(uint256,uint256,address,bytes,uint32)",
                  t["idx"], payee, bytes.fromhex(hx), cap, start=t["start"], end=t["end"])
        t["kill"] = dict(breaker=breaker, hex=hx, cap=cap)
        self.journal.save()

    def audit(self):
        jid = self.state["job"]
        task = f"v4:{self.p['chain_id']}:{self.p['escrow']}:{jid}"
        checked = self.state.setdefault("audited", [])
        for digest, t in sorted(self.state["targets"].items(), key=lambda item: item[1]["end"]):
            if digest in checked or "kill" in t:
                continue
            self.transport.wait_until(t["end"])
            entry = dict(id=f"{jid}:{t['uid']}", task_id=task, rust=self.sources[t["uid"]])
            hits = rnd.audit([entry], {task: SimpleNamespace(c_src=self.c)}, self.state["salt"], corpus=self.examples)
            if hits:
                hx, cap = hits[entry["id"]]
                self.vote(f"audit-{t['idx']}", "auditKill(uint256,uint256,bytes,uint32)",
                          t["idx"], bytes.fromhex(hx), cap, start=t["end"], end=t["end"]+self.p["audit"])
                t["kill"] = dict(burned=True, hex=hx, cap=cap)
            checked.append(digest)
            self.journal.save()

    def coverage_vote(self, digest, rounds):
        t = self.state["targets"][digest]
        require("kill" not in t and digest in self.state.get("audited", ()), "need an audited survivor")
        root, payees = coverage.job_slate(
            chain_id=self.p["chain_id"], escrow=self.p["escrow"], job_id=self.state["job"],
            idx=t["idx"], c_src=self.c, start=t["start"], end=t["end"],
            registry=self.group["breaker"], excluded=[self.customer, *self.group["translator"].values(),
                                                      *self.group["validator"].values()], rounds=rounds)
        self.vote("coverage", "attestCoverage(uint256,uint256,bytes32,address[])", t["idx"], root, payees,
                  start=t["end"], end=t["end"]+self.p["audit"])
        self.state.update(coverage=root.hex(), payees=payees)
        self.journal.save()

    def close(self):
        require(all("kill" in t or digest in self.state.get("audited", ())
                    for digest, t in self.state["targets"].items()), "cannot close before audit")
        targets = list(self.state["targets"].values())
        earliest = max([self.state["deadline"] + 64] + [t["end"] + self.p["audit"] for t in targets])
        rec = self.tx("close", self.customer, "close(uint256)", self.state["job"], start=earliest)
        jid, (count, share, staked) = receipt_event(rec, self.p["escrow"], "Closed(uint256,uint256,uint256,uint256)")
        require(jid == self.state["job"] and count == sum("kill" not in t for t in targets), "survivor mismatch")
        self.state.update(closed=True, survivors=count, share_wei=share, staked_wei=staked)
        self.journal.save()

    def withdraw(self):
        """Collect only participants' credits on a dedicated rehearsal deployment."""
        require(self.state.get("closed"), "close first")
        withdrawals = {}
        for member in self.p["participants"]:
            addr = member["address"]
            name = f"withdraw-{addr}"
            if name in self.state["transactions"] or self.transport.credit(addr):
                rec = self.tx(name, addr, "withdraw()")
                payee, (amount,) = receipt_event(rec, self.p["escrow"], "Withdrawn(address,uint256)")
                require(payee == int(addr, 16) and self.transport.credit(addr) == 0, "withdrawal mismatch")
                withdrawals[addr] = amount
        burns = sum(bool(t.get("kill", {}).get("burned")) for t in self.state["targets"].values())
        self.state["burned_wei"] = burns * self.p["bond_wei"]
        require(sum(withdrawals.values()) + self.state["staked_wei"] + self.state["burned_wei"]
                == self.p["fee_wei"] + self.p["bonds_wei"],
                "settlement not conserved")
        self.state["withdrawals"] = withdrawals
        self.journal.save()
        return withdrawals
