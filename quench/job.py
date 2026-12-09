"""Customer jobs: arbitrary C (one `target` entry point) plus the customer's example inputs.

A family task has a structure-aware generator for its hidden tests. A customer's C has none, so a
job's hidden tests are the customer's examples plus seeded mutations of them (byte inserts, deletes,
overwrites, using bytes the examples contain), keeping only inputs on which the C is defined. They are
a pure function of (C, examples, salt); the salt is a block hash from after the translations were
bonded, so translators can't see them first and anyone can regenerate them. Generic tests are weaker
than a family's, which is why `mutation_score` measures them against the accepted translation.
"""
from __future__ import annotations

import hashlib
import random
import re

from . import build, fuzz, judge, round as rnd, sandbox

# A job has no structure-aware generator, so it gets more tests than a family's 120. On fnmatch, 400 lift the
# mutation score from 104/200 to 110/200 (1000: 111/200); most mutants left are equivalent or need deeper search.
HIDDEN_TESTS = 400


def load_examples(text: str) -> list[tuple[bytes, int]]:
    """One example per line: `<hex input> <cap>`; blank lines and lines starting with # are skipped."""
    out = []
    for ln in text.splitlines():
        if ln.strip() and not ln.lstrip().startswith("#"):
            hx, cap = ln.split()[:2]
            out.append((bytes.fromhex(hx), int(cap)))
    return out


def hidden_tests(c_src: str, examples: list[tuple[bytes, int]], salt: str, n: int = HIDDEN_TESTS) -> list[tuple[bytes, int]]:
    c = build.compile_c(c_src)
    rng = random.Random(hashlib.sha256(f"job-hidden|{salt}".encode()).digest())
    tokens = [bytes([b]) for b in sorted({b for d, _ in examples for b in d})]
    out = [(d, cap) for d, cap in examples if not sandbox.run(c, d, cap).trapped]
    for _ in range(50 * n):  # bounded: a C that traps on almost everything yields fewer tests, never a hang
        if len(out) >= n or not examples:
            break
        base, cap = rng.choice(examples)
        d = fuzz._mutate(rng, base, tokens)
        if not sandbox.run(c, d, cap).trapped:
            out.append((d, cap))
    return out


def run_tests(c_src: str, rust: str, tests: list[tuple[bytes, int]]) -> tuple[judge.Verdict, judge.Verdict | None]:
    """(gate verdict, first failing test's verdict or None). A translation passes if the gate admits it
    and no test shows a divergence."""
    v, wasm = judge.admit_translation(rust)
    if wasm is None:
        return v, None
    c = build.compile_c(c_src)
    fail = next((w for d, cap in tests if (w := judge.check_witness(c, wasm, d, cap)).code == judge.SEMANTIC_DIVERGENCE_CAUGHT), None)
    return v, fail


def mutation_score(c_src: str, rust: str, tests: list[tuple[bytes, int]], limit: int = 200) -> tuple[int, int]:
    """(caught, compiled): every single-site slip from round.MUTATIONS applied to the translation, pattern
    by pattern up to `limit`; a mutant counts if it compiles, and is caught if a test tells it from C.
    Some uncaught mutants are equivalent to the original, so this is a lower bound on test strength."""
    body_at = rust.index("{")  # every function body; the first signature stays as is
    head, body = rust[:body_at], rust[body_at:]
    caught = compiled = 0
    for pat, rep in rnd.MUTATIONS:
        for m in re.finditer(pat, body):
            if compiled >= limit:
                return caught, compiled
            r = rep if rep is not None else str(int(m.group(1)) + 1)
            mutant = head + body[:m.start()] + r + body[m.end():]
            v, fail = run_tests(c_src, mutant, tests)
            if v.code != judge.ACCEPTED:
                continue
            compiled += 1
            caught += fail is not None
    return caught, compiled
