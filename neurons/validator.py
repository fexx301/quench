"""Quench validator: runs rounds, scores translators and breakers, sets weights on chain.

  python neurons/validator.py --wallet quench --hotkey default [--rounds 1] [--no-weights]

Every round is written to rounds/<block>.json with the previous round's hash (an audit chain).
Hardened against malformed miner payloads, same-block salt leakage, zombie EMA weights, UID
recycling, and non-atomic state writes; supports optional live `--escrow` polling.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quench import anchor, build, chain, protocol, prove, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task, pick_task, seed_commit  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ROUNDS = ROOT / "rounds"
STATE = ROOT / "rounds" / "state.json"
ANCHORS = ROOT / "rounds" / "anchors.json"
SECRET = ROOT / "rounds" / "seed_secret"  # next round's secret: never published until that round's record
KEEP_PROOFS = 200            # newest proof files kept for anyone to check. Records keep every hash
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


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def url(n):
    # miners on this same host publish its LAN address; reach them over loopback (host firewalls drop the LAN path)
    ip = "127.0.0.1" if n["ip"] == chain.lan_ip() else n["ip"]
    return f"http://{ip}:{n['port']}"


def save_secret(secret: str):
    SECRET.parent.mkdir(parents=True, exist_ok=True)
    tmp = SECRET.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secret)
    os.replace(tmp, SECRET)


def parse_witnesses(uid: int, resp, back: dict[str, str]) -> list[tuple[int, str, str | None, int]]:
    """Safely extract and bound witnesses from an untrusted breaker response (never raises)."""
    if not isinstance(resp, dict):
        return []
    raw = resp.get("witnesses")
    if not isinstance(raw, list):
        return []
    out = []
    for wt in raw[:64]:
        if not isinstance(wt, dict):
            out.append((uid, "unknown", None, 0))
            continue
        target = back.get(str(wt.get("target")), "unknown")
        hx = wt.get("hex") if isinstance(wt.get("hex"), str) else None
        try:
            cap = int(wt.get("cap", 0))
        except (ValueError, TypeError):
            cap = -1  # flagged as invalid in judge_witnesses without crashing validator
        out.append((uid, target, hx, cap))
    return out


def parse_claims(uid: int, resp, back: dict[str, str]) -> list[tuple[int, str, int, str]]:
    """Proof claims from an untrusted breaker response, as (uid, target id, bytes, sha256). Never raises."""
    raw = resp.get("proofs") if isinstance(resp, dict) else None
    out = []
    for c in (raw if isinstance(raw, list) else [])[:64]:
        if (isinstance(c, dict) and str(c.get("target")) in back and type(c.get("bytes")) is int and 0 < c["bytes"] <= rnd.RUNGS[-1]
                and isinstance(c.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", c["sha256"])):
            out.append((uid, back[str(c["target"])], c["bytes"], c["sha256"]))
    return out


def save_proof(digest: str, proof: bytes, folder: Path) -> None:
    """Publish an accepted proof, and drop the oldest once there are many."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{digest}.qp.z").write_bytes(zlib.compress(proof, 9))
    for old in sorted(folder.glob("*.qp.z"), key=lambda f: f.stat().st_mtime)[:-KEEP_PROOFS]:
        old.unlink(missing_ok=True)


def update_ema(state: dict, scores: dict[int, float], nodes: list[dict]) -> None:
    """Update EMA weights across ALL tracked UIDs so offline miners decay to 0 and recycled UIDs
    never inherit a previous occupant's weight."""
    ema: dict[str, float] = state.setdefault("ema", {})
    prev_hk: dict[str, str] = state.setdefault("hotkeys", {})
    live_hk = {str(n["uid"]): n["hotkey"] for n in nodes}
    # Reset EMA whenever a UID changed hotkey (deregistered / recycled)
    for uid_s, hk in live_hk.items():
        if uid_s in prev_hk and prev_hk[uid_s] != hk:
            ema[uid_s] = 0.0
    state["hotkeys"] = live_hk
    all_uids = set(ema.keys()) | {str(u) for u in scores}
    for uid_s in all_uids:
        s = float(scores.get(int(uid_s), 0.0))
        val = (1 - EMA) * ema.get(uid_s, 0.0) + EMA * s
        if uid_s not in live_hk and val < 1e-6:
            ema.pop(uid_s, None)
        else:
            ema[uid_s] = val


def run_round(sub, w, netuid, timeout_s, break_budget_s, log, pending: list[dict], secret: str, next_secret: str,
              break_round_s: float = 240, doubted: list[str] | None = None, proved: list[str] | None = None):
    """`doubted` are hotkeys whose latest proof claim was false. Their next one is judged after everybody else's. `proved` are those with a
    proof that held. Everybody else shares half of the time for checking until they have had a turn."""
    doubted, proved = [] if doubted is None else doubted, [] if proved is None else proved
    nodes = chain.neurons(sub, netuid)
    # Pending scores belong to the submitting hotkey, even across UID churn.
    current = {n["uid"]: n["hotkey"] for n in nodes}
    pending[:] = [p for p in pending if p.get("hotkey") == current.get(p["uid"]) and p["uid"] in current]
    for p in pending:  # entries from before prices were fixed on entry
        p.setdefault("part", 1 / sum(q["task_id"] == p["task_id"] for q in pending))
    locked = {p["uid"] for p in pending}
    translators = [n for n in nodes if n["role"] == chain.ROLE_TRANSLATOR and n["ip"]]
    breakers = [n for n in nodes if n["role"] == chain.ROLE_BREAKER and n["ip"] and n["uid"] not in locked]
    block, bh = chain.block_hash(sub)
    task, task_id = pick_task(secret, bh), str(block)
    log(f"round {task_id}: task {task.family} seed {task.seed}; {len(translators)} translators, {len(breakers)} breakers")
    req = {"task_id": task_id, "c_src": task.c_src}  # translators get the C only: family and seed would allow lookup
    kp = w.hotkey

    def ask(n, path, payload, t):
        try:
            r = protocol.call(url(n), path, payload, kp, n["hotkey"], timeout=t)
            return n, r if isinstance(r, dict) else None
        except Exception as e:  # unreachable or misbehaving miner scores zero this round
            log(f"  uid {n['uid']} {path}: {type(e).__name__} {e}")
            return n, None

    with ThreadPoolExecutor(max(16, len(translators))) as pool:
        commits = {}
        for n, r in pool.map(lambda n: ask(n, "/commit", req, timeout_s), translators):
            if isinstance(r, dict) and isinstance(r.get("commit"), str) and r["commit"]:
                commits[n["uid"]] = (n, r["commit"])
        commit_done_block = max(block, sub.block)
        reveals = list(pool.map(lambda nc: ask(nc[0], "/reveal", {"task_id": task_id}, 30), commits.values()))
    subs = {}
    for n, r in reveals:
        rust = r.get("rust") if isinstance(r, dict) else None
        if isinstance(rust, str) and rust and protocol.commitment(rust, n["hotkey"], task_id) == commits[n["uid"]][1]:
            subs[n["uid"]] = rust
        else:
            log(f"  uid {n['uid']}: {rnd.judge.REVEAL_MISMATCH} (reveal missing or does not match commit)")

    # Guarantee hidden tests are seeded by a block strictly AFTER commits closed
    salt_block, salt = chain.wait_next_block(sub, commit_done_block)
    results = rnd.evaluate_translations(task, subs, hidden_salt=salt)
    for u, t in results.items():
        log(f"  translator uid {u}: {t.verdict}{' (survived hidden tests)' if t.survived_hidden else ''}")

    owners = rnd.representatives({u: t.wasm_sha256 for u, t in results.items() if t.survived_hidden}, salt)
    # survivors join the break window; every pending target (this round's and older) goes to breakers
    fresh = [u for u in results if owners.get(u) == u]
    part = rnd.parts({u: (subs[u], results[u].wasm) for u in fresh}, (task.c_src, build.compile_c(task.c_src)),
                     hidden_inputs(task, rnd.HIDDEN_TESTS, salt=salt))
    # The canary is one of them with a small change. Shown together, one line's difference would give it away, so its
    # original waits a round, unless it is the only one: then a breaker can tell which new target is the canary anyway.
    twin = min(fresh, key=lambda u: hashlib.sha256(f"{salt}|twin|{u}".encode()).digest(), default=None)
    held = f"{task_id}:{twin}" if len(fresh) > 1 else None
    for u in fresh:
        pending.append({"hotkey": current[u], "id": f"{task_id}:{u}", "uid": u, "age": -1 if u == twin and held else 0,
                        "task_id": task_id, "family": task.family, "seed": task.seed, "staged": True, "rust": subs[u],
                        "wasm_sha256": results[u].wasm_sha256, "mean_fuel": results[u].mean_fuel,
                        "quality": results[u].quality["quality"], "part": part[u], "proven": 0})
    by_task: dict[str, list[dict]] = {}
    for p in pending:
        by_task.setdefault(p["task_id"], []).append(p)
    tasks = {tid: make_task(ps[0]["family"], ps[0]["seed"], staged=ps[0].get("staged", False))  # pre-stage targets stay bare
             for tid, ps in by_task.items()}
    tasks[task_id] = task
    sources = {p["id"]: p["rust"] for p in pending if p["id"] != held}
    proven = {p["id"]: p.get("proven", 0) for p in pending}
    canary_src, canary_wasm = rnd.canary(task, salt, base_src=subs.get(twin))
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
        for j in jobs:  # how far each is proven already, so nobody repeats what no longer pays
            j["proven"] = {pid: proven.get(back[pid], 0) for pid in j["targets"]}
        return {"jobs": [j for j in jobs if j["targets"]], "budget_s": per_target}
    witnesses, claims, answered = [], [], []
    with ThreadPoolExecutor(max(16, len(breakers))) as pool:
        for n, r in pool.map(lambda n: ask(n, "/break", breq(n["uid"]), per_target * len(slices[n["uid"]]) + 60), breakers):
            if isinstance(r, dict):
                answered.append(n["uid"])
                mine = {pid: back[pid] for pid in slices[n["uid"]]}
                witnesses.extend(parse_witnesses(n["uid"], r, mine))
                claims.extend(parse_claims(n["uid"], r, mine))
    # Same-round ties: smallest minimized witness wins first; exact byte-length ties break by salt lottery
    witnesses.sort(key=lambda w: (len(w[2]) if isinstance(w[2], str) else 10**9,
                                  hashlib.sha256(f"{salt}|{w[0]}".encode()).digest()))
    kills, invalid = {}, {}
    for tid, tk in tasks.items():
        tid_wits = [w for w in witnesses if owner.get(w[1]) == tid]
        if not tid_wits:
            continue  # skip compiling tasks that received zero witnesses this round
        wasm = {pid: rnd.judge.admit_translation(src)[1] for pid, src in sources.items() if owner[pid] == tid}
        k, inv = rnd.judge_witnesses(tk, wasm, tid_wits)
        kills |= k
        for b, c in inv.items():
            invalid[b] = invalid.get(b, 0) + c
    # Count witnesses targeting unknown/unowned ids as invalid too
    for b, tgt, _, _ in witnesses:
        if tgt not in owner:
            invalid[b] = invalid.get(b, 0) + 1
    for target, (b, hx) in kills.items():
        log(f"  breaker uid {b} broke {target} with {hx}")
        if target in proven and len(hx) // 2 <= proven[target]:  # impossible unless the prover is wrong: stop trusting it
            log(f"  ALARM: {target} was proven for every input of up to {proven[target]} bytes, yet this one breaks it")
    # proofs: only for real translations, from their second round on. A breaker cannot tell that its proof about the canary was ignored
    ready = rnd.provable(pending)
    open_claims = [c for c in claims if c[1] in ready]
    named = {c[1] for c in open_claims}
    at = {n["uid"]: n for n in breakers}
    proofs, bad_proofs = rnd.judge_proofs(
        {t: build.compile_c(tasks[owner[t]].c_src) for t in named},
        {t: rnd.judge.admit_translation(sources[t])[1] for t in named}, proven, open_claims,
        lambda uid, digest: prove.unpack(protocol.call(url(at[uid]), "/proof", {"sha256": digest}, kp, at[uid]["hotkey"], timeout=30,
                                                       max_body=2 * prove.MAX_PROOF_BYTES)["proof"]), salt,
        last={u for u, n in at.items() if n["hotkey"] in doubted}, known={u for u, n in at.items() if n["hotkey"] in proved})
    trusted = {at[p["uid"]]["hotkey"] for p in proofs.values()}
    doubted[:] = [hk for hk in dict.fromkeys(doubted + [at[b]["hotkey"] for b in bad_proofs]) if hk not in trusted][-256:]
    proved[:] = [*(hk for hk in proved if hk not in trusted), *sorted(trusted)][-256:]
    for b, c in bad_proofs.items():
        log(f"  breaker uid {b}: a proof it claimed does not hold")
        invalid[b] = invalid.get(b, 0) + c
    for target, p in proofs.items():
        log(f"  breaker uid {p['uid']} proved {target} for every input of up to {p['bytes']} bytes (was {proven[target]})")
        save_proof(p["sha256"], p.pop("proof"), ROUNDS / "proofs")
    live = rnd.CANARY_ID in kills  # the canary was found, so breakers were really working this round
    if not live:
        log("  canary not found: this round doesn't count toward any break window")
    audited = rnd.audit(rnd.due(pending, kills, live), tasks, salt)  # due survivors, checked by this validator before they pay
    for target, (hx, _) in audited.items():
        log(f"  audit broke {target} with {hx}: it pays nobody")
    scores, pending[:], matured = rnd.settle(pending, kills, [n["uid"] for n in breakers], live=live,
                                             audited=set(audited), invalid=invalid, proofs=proofs)
    owner_uid = next((n["uid"] for n in nodes if n.get("owner")), 0)  # weight on the subnet owner's hotkey is burned
    scores = rnd.burn(scores, owner_uid)
    log(f"  {scores[owner_uid]:.0%} of this round was not earned and is burned (uid {owner_uid})")
    for m in matured:
        log(f"  {m['id']} survived the {rnd.BREAK_WINDOW}-round window: pays uid {m['uid']}")
    record = {"task_id": task_id, "block_hash": bh, "family": task.family, "seed": task.seed, "params": task.params, "staged": True,
              "seed_secret": secret, "next_seed_commit": seed_commit(next_secret),
              "c_sha256": hashlib.sha256(task.c_src.encode()).hexdigest(), "code": CODE,
              "breakers_answered": answered, "window_counted": live, "families": sorted(FAMILIES),
              "hidden_salt_block": salt_block, "hidden_salt": salt,
              "representatives": owners, "parts": part, "translations": {u: {"verdict": t.verdict, "survived_hidden": t.survived_hidden, "rust": subs.get(u),
                                   "detail": t.detail, "mean_fuel": t.mean_fuel, "wasm_bytes": t.wasm_bytes, **t.quality}
                               for u, t in results.items()},
              "canary": canary_src, "witnesses": witnesses, "kills": kills, "audit_kills": audited, "invalid_witnesses": invalid,
              "held_back": held, "proofs": proofs, "burned": scores[owner_uid], "scoring": rnd.SCORING,
              "matured": [m["id"] for m in matured], "pending": [p["id"] for p in pending], "scores": scores}
    return block, record, nodes


def append_record(record: dict) -> str:
    ROUNDS.mkdir(exist_ok=True)
    prev = (ROUNDS / "HEAD").read_text().strip() if (ROUNDS / "HEAD").exists() else "0" * 64
    record = {**record, "prev": prev}
    body = json.dumps(record, sort_keys=True, default=str)
    digest = hashlib.sha256(body.encode()).hexdigest()
    _atomic_write(ROUNDS / f"{record['task_id']}.json", body)
    _atomic_write(ROUNDS / "HEAD", digest)
    return digest


def until_slot(period: float, offset: float, now: float) -> float:
    """Seconds to the next round start at offset + k * period. A fixed sleep after rounds of varying length lets
    two validators drift into each other's break phase; fixed slots keep them `offset` apart for good."""
    return (offset - now) % period


def main():
    global ROUNDS, STATE, ANCHORS, SECRET
    ap = argparse.ArgumentParser()
    ap.add_argument("--wallet", required=True)
    ap.add_argument("--hotkey", required=True)
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--rounds", type=int, default=0, help="0 = run forever")
    ap.add_argument("--interval", type=int, default=300, help="seconds between rounds (when --slot-period is 0)")
    ap.add_argument("--slot-period", type=int, default=0, help="start rounds on a fixed clock: every N seconds (0 = off)")
    ap.add_argument("--slot-offset", type=int, default=0, help="seconds after each period boundary this validator starts")
    ap.add_argument("--timeout", type=int, default=300, help="translator commit timeout (s)")
    ap.add_argument("--break-budget", type=float, default=15, help="most breaker seconds per target")
    ap.add_argument("--break-round", type=float, default=240, help="breaker seconds per round, split across targets")
    ap.add_argument("--escrow", default=None, help="optional QuenchEscrow contract address to poll each round")
    ap.add_argument("--no-weights", action="store_true")
    ap.add_argument("--no-anchor", action="store_true", help="don't anchor record digests on the EVM")
    ap.add_argument("--anchor-every", type=int, default=1,
                    help="anchor every Nth round (records are hash-chained, so one anchor covers all earlier ones)")
    ap.add_argument("--log-dir", default=str(ROUNDS), help="round log, state and seed secret (one per validator)")
    a = ap.parse_args()
    log = lambda m: print(time.strftime("%H:%M:%S"), m, flush=True)  # noqa: E731
    ROUNDS = Path(a.log_dir)
    STATE, ANCHORS, SECRET = ROUNDS / "state.json", ROUNDS / "anchors.json", ROUNDS / "seed_secret"

    prove.binary()  # fail now, not in the middle of a round, if the prover was never built
    sub, w = chain.connect(a.network), chain.wallet(a.wallet, a.hotkey)
    state = json.loads(STATE.read_text()) if STATE.exists() else {"ema": {}, "last_weights_block": 0}
    done = 0
    if a.slot_period:  # a restart waits for its slot, so two validators restarted together still alternate
        wait = until_slot(a.slot_period, a.slot_offset, time.time())
        log(f"first round in {wait:.0f} s (slot every {a.slot_period} s at offset {a.slot_offset} s)")
        time.sleep(wait)
    while True:
        state.setdefault("pending", [])
        # a missing secret file means no commitment was published for this round: verify reports a restart
        secret = SECRET.read_text().strip() if SECRET.exists() else secrets.token_hex(32)
        next_secret = secrets.token_hex(32)
        pending = [dict(p) for p in state["pending"]]  # a failed round must leave the pending pool as it was
        for entry in pending:
            entry.setdefault("hotkey", state.get("hotkeys", {}).get(str(entry["uid"])))
        try:
            block, record, nodes = run_round(sub, w, a.netuid, a.timeout, a.break_budget, log, pending,
                                             secret, next_secret, a.break_round, state.setdefault("doubted", []), state.setdefault("proved", []))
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
        if not a.no_anchor and done % a.anchor_every == 0:  # the first round after a start always anchors
            try:
                tx = anchor.anchor(digest)
                anchors = json.loads(ANCHORS.read_text()) if ANCHORS.exists() else {}
                _atomic_write(ANCHORS, json.dumps(anchors | {digest: tx}, indent=1))
                log(f"  record anchored on EVM: {anchor.EXPLORER}{tx}")
            except Exception as e:  # anchoring is evidence, not consensus: a failed anchor never blocks the round
                log(f"  anchor failed: {e}")
        update_ema(state, record["scores"], nodes)
        log(f"  scores {record['scores']} -> ema {state['ema']} (record {digest[:12]})")
        if a.escrow:
            try:
                from quench import escrow_poller
                summary = escrow_poller.poll_escrow(a.escrow)
                log(f"  escrow {a.escrow[:10]}…: {summary['job_count']} jobs, {summary['open_jobs']} open")
            except Exception as e:
                log(f"  escrow poll failed: {e}")
        if not a.no_weights and block - state["last_weights_block"] >= WEIGHTS_EVERY_BLOCKS:
            try:
                chain.set_weights(sub, w, a.netuid, {int(u): v for u, v in state["ema"].items()})
                state["last_weights_block"] = block
                log("  weights set on chain (commit-reveal)")
            except Exception as e:
                log(f"  set_weights: {e}")
        _atomic_write(STATE, json.dumps(state))
        done += 1
        if a.rounds and done >= a.rounds:
            return
        time.sleep(until_slot(a.slot_period, a.slot_offset, time.time()) if a.slot_period else a.interval)


if __name__ == "__main__":
    main()
