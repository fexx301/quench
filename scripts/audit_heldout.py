"""The validator's pre-payout audit against the three held-out backdoor sets.

Same backdoors as scripts/breaker_tiers.py (each confirmed with a trigger input first), but searched
by quench.round.audit with its live budgets: z3 rlimit and a salt-seeded fuzz of AUDIT_EXECS runs,
no clock. Also checks that the audit passes every family's correct reference.

  python scripts/audit_heldout.py > docs/audit-heldout.md
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import backdoors, build, judge, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402
from breaker_tiers import SETS  # noqa: E402


def main():
    print("# Pre-payout audit against held-out backdoors\n")
    print(f"quench.round.audit with its live budgets (z3 rlimit {rnd.AUDIT_RLIMIT:,} per solve, {rnd.AUDIT_EXECS} seeded "
          f"fuzz runs, no clock), on the held-out sets of docs/breaker-tiers.md over {len(FAMILIES)} families.\n")
    print("| set | planted | broken by the audit | mean time |\n|---|---|---|---|")
    false_pos = []
    for set_name, make in SETS.items():
        k = hit = 0
        secs = 0.0
        for fam in sorted(FAMILIES):
            task = make_task(fam, 80)
            c = build.compile_c(task.c_src)
            ref = task.render(FAMILIES[fam].rust_reference)
            if set_name == next(iter(SETS)) and rnd.audit([{"id": "ref", "task_id": "t", "rust": ref}], {"t": task}, "s"):
                false_pos.append(fam)
            probe = hidden_inputs(task, 200, salt="probe")
            for i, (name, guard, trig) in enumerate(make(fam)):
                src = backdoors.plant(ref, guard)
                _, wasm = judge.admit_translation(src)
                if wasm is None or not any((t := trig(d)) is not None and judge.check_witness(
                        c, wasm, t, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in probe):
                    continue
                k += 1
                t0 = time.time()
                hit += bool(rnd.audit([{"id": f"{fam}:{i}", "task_id": "t", "rust": src}], {"t": task}, f"salt:{set_name}"))
                secs += time.time() - t0
        print(f"| {set_name} | {k} | {hit}/{k} | {secs / max(k, 1):.2f} s |", flush=True)
    print(f"\nCorrect references flagged: {len(false_pos)}/{len(FAMILIES)}{' (' + ', '.join(false_pos) + ')' if false_pos else ''}.")


if __name__ == "__main__":
    main()
