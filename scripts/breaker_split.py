"""Which breaker method catches which live target? Re-runs the symbolic tier and the fuzzer *separately*
on every canary and every staged-backdoor translation in the local round log, with the corpus a live
breaker gets (64 seeds from the public family generator) and half the live 10 s budget each.

The live breaker runs symbolic first and fuzzes only if that misses, so the round log can't say which
method found a kill. This can. A hit counts only if it replays as a divergence where the C is defined.

    python scripts/breaker_split.py [rounds_dir] > docs/breaker-split.md
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, fuzz, harvest, judge  # noqa: E402
from quench.backdoors import R as BACKDOOR_RETURN  # noqa: E402
from quench.tasks import hidden_inputs, make_task  # noqa: E402

BUDGET = 5.0  # each method alone gets what the live breaker gives symbolic: half of --break-budget 10
BACKDOOR_UID = "4"  # deploy/neurons.conf: translator_bd


def caught(c_wasm, wasm, hit):
    return hit is not None and judge.check_witness(c_wasm, wasm, hit[0], hit[1]).code == judge.SEMANTIC_DIVERGENCE_CAUGHT


def one(t):
    kind, rec_name, family, seed, staged, rust = t
    task = make_task(family, seed, staged=staged)
    c_wasm = build.compile_c(task.c_src)
    _, wasm = judge.admit_translation(rust)
    if wasm is None:
        return kind, family, rec_name, None, None
    corpus = hidden_inputs(make_task(family, seed), 64, salt=f"breaker:{rec_name}")  # what miner.py seeds with
    sym = caught(c_wasm, wasm, harvest.find(c_wasm, wasm, rust, corpus, budget_s=BUDGET, use_lock=False))
    fz = caught(c_wasm, wasm, fuzz.find_divergence(c_wasm, wasm, budget_s=BUDGET, seed=1, corpus=corpus,
                                                   tokens=fuzz.constants(wasm, rust)))
    return kind, family, rec_name, sym, fz


def targets(d: Path):
    for f in sorted(d.glob("*.json"), key=lambda p: int(p.stem) if p.stem.isdigit() else -1):
        if not f.stem.isdigit():
            continue
        r = json.loads(f.read_text())
        fam, seed, staged = r["family"], int(r["seed"]), bool(r.get("staged"))
        if r.get("canary"):
            yield ("canary backdoor" if str(BACKDOOR_RETURN) in r["canary"] else "canary mutant"), r["task_id"], fam, seed, staged, r["canary"]
        bd = r.get("translations", {}).get(BACKDOOR_UID, {})
        if bd.get("verdict") == judge.ACCEPTED:
            yield "staged backdoor translator", r["task_id"], fam, seed, staged, bd["rust"]


def main():
    d = Path(sys.argv[1] if len(sys.argv) > 1 else "rounds")
    ts = list(targets(d))
    with ProcessPoolExecutor() as pool:
        res = list(pool.map(one, ts))
    rows = {}
    only = {"symbolic": [], "fuzzing": []}
    for kind, fam, rec, sym, fz in res:
        if sym is None:
            continue
        r = rows.setdefault(kind, [0, 0, 0, 0, 0])
        r[0] += 1; r[1] += sym; r[2] += fz; r[3] += sym and not fz; r[4] += fz and not sym
        if sym != fz:
            only["symbolic" if sym else "fuzzing"].append(f"{kind}, `{fam}`, round {rec}")
    print(f"# Breaker methods, separately, on the live targets\n\n{len(res)} targets from the live round log (rounds "
          f"{min(int(r[2]) for r in res)}–{max(int(r[2]) for r in res)}); each method alone, {BUDGET:g} s, "
          f"the live breaker's 64-seed corpus. `scripts/breaker_split.py`.\n")
    print("| target | n | symbolic | fuzzing | only symbolic | only fuzzing |\n|---|---|---|---|---|---|")
    tot = [0] * 5
    for kind in sorted(rows):
        r = rows[kind]; tot = [a + b for a, b in zip(tot, r)]
        print(f"| {kind} | {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} |")
    print(f"| **all** | {tot[0]} | {tot[1]} | {tot[2]} | {tot[3]} | {tot[4]} |")
    for m, xs in only.items():
        if xs:
            print(f"\nCaught only by {m} ({len(xs)}):\n" + "\n".join(f"- {x}" for x in xs[:40]))


if __name__ == "__main__":
    main()
