"""Quench validator: runs rounds, scores translators and breakers, sets weights on chain.

  python neurons/validator.py --wallet quench --hotkey default [--rounds 1] [--no-weights]

Every round is written to rounds/<block>.json with the previous round's hash (an audit chain).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quench import anchor, chain, protocol, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, make_task, pick_task, seed_commit  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ROUNDS = ROOT / "rounds"
STATE = ROOT / "rounds" / "state.json"
ANCHORS = ROOT / "rounds" / "anchors.json"
SECRET = ROOT / "rounds" / "seed_secret"  # next round's secret: never published until that round's record
EMA = 0.3
WEIGHTS_EVERY_BLOCKS = 101   # subnet weights_rate_limit is 100


def code_version() -> str | None:
    """The commit this validator runs, recorded so a later re-judge can tell if the family code moved."""
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10)
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True, timeout=10)
        return out.stdout.strip() + ("+dirty" if dirty.stdout.strip() else "") if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


CODE = code_version()


def url(n):
    # miners on this same host publish its LAN address; reach them over loopback (host firewalls drop the LAN path)
    ip = "127.0.0.1" if n["ip"] == chain.lan_ip() else n["ip"]
    return f"http://{ip}:{n['port']}"


def save_secret(secret: str):
    SECRET.parent.mkdir(exist_ok=True)
    fd = os.open(SECRET, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secret)


def run_round(sub, w, netuid, timeout_s, break_budget_s, log, pending: list[dict], secret: str, next_secret: str,
              break_round_s: float = 240):
    nodes = chain.neurons(sub, netuid)
    translators = [n for n in nodes if n["role"] == chain.ROLE_TRANSLATOR and n["ip"]]
    breakers = [n for n in nodes if n["role"] == chain.ROLE_BREAKER and n["ip"]]
    block, bh = chain.block_hash(sub)
    task, task_id = pick_task(secret, bh), str(block)
    log(f"round {task_id}: task {task.family} seed {task.seed}; {len(translators)} translators, {len(breakers)} breakers")
    req = {"task_id": task_id, "c_src": task.c_src}  # translators get the C only: family and seed would allow lookup
    kp = w.hotkey

    def ask(n, path, payload, t):
        try:
            return n, protocol.call(url(n), path, payload, kp, n["hotkey"], timeout=t)
        except Exception as e:  # unreachable or misbehaving miner scores zero this round
            log(f"  uid {n['uid']} {path}: {type(e).__name__} {e}")
            return n, None

    with ThreadPoolExecutor(max(16, len(translators))) as pool:
        commits = {n["uid"]: (n, r["commit"]) for n, r in pool.map(lambda n: ask(n, "/commit", req, timeout_s), translators)
                   if r and r.get("commit")}
        reveals = list(pool.map(lambda nc: ask(nc[0], "/reveal", {"task_id": task_id}, 30), commits.values()))
    subs = {}
    for n, r in reveals:
        rust = r and r.get("rust")
        if rust and protocol.commitment(rust, n["hotkey"], task_id) == commits[n["uid"]][1]:
            subs[n["uid"]] = rust
        else:
            log(f"  uid {n['uid']}: {rnd.judge.REVEAL_MISMATCH} (reveal missing or does not match commit)")

    # hidden tests seeded by a block that did not exist when translators committed
    salt_block, salt = chain.block_hash(sub)
    results = rnd.evaluate_translations(task, subs, hidden_salt=salt)
    for u, t in results.items():
        log(f"  translator uid {u}: {t.verdict}{' (survived hidden tests)' if t.survived_hidden else ''}")

    # survivors join the break window; every pending target (this round's and older) goes to breakers
    for u, t in results.items():
        if t.survived_hidden:
            pending.append({"id": f"{task_id}:{u}", "uid": u, "age": 0, "task_id": task_id,
                            "family": task.family, "seed": task.seed, "staged": True, "rust": subs[u]})
    by_task: dict[str, list[dict]] = {}
    for p in pending:
        by_task.setdefault(p["task_id"], []).append(p)
    tasks = {tid: make_task(ps[0]["family"], ps[0]["seed"], staged=ps[0].get("staged", False))  # pre-stage targets stay bare
             for tid, ps in by_task.items()}
    tasks[task_id] = task
    sources = {p["id"]: p["rust"] for p in pending}
    canary_src, canary_wasm = rnd.canary(task, salt, base_src=next((subs[u] for u, r in results.items() if r.survived_hidden), None))
    sources[rnd.CANARY_ID] = canary_src
    public, back = rnd.blind(sources, salt)
    owner = {p["id"]: p["task_id"] for p in pending} | {rnd.CANARY_ID: task_id}
    # a round's break phase is capped: per-target time shrinks as the pool grows, and past the cap targets are sharded
    per_target = max(1.0, min(break_budget_s, break_round_s / max(1, len(public))))
    slices = rnd.assign_targets(list(public), back, [n["uid"] for n in breakers], salt, per_target, break_round_s)

    def breq(uid):
        jobs = [{"task_id": tid, "c_src": tk.c_src, "family": tk.family, "seed": tk.seed,
                 "targets": {pid: src for pid, src in public.items() if owner[back[pid]] == tid and pid in slices[uid]}}
                for tid, tk in tasks.items()]
        return {"jobs": [j for j in jobs if j["targets"]], "budget_s": per_target}
    witnesses, answered = [], []
    with ThreadPoolExecutor(max(16, len(breakers))) as pool:
        for n, r in pool.map(lambda n: ask(n, "/break", breq(n["uid"]), per_target * len(slices[n["uid"]]) + 60), breakers):
            if isinstance(r, dict):
                answered.append(n["uid"])
            for wt in (r or {}).get("witnesses", [])[:64]:
                target = back.get(str(wt.get("target")), "unknown")
                witnesses.append((n["uid"], target, wt.get("hex"), int(wt.get("cap", 0))))  # no "hex": WITNESS_NOT_REVEALED
    # same-round ties: every breaker answered the same request at once, so order by a salt-derived lottery, not by uid
    witnesses.sort(key=lambda w: hashlib.sha256(f"{salt}|{w[0]}".encode()).digest())
    kills, invalid = {}, {}
    for tid, tk in tasks.items():
        wasm = {pid: rnd.judge.admit_translation(src)[1] for pid, src in sources.items() if owner[pid] == tid}
        k, inv = rnd.judge_witnesses(tk, wasm, [w for w in witnesses if owner.get(w[1]) == tid])
        kills |= k
        for b, c in inv.items():
            invalid[b] = invalid.get(b, 0) + c
    for target, (b, hx) in kills.items():
        log(f"  breaker uid {b} broke {target} with {hx}")
    live = rnd.CANARY_ID in kills  # the canary was found, so breakers were really working this round
    if not live:
        log("  canary not found: this round doesn't count toward any break window")
    audited = rnd.audit(rnd.due(pending, kills, live), tasks, salt)  # due survivors, checked by this validator before they pay
    for target, (hx, _) in audited.items():
        log(f"  audit broke {target} with {hx}: it pays nobody")
    scores, pending[:], matured = rnd.settle(pending, kills, [n["uid"] for n in breakers], live=live, audited=set(audited))
    for m in matured:
        log(f"  {m['id']} survived the {rnd.BREAK_WINDOW}-round window: pays uid {m['uid']}")
    record = {"task_id": task_id, "block_hash": bh, "family": task.family, "seed": task.seed, "params": task.params, "staged": True,
              "seed_secret": secret, "next_seed_commit": seed_commit(next_secret),
              "c_sha256": hashlib.sha256(task.c_src.encode()).hexdigest(), "code": CODE,
              "breakers_answered": answered, "window_counted": live, "families": sorted(FAMILIES),
              "hidden_salt_block": salt_block, "hidden_salt": salt,
              "translations": {u: {"verdict": t.verdict, "survived_hidden": t.survived_hidden, "rust": subs.get(u),
                                   "detail": t.detail} for u, t in results.items()},
              "canary": canary_src, "witnesses": witnesses, "kills": kills, "audit_kills": audited, "invalid_witnesses": invalid,
              "matured": [m["id"] for m in matured], "pending": [p["id"] for p in pending], "scores": scores}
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
    global ROUNDS, STATE, ANCHORS, SECRET
    ap = argparse.ArgumentParser()
    ap.add_argument("--wallet", required=True)
    ap.add_argument("--hotkey", required=True)
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--rounds", type=int, default=0, help="0 = run forever")
    ap.add_argument("--interval", type=int, default=300, help="seconds between rounds")
    ap.add_argument("--timeout", type=int, default=300, help="translator commit timeout (s)")
    ap.add_argument("--break-budget", type=float, default=15, help="most breaker seconds per target")
    ap.add_argument("--break-round", type=float, default=240, help="breaker seconds per round, split across targets")
    ap.add_argument("--no-weights", action="store_true")
    ap.add_argument("--no-anchor", action="store_true", help="don't anchor record digests on the EVM")
    ap.add_argument("--log-dir", default=str(ROUNDS), help="round log, state and seed secret (one per validator)")
    a = ap.parse_args()
    log = lambda m: print(time.strftime("%H:%M:%S"), m, flush=True)  # noqa: E731
    ROUNDS = Path(a.log_dir)
    STATE, ANCHORS, SECRET = ROUNDS / "state.json", ROUNDS / "anchors.json", ROUNDS / "seed_secret"

    sub, w = chain.connect(a.network), chain.wallet(a.wallet, a.hotkey)
    state = json.loads(STATE.read_text()) if STATE.exists() else {"ema": {}, "last_weights_block": 0}
    done = 0
    while True:
        state.setdefault("pending", [])
        # a missing secret file means no commitment was published for this round: verify reports a restart
        secret = SECRET.read_text().strip() if SECRET.exists() else secrets.token_hex(32)
        next_secret = secrets.token_hex(32)
        pending = [dict(p) for p in state["pending"]]  # a failed round must leave the pending pool as it was
        try:
            block, record = run_round(sub, w, a.netuid, a.timeout, a.break_budget, log, pending, secret, next_secret, a.break_round)
        except Exception as e:  # network blip: skip the round; the secret was never revealed, so it is reused
            log(f"round failed: {type(e).__name__} {e}; retrying in 60 s")
            time.sleep(60)
            try:
                sub = chain.connect(a.network)
            except Exception as e2:
                log(f"  reconnect failed: {type(e2).__name__} {e2}")
            continue
        state["pending"] = pending
        save_secret(next_secret)  # before the record: a crash in between must never reuse a revealed secret
        digest = append_record(record)
        if not a.no_anchor:
            try:
                tx = anchor.anchor(digest)
                anchors = json.loads(ANCHORS.read_text()) if ANCHORS.exists() else {}
                ANCHORS.write_text(json.dumps(anchors | {digest: tx}, indent=1))
                log(f"  record anchored on EVM: {anchor.EXPLORER}{tx}")
            except Exception as e:  # anchoring is evidence, not consensus: a failed anchor never blocks the round
                log(f"  anchor failed: {e}")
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
