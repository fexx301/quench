"""Judge one translator on the 48 unseen functions, by the rules fixed in docs/unseen-v1/README.md.

  python scripts/unseen_eval.py rules     the locked rule-based translator, free and offline
  python scripts/unseen_eval.py haiku     the live miners' model and settings. PAID, needs QUENCH_LLM_KEY, stops at CAP_USD
"""
from concurrent.futures import ProcessPoolExecutor
import collections
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import types
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, fuzz, job, judge, round as rnd, rules, sandbox, spend, translate  # noqa: E402
from scripts import unseen  # noqa: E402

FUZZ_SECONDS = 10
CAP_USD = "0.20"  # for the whole run, repairs and failures included
PAID = ROOT / ".cache/unseen-haiku"  # replies and ledger, so a rerun never pays twice


def grade(c, examples, rust, salt):
    """The verdict on one translation. Cases whose C answer depends on outside memory never count."""
    verdict, wasm = judge.admit_translation(rust)
    if wasm is None:
        return dict(outcome="rejected", detail=f"{verdict.code} {judge.public_detail(verdict.detail, 300)}")
    c_wasm = build.compile_c(c)
    ref, junk, new = (sandbox.Runner(w) for w in (c_wasm, build.compile_c(unseen.twin(c)), wasm))

    def valid(data, cap):
        a = ref.run(data, cap)
        return not a.trapped and a.observable() == junk.run(data, cap).observable()
    row = dict(outcome="solved", discarded=0, fuel_c=0, fuel_rust=0)
    for data, cap in job.hidden_tests(c, examples, salt):
        if not valid(data, cap):
            row["discarded"] += 1
            continue
        a, b = ref.run(data, cap), new.run(data, cap)
        row["fuel_c"] += a.fuel
        row["fuel_rust"] += b.fuel
        if a.observable() != b.observable():
            return {**row, "outcome": "hidden test", "witness": [data.hex(), cap]}
    hit = rnd.audit([{"id": "x", "task_id": "t", "rust": rust}], {"t": types.SimpleNamespace(c_src=c)}, salt, corpus=examples).get("x")
    if hit:
        if valid(bytes.fromhex(hit[0]), hit[1]):
            return {**row, "outcome": "audit", "witness": list(hit)}
        row["discarded"] += 1
    if not fuzz.native_fuzzer_bin():
        raise RuntimeError("build engine/ first")
    seed, end = int(hashlib.sha256(f"{salt}|fuzz".encode()).hexdigest()[:8], 16), time.monotonic() + FUZZ_SECONDS
    while (left := end - time.monotonic()) > 0.5:
        found = fuzz.find_divergence(c_wasm, wasm, budget_s=left, seed=seed, corpus=examples, tokens=fuzz.constants(wasm, rust))
        if found is None:
            break
        if valid(*found):
            return {**row, "outcome": "fuzzing", "witness": [found[0].hex(), found[1]]}
        row["discarded"] += 1
        seed += 1
    return row


def by_rules(c):
    try:
        return rules.translate(c), None
    except (rules.Unsupported, build.CompileError, RecursionError) as e:
        return None, f"{type(e).__name__} {str(e)[:200]}"


def by_haiku(c):
    """What a live miner does: up to four attempts, repaired from compiler errors and its own fuzzing."""
    translate.REC = PAID / hashlib.sha256(c.encode()).hexdigest()
    log, why = [], None
    for wait in (5, 20, None):  # a refused or dropped request may be retried twice, inside the same cap
        try:
            return translate.translate(c, log=log.append), "; ".join(x[:120] for x in log) or None
        except spend.BudgetExceeded:
            return None, "spending cap reached"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            why = f"provider {type(e).__name__} {getattr(e, 'code', '')}"
        except (RuntimeError, KeyError, ValueError) as e:
            why = f"{type(e).__name__} {str(e)[:120]}"
        if wait:
            time.sleep(wait)
    return None, why


def paid_setup():
    if not os.environ.get("QUENCH_LLM_KEY", "").startswith("sk-or-"):
        raise SystemExit("set QUENCH_LLM_KEY to an OpenRouter key")
    PAID.mkdir(parents=True, exist_ok=True)
    os.environ.pop("OPENAI_API_KEY", None)
    os.environ.pop("QUENCH_LLM_REPLAY", None)
    os.environ.update(QUENCH_LLM_BASE="https://openrouter.ai/api/v1", QUENCH_LLM_MODEL="anthropic/claude-haiku-5.5",
                      QUENCH_LLM_DIRECT="1", QUENCH_LLM_MAX_TOKENS="8192", QUENCH_LLM_LEDGER=str(PAID / "spend.sqlite"),
                      QUENCH_LLM_DAILY_USD=CAP_USD, QUENCH_LLM_TOTAL_USD=CAP_USD)


def run(item):
    chosen, source, seed, arm = item
    row = {k: chosen[k] for k in ("repo", "function", "third", "c_sha256")}
    started = time.monotonic()
    rust, why = (by_haiku if arm == "haiku" else by_rules)(source["c"])
    row["translate_seconds"] = round(time.monotonic() - started, 2)
    if arm == "haiku":
        usage = [json.loads(p.read_text())["usage"] for p in translate.REC.glob("*.json")]
        row.update(replies=len(usage), reply_usd=round(sum(u.get("cost", 0) for u in usage), 6), log=why, rust=rust)
    if rust is None:
        return {**row, "outcome": "declined", "detail": why}
    examples = [(bytes.fromhex(h), cap) for h, cap in source["examples"]]
    return {**row, "rust_sha256": hashlib.sha256(rust.encode()).hexdigest(), "lines": len(rust.splitlines()),
            **grade(source["c"], examples, rust, f"{seed}|{chosen['function']}")}


def main():
    if sys.argv[1:] not in (["rules"], ["haiku"]):
        raise SystemExit(__doc__)
    arm = sys.argv[1]
    if arm == "haiku":
        paid_setup()
    lock = json.loads((unseen.OUT / "lock.json").read_text())["sha256"]
    for name, digest in lock.items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            raise SystemExit(f"{name} is not the locked version")
    chosen = json.loads((unseen.OUT / "selection.json").read_text())
    pool = {r["c_sha256"]: r for r in map(json.loads, (unseen.OUT / "pool.jsonl").read_text().splitlines())}
    with ProcessPoolExecutor(8) as ex:
        rows = list(ex.map(run, [(f, pool[f["c_sha256"]], chosen["seed"], arm) for f in chosen["functions"]]))
    (unseen.OUT / f"results-{arm}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    solved = [r for r in rows if r["outcome"] == "solved"]
    print(f"solved {len(solved)} of {len(rows)}", dict(collections.Counter(r["outcome"] for r in rows)))
    for third in ("small", "medium", "large"):
        print(third, sum(r["third"] == third for r in solved), "of", sum(r["third"] == third for r in rows))
    if arm == "haiku":
        with sqlite3.connect(PAID / "spend.sqlite") as db:
            calls, billed, held = db.execute("SELECT COUNT(*), SUM(actual), SUM(CASE WHEN actual IS NULL THEN reserved END) FROM attempts").fetchone()
        print(f"requests {calls}, billed ${(billed or 0) / 1e6:.4f}, unresolved reservations ${(held or 0) / 1e6:.4f}")
    if solved:
        print("fuel relative to C", round(sum(r["fuel_rust"] for r in solved) / sum(r["fuel_c"] for r in solved), 2))
    for r in rows:
        if r["outcome"] != "solved":
            print(r["repo"], r["function"], r["outcome"], r.get("detail", ""), str(r.get("witness", ""))[:100])


if __name__ == "__main__":
    main()
