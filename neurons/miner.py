"""Quench miner: --role translator (C -> safe Rust) or --role breaker (find inputs where Rust != C).

  python neurons/miner.py --role translator --wallet quench-ops --hotkey translator1 --port 8101
  python neurons/miner.py --role breaker    --wallet quench-ops --hotkey breaker1    --port 8102

Only validators registered on the subnet with a permit may call (refreshed every few minutes).
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quench import build, chain, fuzz, harvest, judge, protocol, translate  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402


class ValidatorGate:
    def __init__(self, sub, netuid: int, refresh_s: int = 300):
        self.sub, self.netuid, self.refresh_s = sub, netuid, refresh_s
        self.allowed: set[str] = set()
        self.at = 0.0
        self.lock = threading.Lock()

    def __call__(self, hotkey: str) -> bool:
        with self.lock:
            if time.time() - self.at > self.refresh_s or hotkey not in self.allowed:
                self.allowed = {n["hotkey"] for n in chain.neurons(self.sub, self.netuid) if n["permit"]}
                self.at = time.time()
            return hotkey in self.allowed


def translator_routes(hotkey: str, fixture: str | None):
    store: dict[str, str] = {}

    def commit(caller, req):
        task_id, c_src = str(req["task_id"]), req["c_src"]
        if fixture:  # test fixture only: submits the family's reference or known-wrong translation
            fam = FAMILIES[req["family"]]
            rust = make_task(req["family"], int(req["seed"])).render(
                fam.rust_reference if fixture == "reference" else fam.rust_naive)
        else:
            rust = translate.translate(c_src, log=lambda m: print(f"[translate {task_id}] {m}", flush=True))
        if rust is None:
            return {"commit": None}
        store[task_id] = rust
        return {"commit": protocol.commitment(rust, hotkey, task_id)}

    def reveal(caller, req):
        return {"rust": store.pop(str(req["task_id"]), None)}

    return {"/commit": commit, "/reveal": reveal}


def breaker_routes():
    def brk(caller, req):
        jobs = req.get("jobs") or [req]
        budget = min(float(req.get("budget_s", 20)), 60)
        found = []
        for job in jobs:
            c_wasm = build.compile_c(job["c_src"])
            corpus = []
            if job.get("family") in FAMILIES:  # structure-aware seeds from the public family generator
                corpus = hidden_inputs(make_task(job["family"], int(job["seed"])), 64, salt=f"breaker:{job['task_id']}")
            for target, rust in job["targets"].items():
                v, wasm = judge.admit_translation(rust)
                if wasm is None:
                    continue
                t0 = time.monotonic()  # half the per-target budget to the symbolic tier, the rest to fuzzing
                hit = harvest.find(c_wasm, wasm, rust, corpus or [(b"", 64)], budget_s=budget / 2) or fuzz.find_divergence(
                    c_wasm, wasm, budget_s=max(1.0, budget - (time.monotonic() - t0)), seed=hash(target) & 0xFFFF,
                    corpus=corpus, tokens=fuzz.constants(wasm, rust))
                if hit:
                    found.append({"target": target, "hex": hit[0].hex(), "cap": hit[1]})
                    print(f"[break {job['task_id']}] {target}: {hit[0].hex()} cap={hit[1]}", flush=True)
        return {"witnesses": found}

    return {"/break": brk}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", choices=["translator", "breaker"], required=True)
    ap.add_argument("--wallet", required=True)
    ap.add_argument("--hotkey", required=True)
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--ip", default=None, help="address published on chain (default: LAN address)")
    ap.add_argument("--no-serve", action="store_true", help="don't (re)publish the endpoint on chain")
    ap.add_argument("--fixture", choices=["reference", "naive"], help="translator test fixture instead of the LLM")
    a = ap.parse_args()

    sub = chain.connect(a.network)
    w = chain.wallet(a.wallet, a.hotkey)
    role = chain.ROLE_TRANSLATOR if a.role == "translator" else chain.ROLE_BREAKER
    a.ip = a.ip or chain.lan_ip()
    if not a.no_serve:
        chain.serve(sub, w, a.netuid, a.ip, a.port, role)
        print(f"published {a.ip}:{a.port} role={a.role} on netuid {a.netuid}", flush=True)
    routes = translator_routes(w.hotkey.ss58_address, a.fixture) if a.role == "translator" else breaker_routes()
    srv = protocol.serve(a.port, w.hotkey, routes, ValidatorGate(sub, a.netuid))
    print(f"{a.role} {w.hotkey.ss58_address} listening on :{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
