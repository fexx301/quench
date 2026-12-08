"""Acceptance check for a task family module (quench/tasks/<name>.py), before it is registered.

  python scripts/check_family.py <name> [--seeds 5]

Passes only if, for every seed:
  * the C compiles (wasm32, -nostdlib, UBSan traps) and the reference Rust passes the safe-Rust gate;
  * the reference matches C on 400 generated inputs and survives 5 s of differential fuzzing;
  * the naive Rust compiles and is caught by at least one generated input;
  * generated inputs exercise both successful results (rc >= 0) and errors (rc < 0);
  * fewer than 10% of generated inputs hit C undefined behaviour (a UBSan trap).
"""
import argparse
import importlib
import random
import sys
from pathlib import Path
from string import Template

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, fuzz, judge, sandbox  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--seeds", type=int, default=5)
    a = ap.parse_args()
    m = importlib.import_module(f"quench.tasks.{a.name}")
    assert m.NAME == a.name, "NAME must match the module name"
    ok = True
    for seed in range(1, a.seeds + 1):
        p = m.params(random.Random(f"{a.name}:{seed}"))
        c_src = Template(m.C).substitute(p)
        c = build.compile_c(c_src)
        v, ref = judge.admit_translation(Template(m.RUST_REFERENCE).substitute(p))
        if ref is None:
            print(f"seed {seed}: reference rejected: {v.code}\n{v.detail[-2000:]}")
            return 1
        vn, nav = judge.admit_translation(Template(m.RUST_NAIVE).substitute(p))
        if nav is None:
            print(f"seed {seed}: naive rejected: {vn.code}\n{vn.detail[-1500:]}")
            return 1
        rng = random.Random(f"{a.name}:{seed}:inputs")
        cases = []
        while len(cases) < 400:
            cases += m.inputs(rng, p)
        cases = cases[:400]
        mism = [(d, cap, r.detail) for d, cap in cases
                if (r := judge.check_witness(c, ref, d, cap)).code == judge.SEMANTIC_DIVERGENCE_CAUGHT]
        outs = [sandbox.run(c, d, cap) for d, cap in cases]
        ub = sum(o.trapped for o in outs)
        good = sum(1 for o in outs if not o.trapped and o.rc >= 0)
        bad = sum(1 for o in outs if not o.trapped and o.rc < 0)
        naive = sum(judge.check_witness(c, nav, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in cases)
        fz = fuzz.find_divergence(c, ref, budget_s=5, seed=seed, corpus=cases[:64])
        line = (f"seed {seed} {p}: ref mismatches {len(mism)}, fuzz {'DIVERGES ' + fz[0].hex() if fz else 'clean'}, "
                f"naive caught {naive}, ok {good}, errors {bad}, UB {ub}")
        print(line)
        if mism:
            d, cap, det = mism[0]
            print(f"  first mismatch: input {d[:80]!r} cap {cap}: {det[:300]}")
        if mism or fz or naive == 0 or good == 0 or bad == 0 or ub >= 40:
            ok = False
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
