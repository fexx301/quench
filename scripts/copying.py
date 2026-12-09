"""Does last round's correct answer still pass a new round? Per family: the reference translation for
seed s is submitted against the task for seed s+100 (fresh per-round parameters) on hidden tests.

  python scripts/copying.py > docs/copying.md
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import round as rnd  # noqa: E402
from quench.tasks import FAMILIES, make_task  # noqa: E402

print("# Copying a previous round's answer\n\nReference for seed s submitted to the task for seed s+100, "
      "seeds 1-10, pairs with identical task C skipped.\n\n| family | copied answer fails | of |\n|---|---|---|")
for fam in sorted(FAMILIES):
    fails = tot = 0
    for s in range(1, 11):
        a, b = make_task(fam, s), make_task(fam, s + 100)
        if a.c_src != b.c_src:  # the generated stage differs even when the parameters match
            tot += 1
            fails += not rnd.evaluate_translations(b, {1: a.render(FAMILIES[fam].rust_reference)}, hidden_salt="copy")[1].survived_hidden
    print(f"| {fam} | {fails} | {tot} |", flush=True)
