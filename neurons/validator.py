"""Quench validator: runs rounds, scores translators and breakers, sets weights on chain.

  python neurons/validator.py --wallet quench --hotkey default [--rounds 1] [--no-weights]

Every round is written to rounds/<block>.json with the previous round's hash (an audit chain).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quench import chain, protocol, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, make_task  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ROUNDS = ROOT / "rounds"
STATE = ROOT / "rounds" / "state.json"
EMA = 0.3
WEIGHTS_EVERY_BLOCKS = 101   # subnet weights_rate_limit is 100


def url(n):
    # miners on this same host publish its LAN address; reach them over loopback (host firewalls drop the LAN path)
    ip = "127.0.0.1" if n["ip"] == chain.lan_ip() else n["ip"]
    return f"http://{ip}:{n['port']}"


def pick_task(block_hash: str):
    fams = sorted(FAMILIES)
    h = int(block_hash, 16)
    return make_task(fams[h % len(fams)], h >> 8 & 0xFFFFFFFF)


def run_round(sub, w, netuid, timeout_s, break_budget_s, log):
    nodes = chain.neurons(sub, netuid)
    translators = [n for n in nodes if n["role"] == chain.ROLE_TRANSLATOR and n["ip"]]
    breakers = [n for n in nodes if n["role"] == chain.ROLE_BREAKER and n["ip"]]
    block, bh = chain.block_hash(sub)
    task, task_id = pick_task(bh), str(block)
    log(f"round {task_id}: task {task.family} seed {task.seed}; {len(translators)} translators, {len(breakers)} breakers")
    req = {"task_id": task_id, "c_src": task.c_src, "family": task.family, "seed": task.seed}
    kp = w.hotkey

    def ask(n, path, payload, t):
        try:
            return n, protocol.call(url(n), path, payload, kp, n["hotkey"], timeout=t)
        except Exception as e:  # unreachable or misbehaving miner scores zero this round
            log(f"  uid {n['uid']} {path}: {type(e).__name__} {e}")
            return n, None

    with ThreadPoolExecutor(16) as pool:
        commits = {n["uid"]: (n, r["commit"]) for n, r in pool.map(lambda n: ask(n, "/commit", req, timeout_s), translators)
                   if r and r.get("commit")}
        reveals = list(pool.map(lambda nc: ask(nc[0], "/reveal", {"task_id": task_id}, 30), commits.values()))
    subs = {}
    for n, r in reveals:
        rust = r and r.get("rust")
        if rust and protocol.commitment(rust, n["hotkey"], task_id) == commits[n["uid"]][1]:
            subs[n["uid"]] = rust
        else:
            log(f"  uid {n['uid']}: reveal missing or does not match commit")

    # hidden tests seeded by a block that did not exist when translators committed
    salt_block, salt = chain.block_hash(sub)
    results = rnd.evaluate_translations(task, subs, hidden_salt=salt)
    for u, t in results.items():
        log(f"  translator uid {u}: {t.verdict}{' (survived hidden tests)' if t.survived_hidden else ''}")

    targets = {str(u): subs[u] for u, t in results.items() if t.survived_hidden}
    target_wasm = {str(u): results[u].wasm for u in results if results[u].survived_hidden}
    canary_src, target_wasm[rnd.CANARY_ID] = rnd.canary(task, salt, base_src=next(iter(targets.values()), None))
    targets[rnd.CANARY_ID] = canary_src
    public, back = rnd.blind(targets, salt)
    breq = {"task_id": task_id, "c_src": task.c_src, "targets": public, "budget_s": break_budget_s}
    witnesses = []
    with ThreadPoolExecutor(16) as pool:
        for n, r in pool.map(lambda n: ask(n, "/break", breq, break_budget_s * len(public) + 60), breakers):
            for wt in (r or {}).get("witnesses", [])[:64]:
                target = back.get(str(wt.get("target")), "unknown")
                witnesses.append((n["uid"], target, str(wt.get("hex", "")), int(wt.get("cap", 0))))
    kills, invalid = rnd.judge_witnesses(task, target_wasm, witnesses)
    for target, (b, hx) in kills.items():
        log(f"  breaker uid {b} broke {target} with {hx}")
    scores = rnd.score(results, kills, [n["uid"] for n in breakers])
    record = {"task_id": task_id, "block_hash": bh, "family": task.family, "seed": task.seed, "params": task.params,
              "hidden_salt_block": salt_block, "hidden_salt": salt,
              "translations": {u: {"verdict": t.verdict, "survived_hidden": t.survived_hidden, "rust": subs.get(u),
                                   "detail": t.detail} for u, t in results.items()},
              "witnesses": witnesses, "kills": kills, "invalid_witnesses": invalid, "scores": scores}
    return block, record


def append_record(record: dict) -> str:
    ROUNDS.mkdir(exist_ok=True)
    prev = (ROUNDS / "HEAD").read_text().strip() if (ROUNDS / "HEAD").exists() else "0" * 64
    record = {**record, "prev": prev}
    body = json.dumps(record, sort_keys=True, default=str)
    digest = hashlib.sha256(body.encode()).hexdigest()
    (ROUNDS / f"{record['task_id']}.json").write_text(body)
    (ROUNDS / "HEAD").write_text(digest)
    return digest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wallet", required=True)
    ap.add_argument("--hotkey", required=True)
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--rounds", type=int, default=0, help="0 = run forever")
    ap.add_argument("--interval", type=int, default=300, help="seconds between rounds")
    ap.add_argument("--timeout", type=int, default=300, help="translator commit timeout (s)")
    ap.add_argument("--break-budget", type=float, default=15, help="breaker seconds per target")
    ap.add_argument("--no-weights", action="store_true")
    a = ap.parse_args()
    log = lambda m: print(time.strftime("%H:%M:%S"), m, flush=True)  # noqa: E731

    sub, w = chain.connect(a.network), chain.wallet(a.wallet, a.hotkey)
    state = json.loads(STATE.read_text()) if STATE.exists() else {"ema": {}, "last_weights_block": 0}
    done = 0
    while True:
        block, record = run_round(sub, w, a.netuid, a.timeout, a.break_budget, log)
        digest = append_record(record)
        for u, s in record["scores"].items():
            state["ema"][str(u)] = (1 - EMA) * state["ema"].get(str(u), 0.0) + EMA * s
        log(f"  scores {record['scores']} -> ema {state['ema']} (record {digest[:12]})")
        if not a.no_weights and block - state["last_weights_block"] >= WEIGHTS_EVERY_BLOCKS:
            try:
                chain.set_weights(sub, w, a.netuid, {int(u): v for u, v in state["ema"].items()})
                state["last_weights_block"] = block
                log("  weights set on chain (commit-reveal)")
            except Exception as e:
                log(f"  set_weights: {e}")
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(state))
        done += 1
        if a.rounds and done >= a.rounds:
            return
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
