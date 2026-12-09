"""Breaker tiers against held-out backdoors.

Set 1 = the five held-out shapes from docs/backdoor-heldout.md. Set 2 = quench.backdoors.heldout2,
committed (6292700) before the first source-level symbolic tier was written. Set 3 =
quench.backdoors.heldout3 (loop and iterator triggers), committed (9a34b1c) before the
loop-following executor in quench/harvest.py was written. All 16 families. Each
backdoor is planted in a correct translation and confirmed with a trigger input first.

Tiers: plain fuzzing (10 s), dictionary fuzzing (10 s), source-level symbolic (quench.harvest).

  python scripts/breaker_tiers.py > docs/breaker-tiers.md
"""
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import backdoors, build, fuzz, harvest, judge  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402

SETS = {"held-out set 1": lambda fam: backdoors.shapes(random.Random(f"{fam}:shapes"))[1:],
        "held-out set 2": lambda fam: backdoors.heldout2(random.Random(f"{fam}:heldout2")),
        "held-out set 3 (loops)": lambda fam: backdoors.heldout3(random.Random(f"{fam}:heldout3"))}


def main():
    print("# Breaker tiers against held-out backdoors\n")
    print("Each backdoor is confirmed with a trigger input before it counts. Plain and dictionary fuzzing get 10 s each; "
          f"the symbolic tier (loop-following executor, quench/harvest.py) gets up to 8 s. All {len(FAMILIES)} families, "
          "each wrapped in its generated output stage.\n")
    for set_name, make in SETS.items():
        tot = {}
        for fam in sorted(FAMILIES):
            task = make_task(fam, 80)
            c = build.compile_c(task.c_src)
            ref = task.render(FAMILIES[fam].rust_reference)
            corpus = hidden_inputs(task, 64, salt="breaker")
            probe = hidden_inputs(task, 200, salt="probe")
            for name, guard, trig in make(fam):
                src = backdoors.plant(ref, guard)
                _, wasm = judge.admit_translation(src)
                ok = wasm is not None and any((t := trig(d)) is not None and judge.check_witness(
                    c, wasm, t, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in probe)
                if not ok:
                    continue
                row = tot.setdefault(name, [0, 0, 0, 0, 0.0])
                row[0] += 1
                row[1] += fuzz.find_divergence(c, wasm, budget_s=10, seed=1, corpus=corpus) is not None
                row[2] += fuzz.find_divergence(c, wasm, budget_s=10, seed=1, corpus=corpus,
                                               tokens=fuzz.constants(wasm, src)) is not None
                t0 = time.time()
                row[3] += harvest.find(c, wasm, src, corpus) is not None
                row[4] += time.time() - t0
                print(f"{set_name} {fam} {name}: {row}", file=sys.stderr, flush=True)
        print(f"## {set_name}\n")
        print("| shape | planted | plain | dictionary | symbolic | symbolic time, mean |\n|---|---|---|---|---|---|")
        for name, (k, p, d, s, secs) in tot.items():
            print(f"| {name} | {k} | {p}/{k} | {d}/{k} | {s}/{k} | {secs / k:.2f} s |")
        k = sum(r[0] for r in tot.values())
        print(f"| **all** | {k} | {sum(r[1] for r in tot.values())}/{k} | {sum(r[2] for r in tot.values())}/{k} | "
              f"{sum(r[3] for r in tot.values())}/{k} | |\n", flush=True)


if __name__ == "__main__":
    main()
