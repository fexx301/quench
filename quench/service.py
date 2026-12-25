"""A paid check of safe Rust against the C it replaces, for anyone who holds this subnet's gamma.

Gamma is a dollar credit that is made by burning a subnet's alpha. A customer spends some at our hotkey on chain, then signs requests
with the hotkey that spent it (Bittensor's `btauth/1`, so `btcli service call` works). Here we read what was spent, subtract what its
checks cost, and run one: hidden tests, an attack, and a proof as far as one is found in the time. The report is signed by our hotkey,
so the customer can show it to others. A request we cannot work on costs nothing. docs/service.md is the customer's guide.

`python -m quench.service` reads one request from stdin and prints the report. The website runs that in a process of its own.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

from . import build, fuzz, harvest, job, judge, prove, round as rnd, sandbox
from .c_adapter import adapt

ROOT = Path(__file__).resolve().parent.parent
UNIT = 10**9                    # one gamma, which is one dollar
PRICE = UNIT // 10              # a check
ATTACK, PROOF = 10, 15          # seconds. The standard clients wait 60 for an answer
DEADLINE = 55
MAX_REQUEST = 700_000           # bytes
MAX_EXAMPLES = 256


class Unusable(ValueError):
    """A request we cannot work on, in words for the customer. It costs nothing."""


def check(c: str, rust: str, function: str = "target", examples=()) -> dict:
    """The report. `examples` are [hex input, output capacity] pairs that show what inputs look like."""
    started = time.monotonic()
    if not all(isinstance(x, str) for x in (c, rust, function)) or not isinstance(examples, (list, tuple)) or len(examples) > MAX_EXAMPLES:
        raise Unusable(f"send c and rust as text, and at most {MAX_EXAMPLES} examples")
    try:
        cases = [(bytes.fromhex(h), cap) for h, cap in examples] or [(bytes(range(n)), 4096) for n in range(0, 33, 4)]
        if any(len(d) > 4096 or type(cap) is not int or not 0 <= cap <= 4096 for d, cap in cases):
            raise ValueError
    except (TypeError, ValueError):
        raise Unusable("an example is [hex input, output capacity], each up to 4096 bytes") from None
    try:
        source = adapt(c, function)
        c_wasm = build.compile_c(source)
    except (ValueError, RuntimeError, build.CompileError) as e:
        raise Unusable(f"the C does not compile here: {str(e)[-800:]}") from None
    gate, wasm = judge.admit_translation(rust)
    if wasm is None:
        raise Unusable(f"the Rust was refused, {gate.code}: {gate.detail[-800:]}")
    tests = job.hidden_tests(source, cases, secrets.token_hex(16))
    if not tests:
        raise Unusable("the C is undefined on every input we tried. Send a few examples")
    c_run, rust_run = sandbox.Runner(c_wasm), sandbox.Runner(wasm)
    hit = next((t for t in tests if judge.check_witness_runners(c_run, rust_run, *t).code == judge.SEMANTIC_DIVERGENCE_CAUGHT), None)
    hit = hit or harvest.find(c_wasm, wasm, rust, cases, budget_s=ATTACK / 4) or fuzz.find_divergence(
        c_wasm, wasm, budget_s=ATTACK * 3 / 4, seed=secrets.randbits(32), corpus=cases, tokens=fuzz.constants(wasm, rust))
    best = None
    if not hit:
        best, hit = prove.climb(c_wasm, wasm, rnd.RUNGS, examples=cases, seconds=PROOF, gates=min(prove.GATES, rnd.AUDIT_GATES))
    report = dict(verdict="broken" if hit else "held", tests=len(tests), proven_bytes=best["bytes"] if best and not hit else 0,
                  c_sha256=hashlib.sha256(c.encode()).hexdigest(), rust_sha256=hashlib.sha256(rust.encode()).hexdigest(), function=function)
    if hit:
        report["witness"] = dict(hex=hit[0].hex(), cap=hit[1], why=judge.check_witness(c_wasm, wasm, *hit).detail)
        report["summary"] = "The Rust does something else than the C on the input in `witness`."
    else:
        known = f"It is proven for every input of up to {best['bytes']} bytes. " if best else ""
        report["summary"] = f"No difference found. {known}{'Beyond that' if best else 'No proof was found, so'} this is evidence, not proof."
        if best:
            report["proof"] = prove.pack(best["proof"])
    return report | {"seconds": round(time.monotonic() - started, 1)}


def run(request: dict) -> dict:
    """check() in a process of its own, without our keys in its environment, and with an end."""
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "RUSTUP_HOME", "CARGO_HOME", "QUENCH_NO_BWRAP") if k in os.environ}
    p = subprocess.Popen(["nice", "-n", "10", sys.executable, "-m", "quench.service"], cwd=ROOT, env=env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        out, _ = p.communicate(json.dumps(request).encode(), timeout=DEADLINE)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise Unusable("the check took too long. Try a smaller function") from None
    answer = json.loads(out or b"null")
    if not isinstance(answer, dict):
        raise RuntimeError("the check stopped without an answer")
    if "unusable" in answer:
        raise Unusable(answer["unusable"])
    return answer


def text(gamma: int) -> str:
    return f"{Decimal(gamma) / UNIT:.2f}"


class Accounts:
    """What each hotkey has spent at ours, less what its checks cost. `spent(hotkey)` reads the total from the chain."""

    def __init__(self, path: Path, spent):
        self.path, self.spent = path, spent
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS credit (hotkey TEXT PRIMARY KEY, seen INTEGER NOT NULL, total INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS charge (id INTEGER PRIMARY KEY, hotkey TEXT, gamma INTEGER, at INTEGER, state TEXT)")
            db.execute("UPDATE charge SET state='returned' WHERE state='running'")  # we stopped in the middle of these

    @contextlib.contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        finally:
            db.close()

    def balance(self, hotkey: str) -> dict:
        with self.db() as db:
            used = db.execute("SELECT COALESCE(SUM(gamma),0) FROM charge WHERE hotkey=? AND state<>'returned'", (hotkey,)).fetchone()[0]
            total = (db.execute("SELECT total FROM credit WHERE hotkey=?", (hotkey,)).fetchone() or (0,))[0]
        return dict(hotkey=hotkey, credited_usd=text(total), used_usd=text(used), remaining_usd=text(total - used))

    def look(self, hotkey: str) -> None:
        """Credit what the total on chain has grown by. It starts again from zero if the subnet is ever dissolved."""
        now = self.spent(hotkey)
        with self.db() as db:
            seen, total = db.execute("SELECT seen, total FROM credit WHERE hotkey=?", (hotkey,)).fetchone() or (0, 0)
            grown = now - seen if now >= seen else now
            if now != seen:
                db.execute("INSERT OR REPLACE INTO credit VALUES (?,?,?)", (hotkey, now, total + grown))

    def charge(self, hotkey: str, gamma: int) -> int | None:
        """Take the price before the work. None if the balance does not cover it."""
        with self.db() as db:
            used = db.execute("SELECT COALESCE(SUM(gamma),0) FROM charge WHERE hotkey=? AND state<>'returned'", (hotkey,)).fetchone()[0]
            total = (db.execute("SELECT total FROM credit WHERE hotkey=?", (hotkey,)).fetchone() or (0,))[0]
            if total - used < gamma:
                return None
            return db.execute("INSERT INTO charge(hotkey,gamma,at,state) VALUES (?,?,?,'running')", (hotkey, gamma, int(time.time()))).lastrowid

    def settle(self, charge: int, state: str) -> None:
        with self.db() as db:
            db.execute("UPDATE charge SET state=? WHERE id=?", (state, charge))


def canonical(report: dict) -> bytes:
    return json.dumps({k: v for k, v in report.items() if k != "signature"}, sort_keys=True, separators=(",", ":")).encode()


def signed_by(report: dict) -> bool:
    """Whether the hotkey named in a report really signed it."""
    from bittensor_core import Keypair
    try:
        return Keypair(ss58_address=report["service"]).verify(canonical(report), bytes.fromhex(report["signature"]))
    except (KeyError, TypeError, ValueError):
        return False


class Service:
    """The answers to a customer's requests: (HTTP code, JSON). `url` is where the public reaches us."""

    def __init__(self, keypair, url: str, accounts: Accounts, netuid: int, work=run):
        self.keypair, self.accounts, self.work, self.busy = keypair, accounts, work, threading.Lock()
        self.me = keypair.ss58_address
        docs = "https://github.com/fexx301/quench/blob/main/docs/service.md"
        self.public = {
            "/services.json": {
                "version": 1, "name": "Quench", "description": "Check safe Rust against the C it replaces: hidden tests, an attack, and a proof as far as one can be found.",
                "publishers": [{"netuid": netuid, "hotkey": self.me}], "services": [{"type": "openapi", "endpoint": f"{url}/service/openapi.json"}],
                "payments": [{"type": "gamma", "signature": "btauth/1", "balance": f"{url}/service/balance"}], "pricing": f"{url}/service/prices", "docs": docs},
            "/service/prices": {"currency": "USD", "checkTranslation": text(PRICE), "a request we cannot work on": "0.00"},
            "/service/openapi.json": {
                "openapi": "3.1.0", "info": {"title": "Quench", "version": "1.0.0"}, "servers": [{"url": url}],
                "components": {"securitySchemes": {"btauth": {"type": "apiKey", "in": "header", "name": "X-Bittensor-Signature"}}},
                "paths": {"/service/check": {"post": {
                    "operationId": "checkTranslation", "summary": "Check safe Rust against the C it replaces", "security": [{"btauth": []}],
                    "description": f"Compiles both, compares them on 400 hidden tests, attacks the Rust, and proves it right for every input up to some length if it can. Takes "
                                   f"about half a minute and costs {text(PRICE)} gamma. A request we cannot work on costs nothing.",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {
                        "type": "object", "required": ["c", "rust"], "properties": {
                            "c": {"type": "string", "description": "One C file. It defines int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap), or name another function"},
                            "rust": {"type": "string", "description": "#![no_std] Rust without unsafe that defines pub fn target(input: &[u8], out: &mut [u8]) -> i32"},
                            "function": {"type": "string", "default": "target", "description": "The C function to compare"},
                            "examples": {"type": "array", "items": {"type": "array"}, "description": "Pairs of hex input and output capacity that show what inputs look like"}}}}}},
                    "responses": {"200": {"description": "The signed report", "content": {"application/json": {"schema": {"type": "object"}}}},
                                  "402": {"description": "The balance does not cover it"}, "422": {"description": "We could not work on it. No charge"},
                                  "503": {"description": "Another check is running. No charge"}}}}}}}

    def balance(self, hotkey: str) -> tuple[int, dict]:
        with contextlib.suppress(Exception):  # without the chain, what we knew last
            self.accounts.look(hotkey)
        return 200, self.accounts.balance(hotkey)

    def check(self, headers, body: bytes) -> tuple[int, dict]:
        from bittensor import http_auth
        try:
            caller = http_auth.verify(headers, body, method="POST", path="/service/check", self_hotkey_ss58=self.me, expected_crypto_type=1, max_age=30).hotkey_ss58
        except http_auth.AuthError as e:
            return 401, {"error": "unauthorized", "detail": str(e)[:200]}
        try:
            request = json.loads(body)
            if not isinstance(request, dict) or not set(request) <= {"c", "rust", "function", "examples"} or not {"c", "rust"} <= set(request):
                raise ValueError
        except ValueError:
            return 422, {"error": "unusable", "detail": "send a JSON object with c and rust, and optionally function and examples"}
        if not self.busy.acquire(blocking=False):
            return 503, {"error": "busy", "detail": "another check is running, try again in half a minute"}
        charge, state = None, "returned"
        try:
            try:
                self.accounts.look(caller)
            except Exception:  # noqa: BLE001  the chain does not answer. What it told us before still counts
                pass
            charge = self.accounts.charge(caller, PRICE)
            if charge is None:
                return 402, {"error": "insufficient_balance", "price_usd": text(PRICE)} | self.accounts.balance(caller)
            report = self.work(request) | {"customer": caller, "service": self.me, "at": int(time.time()), "id": charge}
            report["signature"] = self.keypair.sign(canonical(report)).hex()
            state = "done"
            return 200, report
        except Unusable as e:
            return 422, {"error": "unusable", "detail": str(e), "charged_usd": "0.00"}
        except Exception:  # noqa: BLE001  our fault, whatever it was
            return 500, {"error": "failed", "detail": "the check failed on our side and cost nothing"}
        finally:
            if charge is not None:
                self.accounts.settle(charge, state)
            self.busy.release()


if __name__ == "__main__":
    try:
        answer = check(**json.loads(sys.stdin.buffer.read(MAX_REQUEST * 2)))
    except Unusable as problem:
        answer = {"unusable": str(problem)}
    print(json.dumps(answer))
