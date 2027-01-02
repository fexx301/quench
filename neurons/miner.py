"""Quench miner: --role translator (C -> safe Rust) or --role breaker (find inputs where Rust != C, or prove
there are none up to some length).

  python neurons/miner.py --role translator --wallet quench-ops --hotkey translator1 --port 8101
  python neurons/miner.py --role breaker    --wallet quench-ops --hotkey breaker1    --port 8102
  python neurons/miner.py --role breaker    --wallet quench-test --hotkey miner1     --relay      (no open port needed)

An unknown caller's hotkey triggers at most one rate-limited metagraph refresh, so strangers can't
make the miner hammer the chain. A translator holds a bounded number of unrevealed commitments. A
breaker attacks its targets in parallel across CPU cores (--workers) and counts the rounds each target
has been attacked, so every round of its break window fuzzes from a fresh seed instead of repeating the
last; the seed also includes the breaker's hotkey, so two breakers running this code search different
inputs. It doesn't carry the fuzzer's corpus between rounds. One target that fails to compile doesn't
stop the others.

What a breaker cannot break it tries to prove, one paying length after another (round.RUNGS). Rounds are an hour
apart, so it goes on proving in between, on one core at low priority (--no-idle turns that off).
"""
from __future__ import annotations

import argparse
import hashlib
import multiprocessing
import os
import socket
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quench import build, chain, fuzz, harvest, judge, protocol, prove, relay, round as rnd, rules, translate  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402

MAX_PENDING_COMMITS = 64
MAX_CORPUS_TARGETS = 128
HAND_IN_S = 30  # a validator waits as if every target were attacked one after another, and a minute more. Stop this long after the former


class ValidatorGate:
    def __init__(self, sub, netuid: int, refresh_s: int = 300, unknown_cooldown_s: float = 30.0, admits=lambda n: n["permit"]):
        self.sub, self.netuid, self.admits = sub, netuid, admits
        self.refresh_s, self.unknown_cooldown_s = refresh_s, unknown_cooldown_s
        self.allowed: set[str] = set()
        self.at = 0.0
        self.lock = threading.Lock()

    def __call__(self, hotkey: str) -> bool:
        with self.lock:
            age = time.time() - self.at
            need = age > self.refresh_s or (hotkey not in self.allowed and age > self.unknown_cooldown_s)
            if need:
                self.allowed = {n["hotkey"] for n in chain.neurons(self.sub, self.netuid) if self.admits(n)}
                self.at = time.time()
            return hotkey in self.allowed


def llm_translate(task_id: str, c_src: str, examples=()) -> str | None:
    return translate.translate(c_src, log=lambda m: print(f"[translate {task_id}] {m}", flush=True), careful=True, examples=examples)


def rules_translate(task_id: str, c_src: str) -> str | None:
    """No model and no cost per job, but only for C inside the supported subset."""
    try:
        return rules.translate(c_src)
    except (rules.Unsupported, build.CompileError, RecursionError) as e:
        print(f"[translate {task_id}] rules declined: {type(e).__name__} {str(e)[:200]}", flush=True)
        return None


def either_translate(task_id: str, c_src: str, examples=()) -> str | None:
    """The model while it can answer, and the free rules when it cannot. The model's Rust scores higher
    (docs/quality.md), but a spent budget or a provider failure should not cost a whole round."""
    try:
        rust = llm_translate(task_id, c_src, examples)
    except build.CompileError:
        raise  # the C itself is at fault, so the rules cannot help
    except Exception as e:  # budget reached, empty reply, network or provider error. None means it never got it right
        print(f"[translate {task_id}] model unavailable: {type(e).__name__} {str(e)[:200]}", flush=True)
        rust = None
    if rust is None:
        rust = rules_translate(task_id, c_src)
        print(f"[translate {task_id}] {'answered by the rules' if rust else 'no answer'}", flush=True)
    return rust


STRATEGIES = {"either": either_translate, "llm": llm_translate, "rules": rules_translate}


def translator_routes(hotkey: str, make_rust=llm_translate):
    store: OrderedDict[str, str] = OrderedDict()
    lock = threading.Lock()

    def commit(caller, req):
        task_id, c_src = str(req["task_id"]), req["c_src"]  # translators get the C only, never family or seed
        if not isinstance(c_src, str):
            return {"commit": None}
        rust = make_rust(task_id, c_src)
        if rust is None:
            return {"commit": None}
        with lock:
            store[task_id] = rust
            store.move_to_end(task_id)
            while len(store) > MAX_PENDING_COMMITS:
                store.popitem(last=False)
        return {"commit": protocol.commitment(rust, hotkey, task_id)}

    def reveal(caller, req):
        with lock:
            return {"rust": store.pop(str(req["task_id"]), None)}

    return {"/commit": commit, "/reveal": reveal}


class Proofs:
    """The longest proof found for each target, what was claimed to validators, and a worker that keeps lengthening them."""
    FIRST_TRY_S = 30      # after a failure the length above gets a try, then both again with four times longer
    TRIES = 6
    FORGET_S = 3 * 3600   # targets no validator has asked about lately
    KEEP = 200_000_000    # characters of claimed proofs held for validators to fetch

    def __init__(self):
        self.lock = threading.Lock()
        self.targets: OrderedDict[str, dict] = OrderedDict()
        self.claimed: OrderedDict[str, str] = OrderedDict()

    def see(self, key: str, c_wasm: bytes, rust: str, examples: list, done: int) -> dict:
        """`done` is how far somebody has been paid for already."""
        with self.lock:
            t = self.targets.setdefault(key, dict(c=c_wasm, rust=rust, examples=examples, bytes=0, packed=None, sha256=None,
                                                  witness=None, tries=0, done=0))
            t.update(seen=time.time(), done=max(t["done"], done))
            self.targets.move_to_end(key)
            while len(self.targets) > MAX_CORPUS_TARGETS:
                self.targets.popitem(last=False)
            return t

    def add(self, t: dict, length: int, proof: bytes) -> None:
        with self.lock:
            if length > t["bytes"]:
                t.update(bytes=length, sha256=hashlib.sha256(proof).hexdigest(), packed=prove.pack(proof), tries=0)

    def claim(self, target: str, t: dict) -> dict | None:
        """Kept from here on under its hash: the validator fetches it a little later, when a longer one may have replaced it."""
        with self.lock:
            if not rnd.new_rungs(t["done"], t["bytes"]):
                return None
            self.claimed[t["sha256"]] = t["packed"]
            self.claimed.move_to_end(t["sha256"])
            while len(self.claimed) > 1 and sum(map(len, self.claimed.values())) > self.KEEP:
                self.claimed.popitem(last=False)
            return {"target": target, "bytes": t["bytes"], "sha256": t["sha256"]}

    def next(self) -> tuple[dict, int] | None:
        """The least proven target that still has a length worth trying."""
        with self.lock:
            now, ready = time.time(), []
            for k, t in self.targets.items():
                above = [r for r in rnd.RUNGS if r > max(t["bytes"], t["done"])]
                length = above[t["tries"] % min(2, len(above))] if above else None
                if length and not t["witness"] and t["tries"] < self.TRIES and now - t["seen"] < self.FORGET_S:
                    ready.append((t["tries"], length, k))
            return (self.targets[min(ready)[2]], min(ready)[1]) if ready else None

    def work(self) -> None:
        while True:
            job = self.next()
            if job is None:
                time.sleep(5)
                continue
            t, length = job
            try:
                wasm = judge.admit_translation(t["rust"])[1]
                r = prove.search(t["c"], wasm, length, seconds=self.FIRST_TRY_S * 4 ** (t["tries"] // 2), examples=t["examples"], nice=10)
            except Exception as e:
                r = {"result": f"{type(e).__name__} {e}"}
            if r["result"] == "proved":
                self.add(t, length, r["proof"])
                print(f"[prove] {length} bytes in {(r['build_ms'] + r['solve_ms']) / 1000:.0f} s", flush=True)
            elif r["result"] == "broken":
                t["witness"] = (r["hex"], min(r["cap"], 4096))
                print(f"[prove] broken at {length} bytes: {r['hex']}", flush=True)
            else:
                t["tries"] += 1


def _break_one_target(args: tuple) -> tuple[str, str, tuple[str, int] | None, tuple[int, bytes] | None] | None:
    """Worker entrypoint (top-level picklable for `ProcessPoolExecutor`): a witness, or how far it could be proven."""
    task_id, c_wasm, target, rust, corpus, budget, seed, first_look, proven, until = args
    if time.monotonic() > until - 1:  # on a slow machine: what is found already counts only if it is handed in
        return None
    v, wasm = judge.admit_translation(rust)
    if wasm is None:
        return None
    t0 = time.monotonic()
    budget = max(0.5, min(budget, until - t0))
    best = hit = None
    if first_look:  # a third of the time: the prover finds any bug that a short input reaches
        best, hit = prove.climb(c_wasm, wasm, rnd.RUNGS, examples=corpus, seconds=budget / 3, start=proven)
    # Isolated per-process z3.Context() + lazy early exit -> no Z3_LOCK contention across cores!
    if hit is None:
        hit = harvest.find(c_wasm, wasm, rust, corpus or [(b"", 64)], budget_s=budget / 3 if first_look else budget / 2, use_lock=False)
    if hit is None:
        rem = max(0.5, budget - (time.monotonic() - t0))
        hit = fuzz.find_divergence(c_wasm, wasm, budget_s=rem, seed=seed, corpus=corpus,
                                   tokens=fuzz.constants(wasm, rust))
    return task_id, target, (hit[0].hex(), hit[1]) if hit else None, (best["bytes"], best["proof"]) if best else None


def breaker_routes(workers: int | None = None, hotkey: str = "", idle: bool = False, payee: str | None = None):
    """`payee` is the EVM address escrow jobs should pay. It goes into every signed answer."""
    max_workers = max(1, workers or min(8, os.cpu_count() or 1))
    proofs = Proofs()
    can_prove = prove.built()
    if not can_prove:
        print("not proving: build it with cargo build --release --offline --manifest-path prover/Cargo.toml", flush=True)
    elif idle:
        threading.Thread(target=proofs.work, daemon=True).start()
    # per target (C hash + Rust hash): how many rounds it has been attacked, so each round gets a fresh seed
    corpus_cache: OrderedDict[str, list[tuple[bytes, int]]] = OrderedDict()
    cache_lock = threading.Lock()

    def brk(caller, req):
        began, jobs = time.monotonic(), req.get("jobs") or [req]
        if not isinstance(jobs, list):
            return {"witnesses": []}
        budget = max(0.5, min(float(req.get("budget_s", 20)), 60.0))
        work_items = []
        known: dict[str, dict] = {}  # target -> what we know about it
        found = []
        for job in jobs:
            if not isinstance(job, dict) or not isinstance(job.get("c_src"), str) or not isinstance(job.get("targets"), dict):
                continue
            try:
                c_wasm = build.compile_c(job["c_src"])
            except Exception as e:
                print(f"[break {job.get('task_id')}] compile_c skipped: {e}", flush=True)
                continue
            c_hash = hashlib.sha256(job["c_src"].encode()).hexdigest()[:16]
            base_corpus: list[tuple[bytes, int]] = []
            if job.get("family") in FAMILIES:  # structure-aware seeds from the public family generator
                base_corpus = hidden_inputs(make_task(job["family"], int(job["seed"])), 64,
                                            salt=f"breaker:{job['task_id']}")
            elif isinstance(job.get("examples"), list):  # customer job examples
                for item in job["examples"][:256]:
                    try:
                        base_corpus.append((bytes.fromhex(item[0]), int(item[1])))
                    except (ValueError, TypeError, IndexError):
                        pass
            for target, rust in job["targets"].items():
                if not isinstance(rust, str):
                    continue
                tkey = f"{c_hash}:{hashlib.sha256(rust.encode()).hexdigest()[:16]}"
                with cache_lock:
                    prev = corpus_cache.get(tkey)
                    round_idx = len(prev) if prev else 0
                    # a new seed each round, so a target pending for its 20-round window isn't fuzzed with one stream 20 times
                    corpus_cache[tkey] = (prev or []) + [(b"", round_idx)]
                    corpus_cache.move_to_end(tkey)
                    while len(corpus_cache) > MAX_CORPUS_TARGETS:
                        corpus_cache.popitem(last=False)
                # the hotkey makes each breaker's search its own: without it, every copy of this code replays one stream
                seed = int(hashlib.sha256(f"{hotkey}|{tkey}|{round_idx}|{target}".encode()).hexdigest()[:8], 16)
                done = (job.get("proven") or {}).get(target, 0) if isinstance(job.get("proven"), dict) else 0
                t = known[str(target)] = proofs.see(tkey, c_wasm, rust, base_corpus, done if type(done) is int else 0)
                if t["witness"]:  # found while proving, since the last request
                    found.append({"target": str(target), "hex": t["witness"][0], "cap": t["witness"][1]})
                else:
                    work_items.append((str(job.get("task_id", "")), c_wasm, str(target), rust, base_corpus, budget, seed,
                                       can_prove and round_idx == 0, t["done"]))

        # The newest first: most is left to find there, if the time runs out.
        until = began + budget * len(work_items) + HAND_IN_S
        work_items = [(*item, until) for item in reversed(work_items)]
        if len(work_items) <= 1 or max_workers == 1:
            results = [_break_one_target(item) for item in work_items]
        else:
            # forkserver, not fork: forking this threaded HTTP server can copy a lock another request holds, and the
            # worker then waits on it forever (both live breakers hung this way on Dec 13 under 3 concurrent callers)
            with ProcessPoolExecutor(max_workers=min(max_workers, len(work_items)),
                                     mp_context=multiprocessing.get_context("forkserver")) as pool:
                results = list(pool.map(_break_one_target, work_items))
        for res in results:
            if res is not None:
                tid, target, witness, proof = res
                if witness:
                    known[target]["witness"] = witness
                    found.append({"target": target, "hex": witness[0], "cap": witness[1]})
                    print(f"[break {tid}] {target}: {witness[0]} cap={witness[1]}", flush=True)
                elif proof:
                    proofs.add(known[target], *proof)
        claims = [proofs.claim(k, t) for k, t in known.items() if not t["witness"]]
        return {"witnesses": found, "proofs": [c for c in claims if c]} | ({"payee": payee} if payee else {})

    return {"/break": brk, "/proof": lambda caller, req: {"proof": proofs.claimed.get(str(req.get("sha256")))}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", choices=["translator", "breaker"], required=True)
    ap.add_argument("--wallet", required=True)
    ap.add_argument("--hotkey", required=True)
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--port", type=int, help="the open port to listen on")
    ap.add_argument("--relay", nargs="?", const="quenchai.duckdns.org:8110", metavar="HOST:PORT",
                    help="instead of --port and --ip: ask this relay for work, with no public address or open port (default: %(const)s)")
    ap.add_argument("--strategy", choices=sorted(STRATEGIES), default="either",
                    help="translator only: a model, fixed rules, or the model with the rules as a fallback")
    ap.add_argument("--workers", type=int, default=None, help="parallel breaker worker processes (default: min(8, cores))")
    ap.add_argument("--payee", help="breaker only: the EVM address, linked to this hotkey, that escrow jobs should pay")
    ap.add_argument("--no-idle", action="store_true", help="breaker only: don't go on proving between requests")
    ap.add_argument("--ip", default=None, help="address published on chain (default: LAN address)")
    ap.add_argument("--no-serve", action="store_true", help="never publish the endpoint on chain")
    a = ap.parse_args()
    if not a.relay and not a.port:
        ap.error("give --port, or --relay if this machine has no open port")
    if a.relay:
        host, port = a.relay.rsplit(":", 1)
        a.ip, a.port = socket.gethostbyname(host), int(port)

    sub = chain.connect(a.network)
    w = chain.wallet(a.wallet, a.hotkey)
    role = chain.ROLE_TRANSLATOR if a.role == "translator" else chain.ROLE_BREAKER
    if not a.no_serve:  # publishes only when the chain's copy is stale (first run, or the address changed)
        chain.keep_published(a.network, w, a.netuid, a.port, role, ip=a.ip, log=lambda m: print(m, flush=True))
    routes = translator_routes(w.hotkey.ss58_address, STRATEGIES[a.strategy]) if a.role == "translator" else breaker_routes(a.workers, w.hotkey.ss58_address, idle=not a.no_idle, payee=a.payee)
    if a.relay:
        relay.attach(f"http://{a.relay}", w.hotkey, routes, ValidatorGate(sub, a.netuid), log=lambda m: print(m, flush=True))
    srv = protocol.serve(a.port, w.hotkey, routes, ValidatorGate(sub, a.netuid))
    print(f"{a.role} {w.hotkey.ss58_address} listening on :{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
