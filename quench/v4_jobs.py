"""Wallet-free job planning, pinned to the v4 Bittensor testnet deployment."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

from . import anchor, build, escrow_poller as ep, job, sandbox
from .v4_cert import ESCROW, RUNTIME

CHAIN, NETUID = 945, 692
FEE, BOND = 3 * 10**16, 10**16
LOOKUP = f"0x{0x806:040x}"
META = f"0x{0x802:040x}"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def data(sig, *args):
    types = sig.split("(")[1][:-1]
    return ep._sel(sig) + encode(types.split(",") if types else [], args).hex()


def route(record=None, requested=None):
    """Only new jobs have a default. Never infer a missing contract on resume."""
    require(record is None or isinstance(record, dict), "invalid job record")
    if record is None:
        address = requested if requested is not None else job.ESCROW_V3_Q2
    else:
        address = record.get("escrow")
        require(address and record.get("chain_id", CHAIN) == CHAIN, "missing escrow or wrong chain")
        if requested is not None:
            require(to_checksum_address(requested) == to_checksum_address(address), "cannot reroute an existing job")
    address = to_checksum_address(address)
    versions = {to_checksum_address(a): 3 for a in job.V3_ESCROWS}
    versions.update({to_checksum_address(job.ESCROW_V2): 2, ESCROW: 4})
    require(address in versions, "unknown testnet escrow")
    version = versions[address]
    if record is not None:
        require(type(record.get("job")) is int and record["job"] >= 0, "missing recorded job ID")
        require(record.get("version", version) == version, "record version conflicts with escrow")
        if record.get("kind") in ("v4", "v4-job"):
            require(version == 4, "v4 record on legacy escrow")
    return version, address


def material(c_src, examples):
    cases = job.load_examples(examples)
    require(0 < len(cases) < job.HIDDEN_TESTS, "supply 1–399 example inputs")
    require(all(len(d) <= 4096 and 0 <= cap <= 4096 for d, cap in cases), "invalid input length or capacity")
    runner = sandbox.Runner(build.compile_c(c_src))
    for i, (d, cap) in enumerate(cases, 1):
        require(not runner.run(d, cap).trapped, f"C cannot run example {i} within the sandbox")
    return cases


def plan(c_src, examples, roster, *, gas_per_tx, gas_price, ttl=60, window=60, audit=20):
    """Worst-case exposure for the direct-kill, two-voter flow, in integer wei."""
    cases = material(c_src, examples)
    require(set(roster) == {"customer", "translators", "breakers", "validators"}, "invalid roster fields")
    require(all(type(x) is int and 0 < x < 2**32 for x in (ttl, window, audit)), "invalid windows")
    require(all(type(x) is int and x > 0 for x in (gas_per_tx, gas_price)), "positive gas ceilings required")
    require(all(isinstance(roster[role], list) for role in ("translators", "breakers", "validators")),
            "role lists required")
    n = len(roster["translators"])
    require(1 <= n <= 16 and 1 <= len(roster["breakers"]) <= 32, "need 1–16 translators and 1–32 breakers")
    require(len(roster["validators"]) == 2, "two validator signers required")
    members, addresses, uids = [], set(), set()

    def add(role, addr, uid, value, calls):
        require(isinstance(addr, str), "address must be public EVM address")
        addr = to_checksum_address(addr)
        require(int(addr, 16) and addr not in addresses, "duplicate or zero address")
        addresses.add(addr)
        if uid is not None:
            require(type(uid) is int and 0 <= uid < 65536 and uid not in uids, "invalid or duplicate UID")
            uids.add(uid)
        gas = calls * gas_per_tx * gas_price
        members.append(dict(role=role, address=addr, uid=uid, max_calls=calls, value_wei=value,
                            gas_cap_wei=gas, required_wei=value + gas))

    # One withdrawal per payee. At most one admission and one kill per bond per
    # validator, plus one coverage ballot for the entire job.
    add("customer", roster["customer"], None, FEE, 3)
    for role, value, calls in (("translator", BOND, 3), ("breaker", 0, 1), ("validator", 0, 2*n + 1)):
        for member in roster[role+"s"]:
            require(isinstance(member, dict) and set(member) == {"uid","address"} and member["uid"] is not None,
                    "each participant needs a UID and public address")
            add(role, member["address"], member["uid"], value, calls)
    total_gas = sum(m["gas_cap_wei"] for m in members)
    return dict(kind="v4-plan", version=4, chain_id=CHAIN, netuid=NETUID, escrow=ESCROW,
                c_sha256=sha(c_src), examples_sha256=sha(examples), examples=len(cases),
                ttl=ttl, window=window, audit=audit, fee_wei=FEE, bond_wei=BOND, bonds_wei=n*BOND,
                max_gas_per_tx=gas_per_tx, max_gas_price_wei=gas_price, gas_cap_wei=total_gas,
                total_cap_wei=FEE+n*BOND+total_gas, participants=members)


def preflight(p, rpc=anchor._rpc):
    """Only public reads. Gather all funding deficits at one block before any posting."""
    require(p["escrow"] == ESCROW and p["chain_id"] == CHAIN and p["netuid"] == NETUID, "wrong deployment")
    return _inspect(p, rpc, RUNTIME)


def _inspect(p, rpc, runtime):
    escrow = p["escrow"]
    require(int(rpc("eth_chainId", []), 16) == p["chain_id"], "wrong chain")
    height = rpc("eth_blockNumber", [])

    def read(addr, signature, *args):
        return rpc("eth_call", [{"to": addr, "data": data(signature, *args)}, height])

    def number(signature, *args):
        return int(read(escrow, signature, *args), 16)

    code = rpc("eth_getCode", [escrow, height])
    require(keccak(hexstr=code).hex() == runtime, "unrecognized v4 bytecode")
    for method, expected in (("netuid()", NETUID), ("minBond()", BOND), ("quorum()", 2),
                             ("DISCLOSURE()", 32), ("REVIEW()", 32)):
        require(number(method) == expected, f"unexpected {method}")
    price = int(rpc("eth_gasPrice", []), 16)
    issues = [] if price <= p["max_gas_price_wei"] else ["gas price above ceiling"]
    balances = {}
    for member in p["participants"]:
        addr, role, uid = member["address"], member["role"], member["uid"]
        raw = read(LOOKUP, "uidLookup(uint16,address,uint16)", NETUID, addr, 64)
        links, = decode(["(uint16,uint64)[]"], bytes.fromhex(raw[2:]))
        if role == "customer":
            cohort = {m["uid"] for m in p["participants"]}
            require(not any(link[0] in cohort for link in links), "customer UID overlaps participant")
        else:
            require(len(links) == 1 and links[0][0] == uid, f"{role} UID {uid} association mismatch")
            require(int(read(META, "getHotkey(uint16,uint16)", NETUID, uid), 16), f"missing hotkey for UID {uid}")
            if role == "validator":
                actual = number("validatorUid(address)", addr)
            else:
                actual = number("minerUid(address,uint8)", addr, 1 if role == "translator" else 2)
            require(actual == uid, f"{role} UID {uid} mismatch")
        amount = int(rpc("eth_getBalance", [addr, height]), 16)
        balances[addr] = amount
        if amount < member["required_wei"]:
            issues.append(f"{role} {addr} short by {member['required_wei'] - amount} wei")
    return dict(block=int(height, 16), gas_price_wei=price, balances_wei=balances, issues=issues, ready=not issues)


def cli(args):
    p = plan(args.c.read_text(), args.examples.read_text(), json.loads(args.roster.read_text()),
             gas_per_tx=args.max_gas, gas_price=args.max_gas_price_wei,
             ttl=args.ttl, window=args.window, audit=args.audit)
    if args.online:
        p["preflight"] = preflight(p)
    print(json.dumps(p, indent=2))
    return int(args.online and not p["preflight"]["ready"])


def receipt_event(receipt, escrow, signature):
    """Require exactly one matching event from the selected escrow (job ID indexed)."""
    require(receipt.get("status") == "0x1" and to_checksum_address(receipt.get("to")) == escrow,
            "unconfirmed or wrong escrow")
    topic = "0x" + keccak(text=signature).hex()
    logs = [log for log in receipt["logs"] if to_checksum_address(log["address"]) == escrow
            and log["topics"] and log["topics"][0] == topic]
    require(len(logs) == 1 and not logs[0].get("removed"), "missing or ambiguous escrow event")
    log = logs[0]
    require(len(log["topics"]) == 2 and len(log["topics"][1]) == 66, "invalid event index")
    types = signature.split("(")[1][:-1].split(",")
    return int(log["topics"][1], 16), decode(types[1:], bytes.fromhex(log["data"][2:]))


def posted_id(p, receipt):
    jid, fields = receipt_event(receipt, p["escrow"], "JobPosted(uint256,address,bytes32,uint256,uint32,uint32)")
    customer, c_hash, fee, window, audit = fields
    require(to_checksum_address(customer) == p["participants"][0]["address"] and c_hash.hex() == p["c_sha256"]
            and (fee, window, audit) == (p["fee_wei"], p["window"], p["audit"]), "wrong job posted")
    return jid


def bond_index(p, jid, sender, commitment, receipt):
    actual, fields = receipt_event(receipt, p["escrow"], "Bonded(uint256,uint256,address,bytes32,uint256)")
    idx, translator, digest, value = fields
    require(actual == jid and to_checksum_address(translator) == sender and digest == commitment
            and value == p["bond_wei"], "wrong bond")
    return idx


class Journal:
    """One durable intent per action. Store hashes, never wallet keys or signed payloads."""

    def __init__(self, path, p):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.plan = p
        if self.path.exists():
            self.record = json.loads(self.path.read_text())
            require(self.record["plan"] == p, "resume plan differs from original")
        else:
            self.record = dict(plan=p, chain_id=p["chain_id"], version=p["version"],
                               escrow=p["escrow"], transactions={})
            with open(self.path, "x", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
                json.dump(self.record, f)

        self.snapshot = self.path.read_bytes()
        require(json.loads(self.snapshot) == self.record, "journal changed during load")

    @contextmanager
    def _lock(self):
        with self.path.with_suffix(self.path.suffix + ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            require(self.path.read_bytes() == self.snapshot, "stale job journal, reload before resuming")
            yield

    def _write_locked(self):
        from .observer import atomic
        atomic(self.path, self.record)
        self.snapshot = self.path.read_bytes()

    def save(self):
        with self._lock():
            self._write_locked()

    def transact(self, name, sender, payload, value, transport):
        """Transport prepares a transaction and its hash without submitting it."""
        with self._lock():
            return self._transact(name, sender, payload, value, transport)

    def _transact(self, name, sender, payload, value, transport):
        calls = self.record["transactions"]
        intent = dict(sender=sender, escrow=self.plan["escrow"], data=payload, value=value)
        if name in calls:
            require(calls[name]["intent"] == intent, "changed transaction on resume")
        else:
            member = next((m for m in self.plan["participants"] if m["address"] == sender), None)
            require(member is not None, "unknown sender")
            previous = [c["intent"] for c in calls.values() if c["intent"]["sender"] == sender]
            require(len(previous) < member["max_calls"], "transaction budget exhausted")
            require(0 <= value <= member["value_wei"] - sum(t["value"] for t in previous), "value cap exceeded")
            signed = transport.prepare(intent)
            require(signed.gas <= self.plan["max_gas_per_tx"] and signed.price <= self.plan["max_gas_price_wei"],
                    "gas cap exceeded")
            calls[name] = dict(intent=intent, tx=signed.tx)
            self._write_locked()
            transport.broadcast(signed)
        tx = calls[name]["tx"]
        receipt = transport.receipt(tx)
        require(receipt and receipt["transactionHash"] == tx and receipt["status"] == "0x1"
                and to_checksum_address(receipt["from"]) == sender
                and to_checksum_address(receipt["to"]) == self.plan["escrow"],
                f"check pending or failed {name} transaction {tx} before resuming")
        if "block" not in calls[name]:
            calls[name]["block"] = int(receipt["blockNumber"], 16)
            calls[name]["block_hash"] = receipt["blockHash"]
            self._write_locked()
        require(calls[name]["block_hash"] == receipt["blockHash"], "transaction block changed")
        return receipt
