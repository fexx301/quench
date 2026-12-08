"""Difficulty gate: how often does the translator LLM get each family wrong?

For each family and seed: the LLM's first answer (no repair) and its final answer (after the
compile/self-fuzz repair loop) are each judged by 400 hidden inputs plus 20 s of fresh fuzzing
(a stronger breaker than the translator's own 8 s self-check).

  python scripts/difficulty.py --seeds 5 [--families lz77,tlv] > docs/difficulty.md
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, fuzz, judge, translate  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402


def broken(c_wasm, rust_src, task, fuzz_seed):
    """Return a short reason the translation is wrong, or None if it held."""
    v, wasm = judge.admit_translation(rust_src) if rust_src else (None, None)
    if wasm is None:
        return v.code if v else "NO_ANSWER"
    for d, cap in hidden_inputs(task, 400, salt="difficulty"):
        if judge.check_witness(c_wasm, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            return f"hidden:{d.hex()[:24]}"
    hit = fuzz.find_divergence(c_wasm, wasm, budget_s=20, seed=1000 + fuzz_seed)
    return f"fuzz:{hit[0].hex()[:24]}" if hit else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--families", default=",".join(sorted(FAMILIES)))
    a = ap.parse_args()
    rows = []
    for fam in a.families.split(","):
        first_bad = final_bad = 0
        notes = []
        for seed in range(1, a.seeds + 1):
            task = make_task(fam, 9000 + seed)
            c_wasm = build.compile_c(task.c_src)
            first = translate.translate(task.c_src, attempts=1, fuzz_s=0.01, log=lambda m: None)
            final = translate.translate(task.c_src, log=lambda m: None)
            fb, lb = broken(c_wasm, first, task, seed), broken(c_wasm, final, task, seed)
            first_bad += fb is not None
            final_bad += lb is not None
            if fb or lb:
                notes.append(f"seed {seed}: first={fb or 'ok'} final={lb or 'ok'}")
            print(f"{fam} seed {seed}: first={fb or 'ok'} final={lb or 'ok'}", file=sys.stderr, flush=True)
        rows.append((fam, first_bad, final_bad, a.seeds, notes))
    import os
    print(f"# Difficulty: model `{os.environ.get('QUENCH_LLM_MODEL', 'anthropic/claude-haiku-5.5')}`\n")
    print("| family | first answer wrong | final answer wrong (after repair) |\n|---|---|---|")
    for fam, fb, lb, n, _ in rows:
        print(f"| {fam} | {fb}/{n} | {lb}/{n} |")
    print()
    for fam, _, _, _, notes in rows:
        for nt in notes:
            print(f"- {fam} {nt}")


if __name__ == "__main__":
    main()
