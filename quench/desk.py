"""Escrow jobs that run themselves, on the batch contract (QuenchEscrow V5.1).

A customer posts a batch of C functions with a fee. From then on nobody drives it: each role reads the chain, does its own
next step when that step is due, and looks again. All state is on chain or on a public board, so any agent can restart at
any time. Whoever is paid by a step sends its transaction:

  customer     posts the batch and puts the C and examples on the board
  translator   bonds, discloses its Rust, sends the validators' review, closes the batch, withdraws
  validators   test, search and sign. They earn nothing from a job, and only send what nobody else would: a bug that their own audit
               found, or a review that a translator keeps back
  breakers     answer the validators' signed requests, send a kill or the coverage that pays them, withdraw

The board needs no trust and no accounts: it stores a job only if it matches the hash the customer posted, Rust only if it
matches what the translator disclosed, and a vote only if a registered validator signed it.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import secrets
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

from eth_abi import decode
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_checksum_address

from . import build, coverage, job, judge, protocol, round as rnd, sandbox, v4_votes, v5

DISCLOSURE = REVIEW = 32  # blocks, fixed in the contract
WITHDRAW_GAS = 35_000
MAX_DOC = 4_000_000
MAX_EXAMPLES = 256
NONSENSE = (KeyError, TypeError, ValueError, AttributeError, IndexError)  # what somebody else's malformed data can raise
PASSES = 4  # searches in a break window, each with new controls
CONTROL = "#![no_std]\npub fn target(_: &[u8], _: &mut [u8]) -> i32 { -999 }\n"  # only for Rust that nobody can make wrong in a small way
NOBODY = "0x" + "0" * 40
BATCH = "address,uint48,uint8,uint8,uint128,uint32,uint32,uint32,uint32,bytes32"
BOND = "address,uint32,uint32,bool,bytes32"


class Refused(ValueError):
    pass


def require(ok, why: str) -> None:
    if not ok:
        raise Refused(why)


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def bits(mask: int) -> list[int]:
    return [i for i in range(32) if mask >> i & 1]


def job_root(items: list) -> bytes:
    """What the customer commits to: every function together with its examples, in order."""
    return v5.tree([hashlib.sha256(canonical([i["c"], i["examples"]])).digest() for i in items])[0]


def rust_root(sources: list[str]) -> bytes:
    return v5.tree([hashlib.sha256(s.encode()).digest() for s in sources])[0]


def examples_of(item: dict) -> list[tuple[bytes, int]]:
    return [(bytes.fromhex(h), cap) for h, cap in item["examples"]]


class Escrow:
    """One batch contract, read by anyone and written by one account."""

    def __init__(self, rpc, address: str, account=None, *, max_gas_price: int = 10**10):
        self.rpc, self.address, self.account = rpc, to_checksum_address(address), account
        self.max_gas_price = max_gas_price
        self.chain_id = int(rpc("eth_chainId", []), 16)
        self.known, self.hashes, self.identities = 0, {}, {}  # what will not change, or not soon

    @property
    def me(self) -> str:
        return self.account.address

    def height(self) -> int:
        return int(self.rpc("eth_blockNumber", []), 16)

    def block_hash(self, n: int) -> str:
        if n not in self.hashes:
            self.hashes[n] = self.rpc("eth_getBlockByNumber", [hex(n), False])["hash"]
        return self.hashes[n]

    def read(self, sig: str, *args, returns: str = "uint256"):
        raw = self.rpc("eth_call", [{"to": self.address, "data": v5.encode_call(sig, *args)}, "latest"])
        values = decode(returns.split(","), bytes.fromhex(raw[2:]))
        return values[0] if len(values) == 1 else values

    def count(self) -> int:
        """Batches so far. The contract has no counter and never removes one, so look on from the last that was there."""
        def exists(i):
            try:
                self.read("batches(uint256)", i, returns=BATCH)
                return True
            except (RuntimeError, ValueError):
                return False
        step = 1
        while exists(self.known + step - 1):
            self.known += step
            step *= 2
        while step > 1:
            step //= 2
            self.known += step if exists(self.known + step - 1) else 0
        return self.known

    def batch(self, i: int) -> SimpleNamespace:
        customer, deadline, count, bonds, fee, window, audit, closed, covered, root = self.read("batches(uint256)", i, returns=BATCH)
        review = deadline + DISCLOSURE
        end = review + REVIEW + window
        return SimpleNamespace(id=i, customer=customer, deadline=deadline, count=count, bonds=bonds, fee=fee, closed=closed, covered=covered,
                               root=root, mask=(1 << count) - 1, review=review, reviewed_by=review + REVIEW, end=end, close=end + audit)

    def bond(self, i: int, idx: int) -> SimpleNamespace:
        owner, reviewed, live, disclosed, root = self.read("bonds(uint256,uint8)", i, idx, returns=BOND)
        return SimpleNamespace(idx=idx, owner=owner, reviewed=reviewed, live=live, disclosed=disclosed, root=root)

    def identity(self, who: str, role: str) -> bytes | None:
        """The contract's name for this account's registration, or None if it may not act in that role. Good for ten minutes: the
        contract looks again before it does anything."""
        key = who.lower(), role
        at, identity = self.identities.get(key, (0, None))
        if identity is None or time.monotonic() - at > 600:
            try:
                identity = self.read(f"{role}Identity(address)", who, returns="bytes32")
            except (RuntimeError, ValueError):
                return None
            self.identities[key] = time.monotonic(), identity
        return identity

    def send(self, sig: str, *args, value: int = 0) -> dict:
        """Simulate, then sign and send. A step someone else has just done fails here, before it costs anything."""
        tx = {"from": self.me, "to": self.address, "data": v5.encode_call(sig, *args), "value": hex(value)}
        gas = int(self.rpc("eth_estimateGas", [tx]), 16) * 6 // 5
        price = int(self.rpc("eth_gasPrice", []), 16)
        require(price <= self.max_gas_price, "gas price over the limit")
        signed = self.account.sign_transaction(dict(
            chainId=self.chain_id, nonce=int(self.rpc("eth_getTransactionCount", [self.me, "pending"]), 16), gas=gas,
            gasPrice=price, to=self.address, data=tx["data"], value=value))
        h = self.rpc("eth_sendRawTransaction", ["0x" + signed.raw_transaction.hex().removeprefix("0x")])
        for _ in range(120):
            receipt = self.rpc("eth_getTransactionReceipt", [h])
            if receipt:
                require(receipt["status"] == "0x1", f"{sig} reverted")
                return receipt
            time.sleep(1)
        raise TimeoutError(f"no receipt for {sig} {h}")


class Remembering(Escrow):
    """For a public board: the same question within ten seconds gets the same answer, without asking the chain again."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.answers: dict = {}

    def read(self, sig: str, *args, returns: str = "uint256"):
        key, now = (sig, args, returns), time.monotonic()
        if key not in self.answers or now - self.answers[key][0] > 10:
            try:
                answer = super().read(sig, *args, returns=returns), None
            except (RuntimeError, ValueError) as e:  # "there is no such batch" is an answer too
                answer = None, e
            self.answers = {k: v for k, v in self.answers.items() if now - v[0] <= 10} | {key: (now, *answer)}
        _, value, error = self.answers[key]
        if error:
            raise error
        return value


# ---------------------------------------------------------------------------------------------- the board

class Board:
    """Files checked against the chain before they are kept. The first valid one stays."""

    def __init__(self, folder: Path, escrow: Escrow):
        self.folder, self.escrow = folder, escrow

    def path(self, name: str) -> Path:
        require(re.fullmatch(r"\d{1,9}/(job|\d{1,2}/rust|\d{1,2}/votes/[0-9a-f]{64}/0x[0-9a-f]{40})", name), "no such place")
        return self.folder / (name.replace("/", "-") + ".json")

    def get(self, name: str):
        if m := re.fullmatch(r"(\d{1,9})/(\d{1,2})/votes", name):
            return [json.loads(f.read_text()) for f in sorted(self.folder.glob(f"{m[1]}-{m[2]}-votes-*.json"))]
        p = self.path(name)
        return json.loads(p.read_text()) if p.exists() else None

    def put(self, name: str, doc) -> None:
        p = self.path(name)
        if p.exists():
            return
        i, *rest = name.split("/")
        require(int(i) < self.escrow.count(), "no such batch")
        batch = self.escrow.batch(int(i))
        if rest == ["job"]:
            check_job(doc, batch)
        elif rest[1] == "rust":
            bond = self.escrow.bond(batch.id, int(rest[0]))
            require(bond.disclosed and check_sources(doc, batch) == bond.root, "not the Rust that was disclosed")
        else:
            action, signer = rest[2:]
            require(doc["action"] == action and doc["signer"].lower() == signer, "misplaced vote")
            check_vote(self.escrow, batch.id, int(rest[0]), doc)
            mine = self.folder.glob(f"{i}-{rest[0]}-votes-*-{signer}.json")
            require(sum(f.stat().st_size for f in mine) < 10 * MAX_DOC, "this validator has stored enough about this translation")
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(f".{secrets.token_hex(4)}.tmp")
        tmp.write_bytes(canonical(doc))
        tmp.replace(p)


class RemoteBoard:
    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def get(self, name: str):
        with urllib.request.urlopen(f"{self.url}/{name}", timeout=30) as r:
            return json.loads(r.read(16 * MAX_DOC))

    def put(self, name: str, doc) -> None:
        req = urllib.request.Request(f"{self.url}/{name}", data=canonical(doc), method="PUT", headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=60).close()
        except urllib.error.HTTPError as e:
            raise Refused(f"the board refused {name}: {e.read(300).decode(errors='replace')}") from None


def check_job(doc, batch) -> None:
    require(isinstance(doc, dict) and set(doc) == {"items"} and isinstance(doc["items"], list) and len(doc["items"]) == batch.count, "wrong number of functions")
    for item in doc["items"]:
        require(isinstance(item, dict) and set(item) == {"c", "examples"} and isinstance(item["c"], str) and len(item["c"].encode()) <= build.MAX_SOURCE_BYTES, "bad source")
        require(isinstance(item["examples"], list) and 0 < len(item["examples"]) <= MAX_EXAMPLES, "give between 1 and 256 examples")
        for e in item["examples"]:
            require(isinstance(e, list) and len(e) == 2 and isinstance(e[0], str) and re.fullmatch(r"([0-9a-f]{2}){0,4096}", e[0])
                    and type(e[1]) is int and 0 <= e[1] <= 4096, "bad example")
    require(job_root(doc["items"]) == batch.root, "not the job that was posted")


def check_sources(doc, batch) -> bytes:
    require(isinstance(doc, dict) and set(doc) == {"sources"} and isinstance(doc["sources"], list) and len(doc["sources"]) == batch.count
            and all(isinstance(s, str) and len(s.encode()) <= build.MAX_SOURCE_BYTES for s in doc["sources"]), "bad sources")
    return rust_root(doc["sources"])


def ballot(escrow: Escrow, batch: int, idx: int, action: str, signer: str):
    identity = escrow.identity(signer, "voter")
    require(identity, "not a validator of this subnet")
    return v5.ballot(escrow.chain_id, escrow.address, batch, idx, bytes.fromhex(action), identity, version="5.1")


def check_vote(escrow: Escrow, batch: int, idx: int, doc) -> tuple:
    require(isinstance(doc, dict) and doc.get("stage") in ("review", "kill", "coverage"), "unknown kind of vote")
    signer = to_checksum_address(doc["signer"])
    message = ballot(escrow, batch, idx, doc["action"], signer)
    signature = bytes.fromhex(doc["signature"])
    from eth_account import Account
    require(len(signature) == 65 and Account.recover_message(encode_typed_data(full_message=message), signature=signature) == signer, "bad signature")
    require(action_of(escrow, batch, doc["stage"], doc["args"]).hex() == doc["action"], "the vote does not say what it signs")
    return signer, message, signature


def action_of(escrow: Escrow, batch: int, stage: str, args: dict) -> bytes:
    """What the contract will hash for this decision, from its plain description."""
    if stage == "review":
        return v5.review_action(bytes.fromhex(args["c_root"]), bytes.fromhex(args["rust_root"]), args["mask"], [bytes.fromhex(m) for m in args["modules"]])
    if stage == "kill":
        key = bytes(32) if args["breaker"] == NOBODY else escrow.identity(args["breaker"], "breaker")
        require(key, "not a breaker of this subnet")
        return v5.kill_action(args["item"], args["breaker"], key, bytes.fromhex(args["witness"]), args["cap"])
    keys = [escrow.identity(a, "breaker") for a in args["payees"]]
    require(all(keys), "not a breaker of this subnet")
    return v5.coverage_action(args["mask"], bytes.fromhex(args["evidence"]), args["payees"], keys)


@lru_cache(maxsize=256)
def control(c_src: str, examples: tuple, rust: str, seed: str) -> str:
    """The paid Rust with one slip in it, new for every search. A breaker is paid if it notices, so it has to look. Everyone derives the
    same one from `seed`, a block that nobody could foresee. If possible, forty simple tests do not show the slip."""
    rng = random.Random(f"control|{seed}")
    run = sandbox.Runner(build.compile_c(c_src))
    easy, probe = ([(t, run.run(*t)) for t in job.hidden_tests(c_src, list(examples), f"{seed}|{what}", n)] for what, n in (("easy", 40), ("probe", 600)))
    differs = lambda wasm, tests: rnd._diverges_any([o for _, o in tests], wasm, [t for t, _ in tests])  # noqa: E731
    plain = None
    for _ in range(40):
        slip = rnd._mutate(rust, rng)
        wasm = judge.admit_translation(slip)[1] if slip else None
        if wasm and differs(wasm, probe):
            if not differs(wasm, easy):
                return slip
            plain = plain or slip
    return plain or CONTROL


# ---------------------------------------------------------------------------------------------- the roles

class Agent:
    """`step()` does whatever is due now and returns what it did. It can run at any time and any number of times."""

    def __init__(self, escrow: Escrow, board, log=print):
        self.escrow, self.board, self.log = escrow, board, log
        self.over: set[int] = set()  # batches that are finished
        self.wait, self.due = 5, True  # blocks until it is worth looking again, and whether there may be something to collect

    def step(self) -> list[str]:
        done, self.wait, now = [], 5, None
        for i in range(self.escrow.count()):
            if i in self.over:
                continue
            batch, now = self.escrow.batch(i), now or self.escrow.height()
            if batch.closed == batch.mask or not batch.bonds and now > batch.deadline:
                self.over.add(i)
                self.due = True
                continue
            # a stage begins at a known block. Within the two stages where others vote, look every other block
            stages = [t - now for t in (batch.deadline, batch.review, batch.reviewed_by, batch.end, batch.close) if t > now]
            voting = batch.review <= now < batch.reviewed_by or batch.end <= now < batch.close
            self.wait = min([self.wait, *stages, *[2] * voting])
            try:
                did = self.act(batch, now)
            except (Refused, RuntimeError, OSError, TimeoutError, KeyError, ValueError, build.CompileError) as e:
                self.log(f"batch {i}: {type(e).__name__} {str(e)[:200]}")
                continue
            if did:
                done.append(f"batch {i}: {did}")
                self.log(done[-1])
        if done or self.due:
            self.due = False
            done += self.collect()
        return done

    def act(self, batch, now: int) -> str | None:
        raise NotImplementedError

    def collect(self) -> list[str]:
        return []

    def withdraw(self) -> list[str]:
        """Only once it is worth ten times the gas. Credits do not expire."""
        owed = self.escrow.read("claimable(address)", self.escrow.me)
        if not owed or owed < 10 * WITHDRAW_GAS * int(self.escrow.rpc("eth_gasPrice", []), 16):
            return []
        self.escrow.send("withdraw()")
        self.log(f"withdrew {owed / 1e18:g} TAO")
        return [f"withdrew {owed}"]

    def decision(self, batch: int, idx: int, stage: str, wanted=lambda args: True) -> tuple[dict, list] | None:
        """A decision that two different validators signed, with their votes in the form the contract takes."""
        by: dict[str, list] = {}
        for doc in self.board.get(f"{batch}/{idx}/votes"):
            if doc["stage"] == stage and wanted(doc["args"]):
                by.setdefault(doc["action"], []).append(doc)
        for docs in by.values():
            if len(docs) >= 2:
                return docs[0]["args"], v5.quorum([check_vote(self.escrow, batch, idx, d) for d in docs[:2]])
        return None


REVIEW_CALL = f"review(uint256,uint8,uint32,bytes32[],{v5.VOTE_ABI})"


def review_args(batch, bond, args: dict, votes: list) -> tuple:
    return batch.id, bond.idx, args["mask"], [bytes.fromhex(m) for m in args["modules"]], votes


class Translator(Agent):
    """`translate(c_src, examples)` returns Rust it has checked, or None. Bonds only when every function in the batch has some."""

    def __init__(self, escrow, board, translate, folder: Path, *, min_fee: int = 0, log=print):
        super().__init__(escrow, board, log)
        self.translate, self.folder, self.min_fee = translate, folder, min_fee

    def act(self, batch, now):
        file = self.folder / f"{self.escrow.address}-{batch.id}.json"
        mine = json.loads(file.read_text()) if file.exists() else None
        if mine is None:
            if now >= batch.deadline - 2 or batch.fee < self.min_fee or not (doc := self.board.get(f"{batch.id}/job")):
                return None
            check_job(doc, batch)
            sources = [self.translate(i["c"], examples_of(i)) for i in doc["items"]]
            mine = {"sources": sources if all(sources) else None, "nonce": secrets.token_hex(32)}
            self.folder.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(mine))  # before the bond: without these the bond could not be opened
            if not mine["sources"]:
                return "declined"
        if not mine["sources"]:
            return None
        root, nonce = rust_root(mine["sources"]), bytes.fromhex(mine["nonce"])
        bonds = [self.escrow.bond(batch.id, k) for k in range(batch.bonds)]
        own = next((b for b in bonds if b.owner.lower() == self.escrow.me.lower()), None)
        if own is None:
            if now >= batch.deadline:
                return None
            commitment = coverage.bond_commitment(self.escrow.chain_id, self.escrow.address, batch.id, self.escrow.me, root, nonce)
            self.escrow.send("bond(uint256,bytes32)", batch.id, commitment, value=self.escrow.read("minBond()") * batch.count)
            return "bonded"
        if batch.deadline <= now < batch.review and not own.disclosed:
            self.escrow.send("disclose(uint256,uint8,bytes32,bytes32)", batch.id, own.idx, root, nonce)
            self.board.put(f"{batch.id}/{own.idx}/rust", {"sources": mine["sources"]})
            return "disclosed its Rust"
        if own.disclosed and self.board.get(f"{batch.id}/{own.idx}/rust") is None:
            self.board.put(f"{batch.id}/{own.idx}/rust", {"sources": mine["sources"]})
        if batch.review <= now < batch.reviewed_by and own.disclosed and not own.reviewed and (found := self.decision(batch.id, own.idx, "review")):
            self.escrow.send(REVIEW_CALL, *review_args(batch, own, *found))
            return "sent its review"
        if now >= batch.close:
            self.escrow.send("close(uint256,uint32)", batch.id, batch.mask & ~batch.closed)
            return "closed it"

    def collect(self):
        return self.withdraw()


class Breaker(Agent):
    """The searching happens in the miner, over signed HTTP. This half collects what it earned."""

    def act(self, batch, now):
        me = self.escrow.me.lower()
        for idx in range(batch.bonds):
            bond = self.escrow.bond(batch.id, idx)
            if now < batch.end and bond.live:
                found = self.decision(batch.id, idx, "kill", lambda a: a["breaker"].lower() == me and bond.live >> a["item"] & 1)
                if found:
                    args, votes = found
                    self.escrow.send(f"kill(uint256,uint8,uint8,address,bytes,uint32,{v5.VOTE_ABI})", batch.id, idx, args["item"], args["breaker"],
                                     bytes.fromhex(args["witness"]), args["cap"], votes)
                    return "sent its kill"
            if batch.end <= now < batch.close and bond.live & ~batch.covered:
                found = self.decision(batch.id, idx, "coverage", lambda a: me in [p.lower() for p in a["payees"]] and not a["mask"] & batch.covered
                                      and a["mask"] & bond.live == a["mask"])
                # everyone paid by it could send it, so take turns of four blocks and spend the gas once
                if found and (now - batch.end) // 4 % len(found[0]["payees"]) == [p.lower() for p in found[0]["payees"]].index(me):
                    args, votes = found
                    self.escrow.send(f"attestCoverage(uint256,uint8,uint32,bytes32,address[],{v5.VOTE_ABI})", batch.id, idx, args["mask"],
                                     bytes.fromhex(args["evidence"]), args["payees"], votes)
                    return "sent the coverage"
        return None

    def collect(self):
        return self.withdraw()


class Validator(Agent):
    """Decides and signs. `breakers()` lists {uid, hotkey, url} of registered breakers; `hotkey` signs requests to them."""

    def __init__(self, escrow, board, breakers, hotkey, *, turn: int = 0, budget_s: int = 10, log=print):
        super().__init__(escrow, board, log)
        self.breakers, self.hotkey, self.turn, self.budget_s = breakers, hotkey, turn, budget_s
        self.audited: dict[tuple[int, int], dict[int, tuple[str, int]]] = {}
        self.judged: dict[tuple[str, str], bool] = {}

    def holds(self, batch, bond, items, sources, vote) -> bool:
        """Whether the breakers' signed answers support a vote that a validator published. Asked once for each vote and signer. One
        that makes no sense counts for nothing, so that it cannot keep us from the others."""
        key, a = (vote["action"], vote["signer"].lower()), vote["args"]
        if key not in self.judged:
            why = "the signed answers do not support it"
            try:
                kills, payees = self.read_replies(batch, bond, items, sources, vote["proof"])
                if vote["stage"] == "kill":
                    self.judged[key] = kills.get(a["item"]) == (a["breaker"], a["witness"], a["cap"])
                else:  # for all that the search left standing, or for less if something broke since
                    full = self.coverage_vote(batch, bond, kills, payees, vote["proof"])[1]
                    self.judged[key] = 0 < a["mask"] == a["mask"] & full["mask"] and a == {**full, "mask": a["mask"]}
            except (Refused, *NONSENSE) as e:
                self.judged[key], why = False, f"{type(e).__name__} {str(e)[:120]}"
            if not self.judged[key]:
                self.log(f"  skipped a {vote['stage']} vote by {vote['signer']}: {why}")
        return self.judged[key]

    def act(self, batch, now):
        if not batch.review <= now < batch.close or not (doc := self.board.get(f"{batch.id}/job")):
            return None
        items, done = doc["items"], []
        check_job(doc, batch)
        for idx in range(batch.bonds):
            bond = self.escrow.bond(batch.id, idx)
            rust = bond.disclosed and self.board.get(f"{batch.id}/{idx}/rust")
            if not rust:
                continue
            require(check_sources(rust, batch) == bond.root, "the board holds other Rust")
            votes = self.board.get(f"{batch.id}/{idx}/votes")
            for decide in (self.review, self.search, self.confirm_kills, self.cover):
                for stage, args, proof in decide(batch, bond, items, rust["sources"], votes, now):
                    done.append(self.vote(batch.id, idx, stage, args, proof, votes))
            done.append(self.relay(batch, bond, now))
        return ", ".join(d for d in done if d) or None

    def relay(self, batch, bond, now) -> str | None:
        """A translator could keep a review back that rejects its work, and get the whole bond back. Late in the stage, send it."""
        if bond.reviewed or not batch.review + REVIEW * (2 + self.turn) // 4 <= now < batch.reviewed_by:
            return None
        found = self.decision(batch.id, bond.idx, "review", lambda a: "00" * 32 in a["modules"])
        if not found:
            return None
        self.escrow.send(REVIEW_CALL, *review_args(batch, bond, *found))
        return "sent a review that the translator kept back"

    def vote(self, batch: int, idx: int, stage: str, args: dict, proof, votes) -> str | None:
        action = action_of(self.escrow, batch, stage, args).hex()
        if any(v["action"] == action and v["signer"].lower() == self.escrow.me.lower() for v in votes):
            return None
        message = ballot(self.escrow, batch, idx, action, self.escrow.me)
        signature = bytes(self.escrow.account.sign_message(encode_typed_data(full_message=message)).signature).hex()
        self.board.put(f"{batch}/{idx}/votes/{action}/{self.escrow.me.lower()}",
                       dict(stage=stage, args=args, action=action, signer=self.escrow.me, signature=signature, proof=proof))
        self.judged[action, self.escrow.me.lower()] = True
        return f"signed a {stage}"

    def signed(self, votes, stage: str) -> bool:
        return any(v["stage"] == stage and v["signer"].lower() == self.escrow.me.lower() for v in votes)

    def review(self, batch, bond, items, sources, votes, now):
        """Hidden tests seeded by a block that came after every bond and disclosure."""
        if now >= batch.reviewed_by or bond.reviewed or self.signed(votes, "review"):
            return
        salt, modules = self.escrow.block_hash(batch.review), []
        for item, rust in zip(items, sources):
            examples = examples_of(item)
            gate, fail = job.run_tests(item["c"], rust, job.hidden_tests(item["c"], examples, salt))
            modules.append(hashlib.sha256(build.compile_rust(rust)).hexdigest() if gate.code == judge.ACCEPTED and fail is None else "00" * 32)
        yield "review", dict(c_root=batch.root.hex(), rust_root=bond.root.hex(), mask=batch.mask, modules=modules), None

    def task(self, batch: int, idx: int, item: int) -> str:
        return f"v5.1:{self.escrow.chain_id}:{self.escrow.address}:{batch}:{idx}:{item}"

    def assignment(self, batch, bond, live: list[int], items, sources, block_hash: str, budget_s: int) -> tuple[dict, dict]:
        """One request about every live function, each next to a control, under ids that say nothing. Also {id: (function, which, Rust)}."""
        jobs, back = [], {}
        for i in live:
            wrong = control(items[i]["c"], tuple(examples_of(items[i])), sources[i], f"{block_hash}|{i}")
            require(build.compile_rust(wrong) != build.compile_rust(sources[i]), "the translation is the control")
            public, names = rnd.blind({"paid": sources[i], "control": wrong}, f"{block_hash}|{i}")
            back |= {pid: (i, which, public[pid]) for pid, which in names.items()}
            jobs.append(dict(task_id=self.task(batch.id, bond.idx, i), c_src=items[i]["c"], examples=items[i]["examples"], targets=public))
        return dict(jobs=jobs, block_hash=block_hash, budget_s=budget_s), back

    def search(self, batch, bond, items, sources, votes, now):
        """Ask every breaker, a few times in the window. Validators take turns: a later one steps in when the earlier is a third of a
        pass late."""
        if not batch.reviewed_by <= now < batch.end - 2 or not bond.live:
            return
        due = int((now - batch.reviewed_by) * PASSES / (batch.end - batch.reviewed_by) - self.turn / 3 + 1)
        done = {v["proof"]["block"] for v in votes if v["proof"] and self.holds(batch, bond, items, sources, v)}
        if len(done) >= due:
            return
        live, breakers = bits(bond.live), self.breakers()
        request, _ = self.assignment(batch, bond, live, items, sources, self.escrow.block_hash(now), self.budget_s)

        def ask(b):
            transcript: dict = {}
            try:
                protocol.call(b["url"], "/break", request, self.hotkey, b["hotkey"], timeout=2 * len(live) * self.budget_s + 60, transcript=transcript)
                return str(b["uid"]), dict(hotkey=b["hotkey"], transcript=transcript)
            except Exception as e:  # an unreachable breaker earns nothing here
                self.log(f"  breaker uid {b['uid']}: {type(e).__name__} {e}")
        with ThreadPoolExecutor(16) as pool:
            replies = dict(r for r in pool.map(ask, breakers) if r)
        if not replies:
            return
        proof = dict(caller=self.hotkey.ss58_address, budget_s=self.budget_s, block=now, live=live, replies=replies)
        kills, payees = self.read_replies(batch, bond, items, sources, proof)
        for item, (breaker, witness, cap) in kills.items():
            yield "kill", dict(item=item, breaker=breaker, witness=witness, cap=cap), proof
        if payees and len(kills) < len(live):
            yield self.coverage_vote(batch, bond, kills, payees, proof)

    def read_replies(self, batch, bond, items, sources, proof) -> tuple[dict, list]:
        """From the breakers' signed answers alone: {function: (address, witness, cap)}, and who caught the control in every one."""
        known = {b["hotkey"]: b["uid"] for b in self.breakers()}
        live = proof["live"]
        require(batch.reviewed_by <= proof["block"] < batch.end and live and live == sorted(set(live)) and live[-1] < batch.count, "not a search from the window")
        expected, back = self.assignment(batch, bond, live, items, sources, self.escrow.block_hash(proof["block"]), proof["budget_s"])
        breaks: dict[int, list] = {}
        payees = []
        for uid, r in sorted(proof["replies"].items()):
            require(known.get(r["hotkey"]) == int(uid), "not a registered breaker")
            asked, answer = v4_votes.exchange(r["transcript"], "/break", r["hotkey"], proof["caller"])
            require(asked == expected, "the breaker was asked something else")
            payee = answer.get("payee")
            if not isinstance(payee, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", payee) or not self.escrow.identity(payee, "breaker"):
                continue  # nowhere to pay
            payee, caught, broke = to_checksum_address(payee), set(), []
            try:
                require(len(answer["witnesses"]) <= 2 * len(live), "more answers than questions")
                for w in answer["witnesses"]:
                    i, which, rust = back.get(w["target"], (None, None, None))
                    if which and job._replay_kill(items[i]["c"], rust, w):
                        if which == "paid":
                            broke.append((i, (len(w["hex"]), payee, w["hex"], w["cap"])))
                        else:
                            caught.add(i)
            except (Refused, *NONSENSE):
                continue  # one breaker's nonsense earns nothing and costs the others nothing
            for i, found in broke:
                breaks.setdefault(i, []).append(found)
            if caught == set(live):
                payees.append(payee)
        seed = self.escrow.block_hash(batch.reviewed_by)  # shortest input first, then a lottery nobody could prepare for
        kills = {i: min(found, key=lambda a: (a[0], hashlib.sha256(f"{seed}|{i}|{a[1]}".encode()).digest()))[1:] for i, found in breaks.items()}
        return kills, sorted(set(payees), key=lambda a: int(a, 16))

    def coverage_vote(self, batch, bond, kills, payees, proof):
        """Pay everyone who caught the control in every function, for the functions that nobody broke."""
        mask = sum(1 << i for i in proof["live"] if i not in kills)
        return "coverage", dict(mask=mask, evidence=keccak(canonical([self.task(batch.id, bond.idx, 0), proof])).hex(), payees=payees), proof

    def confirm_kills(self, batch, bond, items, sources, votes, now):
        """A kill is an input. Whoever reported it, run it."""
        for v in votes:
            a = v["args"]
            if v["stage"] != "kill" or not bond.live >> a["item"] & 1 or a["breaker"] == NOBODY:
                continue
            if self.holds(batch, bond, items, sources, v):
                yield "kill", a, v["proof"]

    def cover(self, batch, bond, items, sources, votes, now):
        """Search the survivors ourselves, and after the window confirm who earned the coverage. The search is the slow part, so it
        runs while the breakers still do. What it finds waits until the window is over, because a breaker may find it too."""
        if now < batch.reviewed_by or not bond.live:
            return
        key = (batch.id, bond.idx)
        if key not in self.audited:
            salt, found = self.escrow.block_hash(batch.review), {}
            for i in bits(bond.live):
                hit = rnd.audit([dict(id="x", task_id="t", rust=sources[i])], {"t": SimpleNamespace(c_src=items[i]["c"])}, salt, corpus=examples_of(items[i]))
                if hit:
                    found[i] = hit["x"]
            self.audited[key] = found
            self.due = self.due or bool(found)
        if now < batch.end:
            return
        broken = self.audited[key]
        for i, (witness, cap) in broken.items():
            if bond.live >> i & 1:
                yield "kill", dict(item=i, breaker=NOBODY, witness=witness, cap=cap), None
        # Coverage is for work that survived. What the audit broke is refunded first, and nobody is paid for having checked it.
        if any(bond.live >> i & 1 for i in broken):
            return
        for v in sorted((v for v in votes if v["stage"] == "coverage"), key=lambda v: (v["args"]["evidence"], v["action"])):  # everyone in one order
            mask = v["args"]["mask"] & bond.live & ~batch.covered
            if mask and self.holds(batch, bond, items, sources, v):
                yield "coverage", {**v["args"], "mask": mask}, v["proof"]
                return

    def collect(self):
        """An audit kill pays nobody, so nobody else would send it."""
        done = []
        for (i, idx), broken in self.audited.items():
            if not broken or i in self.over:
                continue
            self.due = True  # until it is settled, look again
            batch = self.escrow.batch(i)
            live = self.escrow.bond(i, idx).live if batch.end <= self.escrow.height() < batch.close else 0
            found = self.decision(i, idx, "kill", lambda a: a["breaker"] == NOBODY and live >> a["item"] & 1) if live else None
            if found:
                args, votes = found
                self.escrow.send(f"kill(uint256,uint8,uint8,address,bytes,uint32,{v5.VOTE_ABI})", i, idx, args["item"], NOBODY,
                                 bytes.fromhex(args["witness"]), args["cap"], votes)
                done.append(f"batch {i}: sent an audit kill")
                self.log(done[-1])
        return done


def post(escrow: Escrow, board, items: list, fee_each: int, *, ttl: int = 60, window: int = 60, audit: int = 30) -> int:
    """The customer's only step. Everything after it happens by itself."""
    root = job_root(items)
    check_job({"items": items}, SimpleNamespace(count=len(items), root=root))
    for item in items:  # refuse here what the subnet could not judge
        require(job.hidden_tests(item["c"], examples_of(item), "check", n=8), "the C is undefined on every example")
    receipt = escrow.send("postBatch(bytes32,uint8,uint32,uint32,uint32)", root, len(items), window, audit, ttl, value=fee_each * len(items))
    topic = "0x" + keccak(text="Posted(uint256,address,bytes32,uint8,uint256,uint48,uint32,uint32)").hex()
    batch = int(next(l for l in receipt["logs"] if l["topics"][0] == topic)["topics"][1], 16)
    board.put(f"{batch}/job", {"items": items})
    return batch


def recheck(escrow: Escrow, board, breakers, number: int, say=print) -> bool:
    """Judge a job again as a stranger: what the chain and the board hold, and what follows from it. Reads only, and needs no key.
    It trusts the chain and the list of registered breakers."""
    me, fine = Validator(escrow, board, breakers, None, log=lambda m: None), []

    def note(ok, text: str):
        fine.append(bool(ok))
        say(f"  {'ok  ' if ok else 'FAIL'} {text}")
    batch, doc = escrow.batch(number), board.get(f"{number}/job")
    check_job(doc, batch)
    items = doc["items"]
    note(True, f"the board holds what {batch.customer} posted: {batch.count} function(s), fee {batch.fee / 1e18:g} TAO each")
    for idx in range(batch.bonds):
        bond, who = escrow.bond(number, idx), f"bond {idx}"
        if not bond.disclosed:
            say(f"       {who}: {bond.owner} {'never published its Rust' if escrow.height() >= batch.review else 'has not published its Rust yet'}")
            continue
        sources, votes = board.get(f"{number}/{idx}/rust"), board.get(f"{number}/{idx}/votes")
        note(check_sources(sources, batch) == bond.root, f"{who}: the board holds the Rust that {bond.owner} committed to")
        sources, signers = sources["sources"], {}
        for v in votes:
            signers.setdefault(v["action"], set()).add(check_vote(escrow, number, idx, v)[0])
        note(votes, f"{who}: {len(votes)} votes, every one signed by a registered validator")
        _, mine, _ = next(me.review(batch, SimpleNamespace(idx=idx, root=bond.root, reviewed=False), items, sources, [], batch.review))
        passed = [i for i, m in enumerate(mine["modules"]) if m != "00" * 32]
        same = [v for v in votes if v["stage"] == "review" and v["args"] == mine]
        note(len({v["signer"] for v in same}) >= 2, f"{who}: 400 hidden tests, drawn from a block after the Rust was public, repeat the review: {len(passed)} of {batch.count} pass")
        salt = escrow.block_hash(batch.review)
        broken = [i for i in passed if rnd.audit([dict(id="x", task_id="t", rust=sources[i])], {"t": SimpleNamespace(c_src=items[i]["c"])}, salt, corpus=examples_of(items[i]))]
        killed = {v["args"]["item"] for v in votes if v["stage"] == "kill"}
        note(set(broken) <= killed, f"{who}: our own search breaks {len(broken)} of them")
        searches = {v["proof"]["block"]: v for v in votes if v["proof"]}
        held = [v for v in votes if v["proof"] and me.holds(batch, bond, items, sources, v)]
        note(len(held) == sum(bool(v["proof"]) for v in votes), f"{who}: {len(searches)} searches of the breakers, and their signed answers support every vote about them")
        for v in votes:
            if v["stage"] == "coverage" and len(signers[v["action"]]) >= 2 and v["args"]["mask"]:
                say(f"       {who}: the validators agreed to pay {', '.join(v['args']['payees'])} for checking")
                break
    say(f"  {'settled' if batch.closed == batch.mask else 'not settled yet'}: the chain has closed {bin(batch.closed).count('1')} of {batch.count} function(s)")
    return all(fine)


def run(agent: Agent, block: float = 12) -> None:
    """`block` is the time between blocks. The public endpoint of the chain refuses those who ask too much, so sleep while nothing
    can be due."""
    while True:
        try:
            agent.step()
        except Exception as e:  # the chain or the board is away: look again later
            agent.log(f"{type(e).__name__} {str(e)[:200]}")
        time.sleep(agent.wait * block * random.uniform(1, 1.2))
