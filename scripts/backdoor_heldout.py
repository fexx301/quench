"""Held-out backdoor shapes: the breaker was not tuned against these.

The canary's own backdoor (four literal bytes) is the shape the dictionary breaker was built for, so
its 18/18 says little about breaker skill in general. These five shapes were written before any breaker
ran on them. Each guard is planted at the top of a correct translation, and a constructed trigger
input confirms it really changes the output (so a miss is a real miss, not an equivalent mutant).

  python scripts/backdoor_heldout.py > docs/backdoor-heldout.md
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, fuzz, judge  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402

from quench.backdoors import R, plant, shapes  # noqa: E402,F401


def main():
    budget = 10
    print("# Held-out backdoor shapes\n")
    print(f"Each cell: plain fuzzing / dictionary fuzzing, {budget} s each, after confirming a trigger input changes the output.\n")
    rng = random.Random(2026)
    names = [n for n, _, _ in shapes(rng)][1:]
    print("| family | " + " | ".join(names) + " |\n|---|" + "---|" * len(names))
    tot = {n: [0, 0, 0] for n in names}  # planted-and-confirmed, plain found, dict found
    for fam in sorted(FAMILIES):
        task = make_task(fam, 80)
        c = build.compile_c(task.c_src)
        ref = task.render(FAMILIES[fam].rust_reference)
        corpus = hidden_inputs(task, 64, salt="breaker")
        probe = hidden_inputs(task, 200, salt="probe")
        cells = []
        for name, guard, trig in shapes(random.Random(f"{fam}:shapes"))[1:]:
            src = plant(ref, guard)
            _, wasm = judge.admit_translation(src)
            confirmed = wasm is not None and any(
                (t := trig(d)) is not None and judge.check_witness(c, wasm, t, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT
                for d, cap in probe)
            if not confirmed:
                cells.append("n/a")
                continue
            tot[name][0] += 1
            p = fuzz.find_divergence(c, wasm, budget_s=budget, seed=1, corpus=corpus) is not None
            d = fuzz.find_divergence(c, wasm, budget_s=budget, seed=1, corpus=corpus, tokens=fuzz.constants(wasm, src)) is not None
            tot[name][1] += p
            tot[name][2] += d
            cells.append(f"{'found' if p else 'missed'} / {'found' if d else 'missed'}")
            print(f"{fam} {name}: plain={p} dict={d}", file=sys.stderr, flush=True)
        print(f"| {fam} | " + " | ".join(cells) + " |", flush=True)
    print("\n| shape | planted (confirmed) | plain finds | dictionary finds |\n|---|---|---|---|")
    for n, (k, p, d) in tot.items():
        print(f"| {n} | {k} | {p}/{k} | {d}/{k} |")


if __name__ == "__main__":
    main()
