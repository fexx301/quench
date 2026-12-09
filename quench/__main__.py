"""quench CLI.

  python -m quench translate file.c [-o out.rs] [--break-seconds 30]
      C file must define: int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
      Translates to safe Rust (LLM + compile/fuzz repair), then attacks the result with the breaker's
      dictionary fuzzer for --break-seconds and reports what survived.

  python -m quench verify [rounds/] [--rejudge 3]
      Walks the validator's hash-chained round log from HEAD, re-judges the latest rounds from
      scratch, and reads the latest EVM anchors back from the chain. Exits 1 if any byte was edited,
      a recomputed verdict differs, or an anchored digest is missing from the log.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import build, fuzz, judge, round as rnd, translate
from .tasks import make_task


def cmd_translate(a) -> int:
    c_src = Path(a.file).read_text()
    if "target(" not in c_src:
        print("the C file must define int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)")
        return 2
    c_wasm = build.compile_c(c_src)
    rust = translate.translate(c_src, log=lambda m: print(f"  translate: {m}", file=sys.stderr))
    if rust is None:
        print("no translation compiled")
        return 1
    v, wasm = judge.admit_translation(rust)
    print(f"gate: {v.code}", file=sys.stderr)
    hit = fuzz.find_divergence(c_wasm, wasm, budget_s=a.break_seconds, seed=7, tokens=fuzz.constants(wasm, rust))
    if a.output:
        Path(a.output).write_text(rust)
    else:
        print(rust)
    if hit:
        data, cap = hit
        print(f"BROKEN: input {data.hex()} (cap {cap}): {judge.check_witness(c_wasm, wasm, data, cap).detail}", file=sys.stderr)
        return 1
    print(f"survived {a.break_seconds:g} s of dictionary fuzzing (a local check; the subnet's break window is the real one)",
          file=sys.stderr)
    return 0


def cmd_verify(a) -> int:
    d = Path(a.rounds)
    head = (d / "HEAD").read_text().strip()
    by_digest = {}
    for f in d.glob("*.json"):
        if f.name == "state.json":
            continue
        body = f.read_bytes()
        by_digest[hashlib.sha256(body).hexdigest()] = (f.name, json.loads(body))
    chain, cur = [], head
    while cur != "0" * 64:
        if cur not in by_digest:
            print(f"FAIL: no record hashes to {cur[:16]}… (edited or missing; reached after {len(chain)} records)")
            return 1
        name, rec = by_digest[cur]
        chain.append((name, rec))
        cur = rec["prev"]
    print(f"chain ok: {len(chain)} records from HEAD {head[:16]}…")
    bad = 0
    # seeds: record n commits to the secret round n+1 reveals, and the task must follow from secret + block hash
    from .tasks import FAMILIES_V1, pick_task, seed_commit
    kept = restarts = legacy = 0
    for i, (name, rec) in enumerate(chain):
        if "seed_secret" not in rec:
            legacy += 1
            continue
        t = pick_task(rec["seed_secret"], rec["block_hash"], rec.get("families", FAMILIES_V1))
        if (t.family, t.seed) != (rec["family"], int(rec["seed"])):
            bad += 1
            print(f"  {name}: task does not follow from its revealed secret and block hash MISMATCH")
        older = chain[i + 1][1] if i + 1 < len(chain) else {}
        if "next_seed_commit" not in older:
            restarts += 1
        elif older["next_seed_commit"] == seed_commit(rec["seed_secret"]):
            kept += 1
        else:
            bad += 1
            print(f"  {name}: revealed secret does not match the commitment in the record before it MISMATCH")
    print(f"  seeds: {kept} commitments kept, {restarts} validator restarts (no prior commitment), {legacy} older records without seed secrets")
    anchors = json.loads((d / "anchors.json").read_text()) if (d / "anchors.json").exists() else {}
    if anchors and a.anchors:
        from . import anchor
        linked = {hashlib.sha256(json.dumps(r, sort_keys=True, default=str).encode()).hexdigest() for _, r in chain}
        for digest, tx in list(anchors.items())[-a.anchors:]:
            ok = digest in linked and anchor.anchored_digest(tx) == digest
            bad += not ok
            print(f"  anchor {digest[:16]}… tx {tx[:12]}…: {'on chain and in the log' if ok else 'MISMATCH'}")
    # pre-payout audit kills: each witness must break the recorded translation against its task's C
    by_task = {str(r["task_id"]): r for _, r in chain}
    audits = audit_bad = 0
    for name, rec in chain:
        for tid, (hx, cap) in (rec.get("audit_kills") or {}).items():
            src = by_task.get(tid.rsplit(":", 1)[0])
            rust = src and src["translations"].get(tid.rsplit(":", 1)[1], {}).get("rust")
            ok = False
            if rust:
                task = make_task(src["family"], int(src["seed"]), staged=src.get("staged", False))
                _, wasm = judge.admit_translation(rust)
                ok = wasm is not None and judge.check_witness(build.compile_c(task.c_src), wasm, bytes.fromhex(hx),
                                                              int(cap)).code == judge.SEMANTIC_DIVERGENCE_CAUGHT
            audits += 1
            audit_bad += not ok
            if not ok:
                print(f"  {name}: audit kill {tid} does not reproduce MISMATCH")
    bad += audit_bad
    print(f"  audit kills: {audits} replayed, {audits - audit_bad} reproduce")
    for name, rec in chain[:a.rejudge]:
        task = make_task(rec["family"], int(rec["seed"]), staged=rec.get("staged", False))
        subs = {int(u): t["rust"] for u, t in rec["translations"].items() if t.get("rust")}
        got = rnd.evaluate_translations(task, subs, hidden_salt=rec["hidden_salt"])
        for u, t in rec["translations"].items():
            if t.get("rust") is None:
                continue
            same = got[int(u)].verdict == t["verdict"] and got[int(u)].survived_hidden == t["survived_hidden"]
            bad += not same
            print(f"  {name} uid {u}: recorded {t['verdict']}, recomputed {got[int(u)].verdict} {'ok' if same else 'MISMATCH'}")
    return 1 if bad else 0


def cmd_certify(a) -> int:
    from . import cert
    c = cert.build(Path(a.rounds), a.target)
    Path(a.output).write_text(json.dumps(c, indent=1))
    print(f"certificate for {a.target}: {len(c['records'])} records, anchor {c['anchor']['tx'] if c['anchor'] else 'none yet'} -> {a.output}")
    return 0


def cmd_check_cert(a) -> int:
    from . import anchor, cert, job
    c = json.loads(Path(a.cert).read_text())
    if c.get("kind") == "job":  # a customer job record: --anchor reads the escrow contract instead
        results = job.check(c, job.escrow_call if a.anchor else None)
    else:
        results = cert.check(c, anchor.anchored_digest if a.anchor else None)
    for name, ok, detail in results:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}{f': {detail}' if detail else ''}")
    bad = sum(not ok for _, ok, _ in results)
    print("certificate holds" if not bad else f"{bad} check(s) failed")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(prog="quench")
    sp = ap.add_subparsers(dest="cmd", required=True)
    t = sp.add_parser("translate")
    t.add_argument("file")
    t.add_argument("-o", "--output")
    t.add_argument("--break-seconds", type=float, default=30)
    v = sp.add_parser("verify")
    v.add_argument("rounds", nargs="?", default=str(Path(__file__).resolve().parent.parent / "rounds"))
    v.add_argument("--rejudge", type=int, default=3)
    v.add_argument("--anchors", type=int, default=3, help="check the latest N EVM anchors (0 = skip)")
    c = sp.add_parser("certify", help="bundle a paid translation's records into a certificate")
    c.add_argument("target", help="task_id:uid, e.g. 8621827:1")
    c.add_argument("rounds", nargs="?", default=str(Path(__file__).resolve().parent.parent / "rounds"))
    c.add_argument("-o", "--output", default="cert.json")
    k = sp.add_parser("check-cert", help="re-check a certificate (offline unless --anchor)")
    k.add_argument("cert")
    k.add_argument("--anchor", action="store_true", help="read the anchor transaction from the chain")
    a = ap.parse_args()
    sys.exit({"translate": cmd_translate, "verify": cmd_verify, "certify": cmd_certify, "check-cert": cmd_check_cert}[a.cmd](a))


if __name__ == "__main__":
    main()
