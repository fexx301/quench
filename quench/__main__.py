"""quench CLI.

  python -m quench check yours.c yours.rs [--function NAME] [--examples FILE]
      Does your Rust do what your C does? Hidden tests, an attack, and a proof as far as one is found in half a minute.
      No wallet, no key and no network.

  python -m quench extract FILE.c FUNCTION [--example TEXT [TEXT ...]] [-o job/]
      Turns one function of a C project into a job: one C file that compiles alone, and example inputs.

  python -m quench translate file.c [-o out.rs] [--examples FILE] [--break-seconds 30]
      C file must define: int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
      Translates to safe Rust (LLM + compile/symbolic/fuzz repair), then attacks the result with the
      breaker's symbolic + coverage/dictionary fuzzer for --break-seconds and reports what survived.

  python -m quench prove file.c file.rs [--fn NAME] [--bytes N] [--examples FILE] [-o out.qp]
      Proves that the Rust does what the C does on every input of up to N bytes, or prints an input where it
      does not. Without --bytes it goes as far as it gets in --seconds.

  python -m quench check-proof file.c file.rs out.qp
      Compiles both sides here and replays the proof. No search and no trust in whoever made it.

  python -m quench verify [rounds/] [--rejudge 3]
      Walks the validator's hash-chained round log from HEAD, re-judges the latest rounds from
      scratch (hidden tests, recorded kills, and audit kills), checks seed commitments, and reads
      the latest EVM anchors back from the chain. Exits 1 on any mismatch.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zlib
from pathlib import Path

from . import build, extract, fuzz, harvest, job, judge, prove, round as rnd, translate
from .tasks import make_task


def cmd_translate(a) -> int:
    c_src = Path(a.file).read_text()
    from .c_adapter import adapt
    try:
        c_src = adapt(c_src, a.fn)
        c_wasm = build.compile_c(c_src)
        examples = job.load_examples(a.examples.read_text()) if a.examples else []
    except (ValueError, OSError, build.CompileError, RuntimeError) as exc:
        print(f"C input: {exc}", file=sys.stderr)
        return 2
    if a.candidate:
        rust = a.candidate.read_text()
    else:
        rust = translate.translate(c_src, log=lambda m: print(f"  translate: {m}", file=sys.stderr), examples=examples)
    if rust is None:
        print("no translation compiled")
        return 1
    v, wasm = judge.admit_translation(rust)
    print(f"gate: {v.code}", file=sys.stderr)
    if wasm is None:
        return 1
    import os
    probes = examples or [(bytes(range(n)), 64) for n in range(0, 33, 4)]
    hit = next(((d, cap) for d, cap in probes
                if judge.check_witness(c_wasm, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT), None)
    hit = hit or (
        harvest.find(c_wasm, wasm, rust, examples or [(b"", 64), (b"\x00" * 16, 256)], budget_s=min(5.0, a.break_seconds / 2))
        or fuzz.find_divergence(c_wasm, wasm, budget_s=a.break_seconds, seed=7, corpus=examples,
                                tokens=fuzz.constants(wasm, rust), threads=min(4, os.cpu_count() or 4))
    )
    if a.output:
        Path(a.output).write_text(rust)
    else:
        print(rust)
    if hit:
        data, cap = hit
        print(f"BROKEN: input {data.hex()} (cap {cap}): {judge.check_witness(c_wasm, wasm, data, cap).detail}", file=sys.stderr)
        return 1
    print(f"survived {a.break_seconds:g} s of symbolic + differential fuzzing (a local check; the subnet's break window is the real one)",
          file=sys.stderr)
    try:
        best, hit = prove.climb(c_wasm, wasm, rnd.RUNGS, examples=examples, seconds=a.break_seconds)
    except FileNotFoundError as e:
        print(f"no proof attempted: {e}", file=sys.stderr)
        return 0
    if hit:
        print(f"BROKEN: input {hit[0].hex()} (cap {hit[1]})", file=sys.stderr)
        return 1
    print(f"proven to match the C on every input of up to {best['bytes']} bytes" if best else "no length could be proven in that time", file=sys.stderr)
    return 0


def _pair(a) -> tuple[bytes, bytes]:
    """Both sides compiled here. The C may be the target ABI or any function c_adapter can wrap."""
    from .c_adapter import adapt
    v, wasm = judge.admit_translation(a.rust.read_text())
    if wasm is None:
        raise ValueError(f"the Rust was refused: {v.code}")
    return build.compile_c(adapt(a.c.read_text(), a.fn)), wasm


def cmd_prove(a) -> int:
    try:
        examples = job.load_examples(a.examples.read_text()) if a.examples else []
        c_wasm, rust_wasm = _pair(a)
        best, hit = prove.climb(c_wasm, rust_wasm, (a.bytes,) if a.bytes else rnd.RUNGS, examples=examples, seconds=a.seconds)
    except (ValueError, OSError, build.CompileError) as e:
        print(f"cannot prove: {e}", file=sys.stderr)
        return 2
    if best:
        print(f"proven: the Rust matches the C on every input of up to {best['bytes']} bytes, at every output capacity"
              f" ({best['lemmas']:,} steps, {len(best['proof']):,} bytes)")
        if a.output:
            a.output.write_bytes(best["proof"])
    if hit:
        v = judge.check_witness(c_wasm, rust_wasm, *hit)
        print(f"BROKEN: input {hit[0].hex() or '(empty)'} cap {hit[1]}: {v.detail}")
        return 1
    if not best:
        why = prove.search(c_wasm, rust_wasm, a.bytes or 1, seconds=5, examples=examples).get("why", "too hard for the time given")
        print("nothing proven: " + ("the prover does not support floating point" if why.endswith(("type 0x7c", "type 0x7d")) else why))
    return 0 if best else 1


def cmd_check_proof(a) -> int:
    try:
        raw = a.proof.read_bytes()
        raw = zlib.decompress(raw) if a.proof.suffix == ".z" else raw
        rows = prove.check_all(*_pair(a), raw)
    except (ValueError, OSError, zlib.error, build.CompileError) as e:
        print(f"REFUSED: {e}")
        return 1
    for r in rows:
        what = (f"every input of up to {r['bytes']} bytes, at every output capacity" if "bytes" in r else
                f"every input that equals {r['around'][:48]}{'…' if len(r['around']) > 48 else ''} outside bytes {r['from']} to {r['to'] - 1}")
        print(f"valid: the Rust matches the C on {what} ({r['lemmas']:,} steps checked in {r['ms']} ms)")
    return 0 if rows else 1


def cmd_check(a) -> int:
    """Your Rust against your C, here and now: no wallet, no key, no network. The paid service runs the same check and signs it."""
    from . import service
    from .c_adapter import adapt
    try:
        c, examples = a.c.read_text(), job.load_examples(a.examples.read_text()) if a.examples else []
        try:
            adapt(c, a.function)
        except ValueError:  # takes structs, text or pointers
            print(f"{a.function} needs a harness first:  python -m quench extract {a.c} {a.function} -o job\n"
                  "Then write the Rust for job/job.c, and:  python -m quench check job/job.c yours.rs --examples job/examples.txt")
            return 2
        report = service.check(c, a.rust.read_text(), a.function, [[d.hex(), cap] for d, cap in examples])
    except (service.Unusable, ValueError, OSError) as e:
        print(f"cannot check this: {e}")
        return 2
    narrow = "  computed as on a 32-bit machine, where long and size_t have 32 bits. For a 64-bit one, start with quench extract --bits 64"
    if "witness" in report:
        w = report["witness"]
        print(f"BROKEN: they differ on input {w['hex'] or '(empty)'} with output capacity {w['cap']}: {w['why']}" + (f"\n{narrow}" if extract.narrow(c) else ""))
        return 1
    print(f"held: {report['summary']}\n  {report['tests']} hidden tests, an attack and a proof search in {report['seconds']:g} s")
    if extract.narrow(c):
        print(narrow)
    return 0


def cmd_check_report(a) -> int:
    """A report that somebody bought (quench/service.py): who signed it, what it is about, and whether its evidence holds here."""
    from . import service
    report = json.loads(a.report.read_text())
    report = report.get("body", report)  # as `btcli service call --json` prints it
    ok = []

    def say(good, what):
        ok.append(bool(good))
        print(f"  {'ok  ' if good else 'FAIL'} {what}")
    say(service.signed_by(report), f"signed by {report.get('service')}")
    c, rust = a.c.read_text(), a.rust.read_text()
    say([hashlib.sha256(x.encode()).hexdigest() for x in (c, rust)] == [report.get("c_sha256"), report.get("rust_sha256")], "it is about these two files")
    a.fn = report.get("function", "target")
    try:
        c_wasm, rust_wasm = _pair(a)
        if report.get("verdict") == "broken":
            w = report["witness"]
            say(judge.check_witness(c_wasm, rust_wasm, bytes.fromhex(w["hex"]), w["cap"]).code == judge.SEMANTIC_DIVERGENCE_CAUGHT, "its input breaks the Rust here too")
        elif report.get("proof"):
            [row] = prove.check_all(c_wasm, rust_wasm, prove.unpack(report["proof"]))
            say(row["bytes"] == report["proven_bytes"], f"its proof holds here, for every input of up to {row['bytes']} bytes")
        else:
            print("       it claims no proof: no difference was found in the time")
    except (KeyError, TypeError, ValueError, OSError, build.CompileError) as e:
        say(False, f"its evidence: {e}")
    return 0 if all(ok) else 1


def _kill_cap(rec: dict, target: str, entry) -> int:
    """Extract `cap` for a kill entry (supports both 3-element `[breaker, hex, cap]` and legacy 2-element `[breaker, hex]`)."""
    if len(entry) >= 3:
        return int(entry[2])
    buid, hx = entry[0], entry[1]
    for w in rec.get("witnesses") or []:
        if len(w) >= 4 and w[0] == buid and w[1] == target and w[2] == hx:
            return int(w[3])
    return 4096


def cmd_replay(a) -> int:
    from . import replay
    try:
        lines = replay.run(a.block)
    except (OSError, RuntimeError, ValueError, TypeError, LookupError, build.CompileError) as e:
        print(f"replay failed: {e}", file=sys.stderr)
        return 1
    for line in lines:
        print(f"  ok   {line}")
    print("round replay passed")
    return 0


def cmd_verify(a) -> int:
    d = Path(a.rounds)
    head = (d / "HEAD").read_text().strip()
    by_digest = {}
    for f in d.glob("*.json"):
        if f.name in ("state.json", "anchors.json"):
            continue
        body = f.read_bytes()
        by_digest[hashlib.sha256(body).hexdigest()] = (f.name, json.loads(body))
    chain, cur = [], head
    linked = set()
    while cur != "0" * 64:
        if cur not in by_digest:
            print(f"FAIL: no record hashes to {cur[:16]}… (edited or missing; reached after {len(chain)} records)")
            return 1
        linked.add(cur)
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
        for digest, tx in list(anchors.items())[-a.anchors:]:
            got = anchor.anchored_digest(tx, expected_from=a.validator_address)
            ok = digest in linked and bool(got) and got == digest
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
    # Accepted proofs: files are kept for a while, their hashes for good
    checked = proof_bad = gone = 0
    for name, rec in chain:
        for tid, p in (rec.get("proofs") or {}).items():
            file, src = d / "proofs" / f"{p['sha256']}.qp.z", by_task.get(tid.rsplit(":", 1)[0])
            if not file.exists() or not src:
                gone += 1
                continue
            try:
                raw = zlib.decompress(file.read_bytes())
                task = make_task(src["family"], int(src["seed"]), staged=src.get("staged", False))
                got = prove.check_source(task.c_src, src["translations"][tid.rsplit(":", 1)[1]]["rust"], raw)
                ok = hashlib.sha256(raw).hexdigest() == p["sha256"] and got["bytes"] == p["bytes"]
            except (ValueError, KeyError, zlib.error):
                ok = False
            checked += 1
            proof_bad += not ok
            if not ok:
                print(f"  {name}: the proof about {tid} does not hold MISMATCH")
    bad += proof_bad
    print(f"  proofs: {checked} checked, {checked - proof_bad} hold, {gone} no longer stored")
    # Re-judge the latest N rounds: hidden tests + recorded breaker kills (including canary)
    kills_replayed = kills_bad = 0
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
        for target, entry in (rec.get("kills") or {}).items():
            if target == rnd.CANARY_ID:
                src_rec, rust = rec, rec.get("canary")
            elif ":" in target:
                tid, uid_s = target.rsplit(":", 1)
                src_rec = by_task.get(tid)
                rust = src_rec and src_rec.get("translations", {}).get(uid_s, {}).get("rust")
            else:
                src_rec, rust = None, None
            if not (src_rec and rust):
                continue
            ktask = make_task(src_rec["family"], int(src_rec["seed"]), staged=src_rec.get("staged", False))
            _, wasm = judge.admit_translation(rust)
            cap = _kill_cap(rec, target, entry)
            ok = wasm is not None and judge.check_witness(
                build.compile_c(ktask.c_src), wasm, bytes.fromhex(entry[1]), cap
            ).code == judge.SEMANTIC_DIVERGENCE_CAUGHT
            kills_replayed += 1
            kills_bad += not ok
            if not ok:
                print(f"  {name}: kill {target} does not reproduce MISMATCH")
    bad += kills_bad
    if a.rejudge:
        print(f"  breaker kills (latest {a.rejudge} rounds): {kills_replayed} replayed, {kills_replayed - kills_bad} reproduce")
    return 1 if bad else 0


def cmd_certify(a) -> int:
    from . import cert
    c = cert.build(Path(a.rounds), a.target, netuid=a.netuid)
    Path(a.output).write_text(json.dumps(c, indent=1))
    print(f"certificate for {a.target}: {len(c['records'])} records, anchor {c['anchor']['tx'] if c['anchor'] else 'none yet'} -> {a.output}")
    return 0


def cmd_check_cert(a) -> int:
    from . import anchor, cert
    c = json.loads(Path(a.cert).read_text())
    if c.get("kind") in ("v5-dns","v51-dns"):
        from . import v5_cert
        results = v5_cert.check(c, a.anchor)
    elif c.get("kind") == "v4-job":
        from . import v4_replay
        results = v4_replay.check(c, a.anchor)
    elif c.get("kind") == "v4":
        from . import v4_cert
        results = v4_cert.check(c, a.anchor)
    elif c.get("kind") == "job":  # a customer job record: --anchor reads the escrow contract instead
        results = job.check(c, job.escrow_call if a.anchor else None)
    else:
        read_a = (lambda tx: anchor.anchored_digest(tx, expected_from=a.validator_address)) if a.anchor else None
        results = cert.check(c, read_a)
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
    t.add_argument("--fn", default="target", help="C function to expose through the byte-buffer ABI")
    t.add_argument("--examples", type=Path, help="lines of HEX CAP that show what inputs look like")
    t.add_argument("--candidate", type=Path, help="verify supplied Rust offline without contacting a model")
    t.add_argument("-o", "--output")
    t.add_argument("--break-seconds", type=float, default=30)
    x = sp.add_parser("extract", help="turn one function of a C project into a job")
    x.add_argument("file", type=Path)
    x.add_argument("function")
    x.add_argument("--project", type=Path, help="where its other files are (default: the enclosing Git checkout, or the folder of the file)")
    x.add_argument("-I", dest="include", type=Path, action="append", default=[], help="an extra folder for headers")
    x.add_argument("--example", action="append", nargs="+", default=[], metavar="TEXT", help="one text for each input buffer, in order, up to 128 bytes each; repeat for more examples")
    x.add_argument("--bits", type=int, choices=(32, 64), default=32, help="the machine that the C is for: how wide long, size_t and pointers are (default 32, as in small devices)")
    x.add_argument("-o", "--output", type=Path, default=Path("job"), help="folder for job.c and examples.txt")
    pr = sp.add_parser("prove", help="prove a translation for every input up to a length, or break it")
    ck = sp.add_parser("check-proof", help="replay a proof against freshly compiled sources")
    for x in (pr, ck):
        x.add_argument("c", type=Path)
        x.add_argument("rust", type=Path)
        x.add_argument("--fn", default="target", help="C function to expose through the byte-buffer ABI")
    pr.add_argument("--bytes", type=int, help="exactly this length (default: as far as it gets)")
    pr.add_argument("--seconds", type=float, default=60)
    pr.add_argument("--examples", type=Path, help="lines of HEX CAP; they only speed up the search")
    pr.add_argument("-o", "--output", type=Path)
    ck.add_argument("proof", type=Path)
    cc = sp.add_parser("check", help="test, attack and prove your Rust against your C, with no wallet, key or network")
    cc.add_argument("c", type=Path)
    cc.add_argument("rust", type=Path)
    cc.add_argument("--function", "--fn", default="target", help="the C function to compare")
    cc.add_argument("--examples", type=Path, help="lines of HEX CAP that show what inputs look like")
    rp = sp.add_parser("check-report", help="check a report that was bought from the paid service")
    rp.add_argument("report", type=Path)
    rp.add_argument("c", type=Path)
    rp.add_argument("rust", type=Path)
    plan = sp.add_parser("v4-plan", help="plan a v4 job without a wallet or transactions")
    plan.add_argument("c", type=Path)
    plan.add_argument("examples", type=Path)
    plan.add_argument("--roster", type=Path, required=True, help="public participant JSON")
    plan.add_argument("--max-gas", type=int, required=True, help="gas units per transaction")
    plan.add_argument("--max-gas-price-wei", type=int, required=True)
    plan.add_argument("--ttl", type=int, default=60)
    plan.add_argument("--window", type=int, default=60)
    plan.add_argument("--audit", type=int, default=20)
    plan.add_argument("--online", action="store_true", help="read testnet roles, balances and gas price")
    review = sp.add_parser("v4-review", help="verify one v4 proposal on testnet without signing")
    review.add_argument("proposal", type=Path)
    review.add_argument("c", type=Path)
    review.add_argument("examples", type=Path)
    review.add_argument("--roster", type=Path, required=True)
    review.add_argument("--job", type=int, required=True)
    review.add_argument("--voter-uid", type=int, required=True)
    review.add_argument("--caller-uid", type=int, required=True, help="validator who sent the signed miner requests")
    review.add_argument("--ttl", type=int, required=True, help="approved bonding period in blocks")
    review.add_argument("--window", type=int, default=60)
    review.add_argument("--audit", type=int, default=20)
    review.add_argument("--control", type=Path, help="locally approved coverage control")
    review.add_argument("--block", type=int, help="historical review height (defaults to current testnet state)")
    w = sp.add_parser("escrow-watch", help="monitor v4/v3 testnet or validate a legacy mailbox")
    w.add_argument("--version", choices=("3","4","all"), default="all")
    w.add_argument("--once", action="store_true")
    w.add_argument("--job", type=int)
    w.add_argument("--material", type=Path, help="operator-approved job.c and examples.txt directory")
    w.add_argument("--mailbox", type=Path, help="directory of public work requests and vote receipts")
    w.add_argument("--breaker", help="operator-approved testnet breaker payee for direct kills")
    w.add_argument("--sign", choices=("validator", "validator_b"), help="opt in to testnet voting with one isolated role")
    r = sp.add_parser("replay", help="download and rejudge a public round against its testnet anchor")
    r.add_argument("--block", type=int, help="round start block (default: latest anchored round)")
    v = sp.add_parser("verify")
    v.add_argument("rounds", nargs="?", default=str(Path(__file__).resolve().parent.parent / "rounds"))
    v.add_argument("--rejudge", type=int, default=3)
    v.add_argument("--anchors", type=int, default=3, help="check the latest N EVM anchors (0 = skip)")
    v.add_argument("--validator-address", default=None, help="require anchor txs to come from this EVM address")
    c = sp.add_parser("certify", help="bundle a paid translation's records into a certificate")
    c.add_argument("target", help="task_id:uid, e.g. 8621827:1")
    c.add_argument("rounds", nargs="?", default=str(Path(__file__).resolve().parent.parent / "rounds"))
    c.add_argument("--netuid", type=int, default=692)
    c.add_argument("-o", "--output", default="cert.json")
    k = sp.add_parser("check-cert", help="re-check a certificate (offline unless --anchor)")
    k.add_argument("cert")
    k.add_argument("--anchor", action="store_true", help="read the anchor transaction from the chain")
    k.add_argument("--validator-address", default=None, help="require anchor tx to come from this EVM address")
    a = ap.parse_args()
    if a.cmd == "v4-review":
        from . import v4_votes
        try:
            print(json.dumps(v4_votes.review_file(a), indent=2))
        except (KeyError, TypeError, ValueError, IndexError, RuntimeError, OSError, build.CompileError) as exc:
            ap.error(f"v4 review refused: {exc}")
        return
    if a.cmd == "v4-plan":
        from . import v4_jobs
        try:
            sys.exit(v4_jobs.cli(a))
        except (ValueError, KeyError, OSError, TypeError, RuntimeError, build.CompileError) as exc:
            ap.error(str(exc))
    if a.cmd == "escrow-watch":
        from . import observer
        try:
            sys.exit(observer.main(a))
        except (ValueError, KeyError, OSError, TypeError):
            ap.error("check the mailbox, operator material, testnet RPC and isolated role configuration")
    sys.exit({"replay": cmd_replay, "translate": cmd_translate, "verify": cmd_verify, "certify": cmd_certify, "check-cert": cmd_check_cert, "prove": cmd_prove,
              "check-proof": cmd_check_proof, "check": cmd_check, "check-report": cmd_check_report, "extract": extract.cli}[a.cmd](a))


if __name__ == "__main__":
    main()
