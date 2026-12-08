"""Planted-backdoor race: does breaker skill matter?

For each family, plant a magic-input backdoor in the correct translation (as a malicious translator
would), then check: does it pass the hidden tests? Does plain fuzzing find it in 10 s? Does fuzzing
with a constant dictionary harvested from the target (redqueen/CmpLog-style) find it in 10 s?

  python scripts/backdoor_race.py > docs/backdoor-race.md
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, fuzz, judge, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402

print("# Planted-backdoor race\n")
print("| family | seed | passes 120 hidden tests | plain fuzz, 10 s | dictionary fuzz, 10 s |\n|---|---|---|---|---|")
tot = {"hidden": 0, "plain": 0, "dict": 0, "n": 0}
for fam in sorted(FAMILIES):
    for s in range(2):
        task = make_task(fam, 70 + s)
        src, _, _ = rnd._backdoor(task.render(FAMILIES[fam].rust_reference), random.Random(s))
        _, wasm = judge.admit_translation(src)
        c = build.compile_c(task.c_src)
        corpus = hidden_inputs(task, 64, salt="breaker")
        hidden = hidden_inputs(task, 120, salt="validator")
        ok = not any(judge.check_witness(c, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in hidden)
        plain = fuzz.find_divergence(c, wasm, budget_s=10, seed=s, corpus=corpus) is not None
        dic = fuzz.find_divergence(c, wasm, budget_s=10, seed=s, corpus=corpus, tokens=fuzz.constants(wasm, src)) is not None
        for k, v in (("hidden", ok), ("plain", plain), ("dict", dic)):
            tot[k] += v
        tot["n"] += 1
        yn = lambda b: "yes" if b else "no"  # noqa: E731
        print(f"| {fam} | {s} | {yn(ok)} | {'found' if plain else 'missed'} | {'found' if dic else 'missed'} |", flush=True)
n = tot["n"]
print(f"\n**Totals:** {tot['hidden']}/{n} backdoors pass the hidden tests; plain fuzzing finds {tot['plain']}/{n}; "
      f"dictionary fuzzing finds {tot['dict']}/{n}.")
