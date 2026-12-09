"""A customer job end to end: upstream C in, certified safe Rust out, paid through QuenchEscrow.

  python scripts/customer_job.py check job.c examples.txt rust.rs [--salt S]
      Offline, no chain: the generic hidden tests (and how C's outputs spread across them), the
      safe-Rust gate, the pre-payout audit and the mutation score for one translation.
"""
import argparse
import collections
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, job, round as rnd, sandbox  # noqa: E402


def check(a) -> int:
    c_src, rust = Path(a.c).read_text(), Path(a.rust).read_text()
    examples = job.load_examples(Path(a.examples).read_text())
    tests = job.hidden_tests(c_src, examples, a.salt)
    c = build.compile_c(c_src)
    spread = collections.Counter(sandbox.run(c, d, cap).observable() for d, cap in tests)
    print(f"hidden tests: {len(tests)} ({len(examples)} customer examples + {len(tests) - len(examples)} seeded mutations)")
    print("C outputs across them: " + ", ".join(f"{o!r} x{k}" for o, k in spread.most_common()))
    v, fail = job.run_tests(c_src, rust, tests)
    print(f"gate: {v.code}; hidden tests: {'FAILED ' + fail.detail if fail else 'all pass' if v.code == 'ACCEPTED' else 'not run'}")
    found = rnd.audit([{"id": "check", "task_id": "job", "rust": rust}], {"job": types.SimpleNamespace(c_src=c_src)},
                      a.salt, corpus=examples)
    print(f"audit: {'BROKE it with ' + str(found['check']) if found else 'found nothing'}")
    caught, compiled = job.mutation_score(c_src, rust, tests)
    print(f"mutation score: hidden tests catch {caught}/{compiled} compiling single-site mutants")
    return 0 if v.code == "ACCEPTED" and not fail and not found else 1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("c")
    c.add_argument("examples")
    c.add_argument("rust")
    c.add_argument("--salt", default="offline-check")
    a = ap.parse_args()
    return check(a)


if __name__ == "__main__":
    sys.exit(main())
