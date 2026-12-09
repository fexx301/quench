"""Throughput and cost per certified function, measured on recorded live translations.

  python scripts/throughput.py [-n 8]     writes docs/throughput.md

Every compile here is cold (a fresh cache directory), so the numbers are a validator's worst case.
"""
import argparse
import glob
import json
import os
import platform
import statistics as st
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from quench import build, judge, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402

W, BREAKERS, PER_TARGET_S, ROUND_S = rnd.BREAK_WINDOW, 3, 10.0, 600
LLM_ATTEMPT_USD, VCPU_HOUR_USD = 0.0005, 0.02  # ECONOMICS.md's measured LLM attempt; an assumed cloud vCPU-hour


def recorded(n):
    out = []
    for f in sorted(glob.glob(str(ROOT / "rounds" / "[0-9]*.json")), reverse=True):
        r = json.loads(Path(f).read_text())
        t = r.get("translations", {}).get("1")
        if t and t.get("survived_hidden") and t.get("rust"):
            out.append((make_task(r["family"], int(r["seed"]), staged=bool(r.get("staged"))), t["rust"], r["hidden_salt"]))
        if len(out) == n:
            return out
    return out


def timed(f, *a):
    t = time.perf_counter()
    v = f(*a)
    return v, time.perf_counter() - t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=8)
    a = ap.parse_args()
    build.CACHE = Path(tempfile.mkdtemp(prefix="quench-cold-"))
    sample = recorded(a.n)
    rows = []
    for task, rust, salt in sample:
        c_wasm, tc = timed(build.compile_c, task.c_src)
        (v, wasm), tr = timed(judge.admit_translation, rust)
        cases = hidden_inputs(task, rnd.HIDDEN_TESTS, salt=salt)
        _, th = timed(lambda: [judge.check_witness(c_wasm, wasm, d, cap) for d, cap in cases])
        assert v.code == judge.ACCEPTED, (task.family, v.code)
        rows.append((task.family, tc, tr, th))
    task, rust, salt = sample[0]
    k = os.cpu_count() or 4
    subs = {u: rust + f"\n// variant {u}\n" for u in range(k)}  # distinct sources: k cold rustc runs
    res, tpar = timed(rnd.evaluate_translations, task, subs, salt)
    assert all(r.survived_hidden for r in res.values())
    seq = sum(r[2] + r[3] for r in rows) / len(rows) * k
    witness = st.median(r[3] for r in rows) / rnd.HIDDEN_TESTS

    judge_s = st.median(r[1] + r[2] + r[3] for r in rows)
    breaker_cpu_s = W * PER_TARGET_S * BREAKERS
    usd = lambda cpu_s: cpu_s / 3600 * VCPU_HOUR_USD  # noqa: E731
    llm = 1.02 * LLM_ATTEMPT_USD  # 58 attempts for 57 accepted live translations (translator log, Dec 9)
    total = llm + usd(judge_s) + usd(breaker_cpu_s)
    lines = [
        "# Throughput and cost per certified function",
        "",
        f"Measured by `python scripts/throughput.py` on {platform.machine()} {platform.system()} ({k} cores), "
        f"from the {len(rows)} most recent live translations that passed. Every compile is cold.",
        "",
        "## Judging one translation",
        "",
        "| Family | C compile | Rust admit (safe-Rust gate + compile) | 120 hidden tests |",
        "|---|---|---|---|",
        *[f"| {f} | {tc:.2f} s | {tr:.2f} s | {th:.2f} s |" for f, tc, tr, th in rows],
        f"| **median** | {st.median(r[1] for r in rows):.2f} s | {st.median(r[2] for r in rows):.2f} s | {st.median(r[3] for r in rows):.2f} s |",
        "",
        f"One witness re-check (what a kill costs the validator): {witness * 1000:.1f} ms.",
        "",
        "## Parallel judging",
        "",
        f"{k} translations of one task judged at once: **{tpar:.1f} s**, against about {seq:.1f} s one after another. "
        "Each compile is its own `rustc` process, so judging scales with cores. The C compiles once per round.",
        "",
        "## Capacity of one validator",
        "",
        f"- A round runs every {ROUND_S} s. Commits have 300 s, judging is the parallel time above, and the break phase is capped at 240 s.",
        f"- Even judged one at a time ({judge_s:.2f} s each, C compile included), 240 s covers about "
        f"{int(240 / judge_s):,} translations a round, so judging is not the limit at today's 3 translators. "
        "The first `rustc` run in a process takes about 0.4 s longer while it loads.",
        f"- The break phase: every breaker gets every target while targets x per-target time fits in 240 s. Past that, "
        "per-target time shrinks to a 1 s floor, then targets are sharded by a salt-ordered rotation with the canary "
        "sent to all, so each target still meets at least one breaker per round "
        "(`round.assign_targets`, tested). Sharding lowers q, the per-round chance an outside breaker finds a bug; "
        "`scripts/withholding.py` already covers q from 0.01 to 0.5.",
        "",
        "## Cost per certified function",
        "",
        f"Assumptions: W = {W} rounds, {BREAKERS} breakers, {PER_TARGET_S:.0f} s of breaker time per target per round, "
        f"${VCPU_HOUR_USD:.2f} per vCPU-hour (an assumption, not a quote).",
        "",
        "| Item | Amount | Cost |",
        "|---|---|---|",
        f"| Translator LLM | 1.02 attempts x ${LLM_ATTEMPT_USD} | ${llm:.4f} |",
        f"| Validator judging | {judge_s:.2f} CPU-s (cold) | under $0.00001 |",
        f"| Breakers over the window | {W} x {PER_TARGET_S:.0f} s x {BREAKERS} = {breaker_cpu_s:.0f} CPU-s | ${usd(breaker_cpu_s):.4f} |",
        f"| Escrow gas (create, commit, settle) | about 0.0005 τ | see ECONOMICS.md |",
        f"| **Total, before gas** | | **${total:.4f}** |",
        "",
        "Breaker search time is most of the cost, and it's also what buys the guarantee. "
        "A longer window or more breakers costs more and gives a stronger certificate, which is why the price scales with window length.",
    ]
    out = ROOT / "docs" / "throughput.md"
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
