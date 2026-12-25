"""How far the included prover gets on every task family, as served live: the bar another miner has to beat.

  python scripts/proof_ladder.py [--seconds 20]     # at most this long per length, on one core each

Prints the table in docs/proofs.md.
"""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from quench import build, judge, prove, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402


def reach(name: str, seconds: float) -> tuple[str, int]:
    task = make_task(name, 2026, staged=True)
    c = build.compile_c(task.c_src)
    rust = judge.admit_translation(task.render(FAMILIES[name].rust_reference))[1]
    examples, best, failed = hidden_inputs(task, 100), 0, 0
    for n in rnd.RUNGS:
        got = prove.search(c, rust, n, seconds=seconds, examples=examples)
        if got["result"] == "broken":
            raise SystemExit(f"{name}: the reference is wrong, {got}")
        failed = 0 if got["result"] == "proved" else failed + 1
        if failed == 2:  # as in prove.climb: one hard length may be followed by an easier one, which covers it
            break
        best = best if failed else n
    return name, best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    with ThreadPoolExecutor(a.workers) as pool:  # each search is its own process
        got = dict(pool.map(lambda n: reach(n, a.seconds), FAMILIES))
    print("| Proven to | Families |\n|---:|---|")
    for n in sorted(set(got.values()), reverse=True):
        print(f"| {n} bytes | {', '.join(f'`{k}`' for k, v in got.items() if v == n)} |")


if __name__ == "__main__":
    main()
