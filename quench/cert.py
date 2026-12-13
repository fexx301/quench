"""Translation certificates: a self-contained bundle proving that one translation passed the hidden
tests, sat in the break window without being broken, passed the pre-payout audit, and was paid,
using only the validator's own hash-chained round records and the on-chain anchor that commits them.

  python -m quench certify 8621827:1 -o cert.json      # build from the round log
  python -m quench check-cert cert.json [--anchor]     # anyone re-checks it, offline by default
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import judge, round as rnd
from .tasks import FAMILIES_V1, make_task, pick_task, seed_commit

VERSION = 1


def _chain(rounds: Path) -> list[tuple[str, dict]]:
    """Every record from the first to HEAD, oldest first, as (raw body, parsed)."""
    by_digest = {}
    for f in rounds.glob("*.json"):
        if f.stem.isdigit():
            body = f.read_text()
            by_digest[hashlib.sha256(body.encode()).hexdigest()] = body
    out, cur = [], (rounds / "HEAD").read_text().strip()
    while cur != "0" * 64:
        body = by_digest[cur]
        rec = json.loads(body)
        out.append((body, rec))
        cur = rec["prev"]
    return out[::-1]


def build(rounds: Path, target: str, netuid: int = 692) -> dict:
    task_id, uid = target.split(":", 1)
    chain = _chain(rounds)
    anchors = json.loads((rounds / "anchors.json").read_text()) if (rounds / "anchors.json").exists() else {}
    start = next(i for i, (_, r) in enumerate(chain) if r["task_id"] == task_id)
    paid = next((i for i in range(start, len(chain)) if target in chain[i][1].get("matured", [])), None)
    if paid is None:
        raise ValueError(f"{target} has not been paid yet (still in its window, broken, or unknown)")
    digests = [hashlib.sha256(b.encode()).hexdigest() for b, _ in chain]
    end = next((i for i in range(paid, len(chain)) if digests[i] in anchors), None)
    acc = chain[start][1]
    task = make_task(acc["family"], int(acc["seed"]), staged=bool(acc.get("staged")))
    bundle = chain[start:(end if end is not None else paid) + 1]
    return {"quench_certificate": VERSION, "target": target, "netuid": netuid,
            "family": acc["family"], "seed": str(acc["seed"]), "staged": bool(acc.get("staged")),
            "c_src": task.c_src, "rust": acc["translations"][uid]["rust"],
            "records": [b for b, _ in bundle],
            "anchor": {"digest": digests[end], "tx": anchors[digests[end]]} if end is not None else None}


def check(cert: dict, read_anchor=None, run_audit: bool = True) -> list[tuple[str, bool, str]]:
    """[(check, ok, detail)]. `read_anchor(tx) -> digest` checks the anchor on chain; None skips it."""
    out = []
    add = lambda name, ok, detail="": out.append((name, bool(ok), detail))  # noqa: E731
    target, recs = cert["target"], [json.loads(b) for b in cert["records"]]
    task_id, uid = target.split(":", 1)
    digests = [hashlib.sha256(b.encode()).hexdigest() for b in cert["records"]]
    add("records link into one chain", all(recs[i]["prev"] == digests[i - 1] for i in range(1, len(recs))),
        f"{len(recs)} records, {recs[0]['task_id']} to {recs[-1]['task_id']}")
    acc = recs[0]
    t = acc.get("translations", {}).get(uid) or {}
    add("first record accepted this exact Rust", acc["task_id"] == task_id and t.get("rust") == cert["rust"]
        and t.get("survived_hidden"), f"uid {uid}, round {acc['task_id']}")
    task = make_task(cert["family"], int(cert["seed"]), staged=cert["staged"])
    add("C follows from the public family code", task.c_src == cert["c_src"] and (acc["family"], str(acc["seed"])) == (cert["family"], cert["seed"])
        and ("c_sha256" not in acc or acc["c_sha256"] == hashlib.sha256(task.c_src.encode()).hexdigest()),
        f"{cert['family']}, {len(task.c_src.splitlines())} lines" + (f", code {acc['code'][:12]}" if acc.get("code") else ""))
    if "seed_secret" in acc:
        p = pick_task(acc["seed_secret"], acc["block_hash"], acc.get("families", FAMILIES_V1))
        add("task follows from the validator's revealed secret", (p.family, str(p.seed)) == (cert["family"], cert["seed"]))
    elif cert.get("staged") and "next_seed_commit" in acc:
        add("task follows from the validator's revealed secret", False, "missing seed_secret on a seed-committed record")
    else:
        add("task follows from the validator's revealed secret", True, "record predates seed secrets: not applicable")
    v = rnd.evaluate_translations(task, {int(uid): cert["rust"]}, hidden_salt=acc["hidden_salt"])[int(uid)]
    add("re-run: safe-Rust gate and 120 hidden tests", v.verdict == judge.ACCEPTED and v.survived_hidden,
        f"hidden tests seeded by block {acc.get('hidden_salt_block')}")
    paid = next((i for i, r in enumerate(recs) if target in r.get("matured", [])), None)
    if run_audit and paid is not None:
        paid_rec = recs[paid]
        audit_hits = rnd.audit([{"id": target, "task_id": task_id, "rust": cert["rust"]}],
                               {task_id: task}, paid_rec.get("hidden_salt", acc["hidden_salt"]))
        add("re-run: pre-payout audit finds nothing", not audit_hits,
            f"audit broke with {audit_hits[target][0][:16]}…" if audit_hits else "symbolic + seeded fuzz clear")
    window = recs[:paid] if paid is not None else recs
    add("open to breakers every round until paid", paid is not None and all(target in r.get("pending", []) for r in window))
    add("never broken", all(target not in r.get("kills", {}) and target not in (r.get("audit_kills") or {}) for r in recs))
    add("paid out", paid is not None, f"round {recs[paid]['task_id']}" if paid is not None else "")
    after = recs[1:(paid or len(recs)) + 1]
    live = sum(1 for r in after if r.get("window_counted", rnd.CANARY_ID in r.get("kills", {})))
    att = sum(1 for r in after if r.get("breakers_answered") or r.get("witnesses"))
    old = sum(1 for r in after if "window_counted" not in r)
    add("break window", True, f"{len(after)} rounds after acceptance: breakers answered in {att}, found the canary in {live}"
        + (f" ({old} rounds ran before only canary-found rounds counted)" if old and live < len(after) else ""))
    for i in range(1, len(recs)):  # each revealed secret matches the commitment in the record before it
        if "seed_secret" in recs[i] and "next_seed_commit" in recs[i - 1]:
            if recs[i - 1]["next_seed_commit"] != seed_commit(recs[i]["seed_secret"]):
                add("seed commitments", False, f"round {recs[i]['task_id']}")
                break
    else:
        add("seed commitments", True)
    a = cert.get("anchor")
    if not a:
        add("anchored on chain", False, "unanchored: no anchor commits these records yet")
    elif a["digest"] != digests[-1]:
        add("anchored on chain", False, "anchor digest is not the last record's")
    elif read_anchor is None:
        add("anchored on chain", True, f"tx {a['tx']} (not read from the chain; pass --anchor)")
    else:
        got = read_anchor(a["tx"])
        add("anchored on chain", bool(got) and got == a["digest"],
            f"tx {a['tx']} carries {got[:16]}…" if got else f"tx {a['tx']} invalid or reverted")
    return out
