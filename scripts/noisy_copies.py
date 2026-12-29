"""The best disguise that we could automate against quench/alike.py: useless bits in every line of a copy. Takes about a minute.

  python scripts/noisy_copies.py

Each of six wallets gets the same translation. In every copy, other numbers and variables go through a function that changes nothing, which the
compiler cannot know. Each wallet has its own kind of calculation there and its own way of writing it. More places get brackets, which cost
nothing at all. What no longer compiles or gives other results is taken back, as an attacker would do. scripts/near_copies.py has the other attacks.
"""
from __future__ import annotations

import json
import random
import re
import statistics
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import alike, build, job, quality, sandbox  # noqa: E402
from scripts.near_copies import compiled, programs, three_tricks  # noqa: E402

WALLETS = 6
# q is always 0, and each of these then gives `self`
KINDS = ["(self.rotate_left(q as u32 & 7) ^ q.rotate_right(3)).wrapping_add(q)", "self.wrapping_add(q.wrapping_mul(q.wrapping_add(37))).wrapping_mul(q.wrapping_add(1))",
         "self ^ ((q as f64 * 1.5 + 0.25) as $t)", "self.wrapping_sub(q / 7).wrapping_add(q % 13)",
         "{ let m = [0 as $t; 8]; self ^ m[(q as usize) & 7] }", "if q > 5 { !self } else if q == 3 { self >> 1 } else { self }"]
CALLS = ["z({0})", "(z({0}))", "{{ z({0}) }}", "z::<_>({0})", "(0, z({0})).1", "[z({0})][0]"]
BRACKETS = ["({0})", "{{ {0} }}", "(0, {0}).1", "[{0}][0]", "(({0}),).0", "({{ {0} }})"]
NUMBER = r"(?<![\w.#'\"])(?:0x[0-9a-fA-F_]+|\d[\d_]*)(?![\w.'\"])"
NAME = r"(?<![\w.#'\"&:])[a-z_]\w*(?!\s*[\w(!:{'\"]|\s*<|\s*[-+*/|&^%]?=(?!=))"
NOT_NAMES = alike.KEYWORDS | set("crate super core str self Some None Ok Err".split())
DISGUISES = {"noise on 30% of the numbers and variables": (.3, .5, None), "noise on 60%": (.6, .5, None), "noise on 90%": (.9, .9, None),
             "three free tricks, then noise on 60%": (.6, .5, three_tricks)}


def helper(wallet: int) -> str:
    return ("\n#[allow(dead_code)] static Z: core::sync::atomic::AtomicU8 = core::sync::atomic::AtomicU8::new(0);\n#[allow(dead_code)] trait Zz { fn zz(self) -> Self; }\n"
            "macro_rules! zz { ($($t:ty)*) => { $(impl Zz for $t { #[inline(always)] fn zz(self) -> Self { let q = Z.load(core::sync::atomic::Ordering::Relaxed) as $t; "
            + KINDS[wallet] + " } })* } }\nzz!(u8 i8 u16 i16 u32 i32 u64 i64 usize isize);\n#[allow(dead_code)] #[inline(always)] fn z<T: Zz>(x: T) -> T { x.zz() }\n")


def errors(rust: str) -> list[tuple[int, int]] | None:
    """Where rustc finds errors, as byte positions, or None if there are none."""
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([build._rustc(), "--edition=2021", "--crate-type=lib", "--emit=metadata", "--error-format=json", "-Awarnings",
                            "--target=wasm32-unknown-unknown", "-o", f"{tmp}/x", "-"], input=rust, capture_output=True, text=True)
    found = [json.loads(line) for line in r.stderr.splitlines() if line.startswith("{")]
    return [(s["byte_start"], s["byte_end"]) for d in found if d.get("level") == "error" for s in d["spans"]] if r.returncode else None


def noisy(rust: str, wallet: int, rng, cases, share: float, brackets: float, first) -> str:
    """One wallet's copy, with as much noise as still works."""
    rust = first(rust, rng, None, wallet) if first else rust
    head, rest = rust.split("\n", 1)
    head += helper(wallet)
    places = {}
    for m in re.finditer(f"{NUMBER}|{NAME}", rest):
        if m.start() > rest.find("fn ") and m[0] not in NOT_NAMES:
            form = CALLS if rng.random() < share else BRACKETS if rng.random() < brackets else None
            if form:
                places[m.span()] = form[wallet]

    def put(chosen):
        out, at, size, where = [head], 0, len(head.encode()), []
        for a, b in chosen:
            new = places[a, b].format(rest[a:b])
            size += len(rest[at:a].encode())
            where.append((size, size + len(new.encode())))
            out += [rest[at:a], new]
            size, at = where[-1][1], b
        return "".join(out) + rest[at:], where

    chosen = sorted(places)
    while chosen:
        text, where = put(chosen)
        bad = errors(text)
        if bad is None:
            break
        drop = {i for i, (a, b) in enumerate(where) if any(s < b and e > a for s, e in bad)}
        drop = drop or set(rng.sample(range(len(chosen)), -(-len(chosen) // 5)))
        chosen = [c for i, c in enumerate(chosen) if i not in drop]

    def works(some):
        made = compiled(put(some)[0])
        return bool(made) and results(made[1], cases) == wanted
    wanted = results(build.compile_rust(rust), cases)
    while chosen and not works(chosen):  # find one place that changes the result, and take it back
        a, b = 0, len(chosen)
        while b - a > 1:
            m = (a + b) // 2
            a, b = (m, b) if works(chosen[a:m]) else (a, m)
        chosen = chosen[:a] + chosen[b:]
    return put(chosen)[0]


def results(wasm: bytes, cases) -> list:
    run = sandbox.Runner(wasm)
    return [run.run(*case).observable() for case in cases]


def mark(rust: str, wasm: bytes, c: str, c_wasm: bytes, cases) -> float:
    a, b = sandbox.Runner(c_wasm), sandbox.Runner(wasm)
    return quality.score(sum(a.run(*x).fuel for x in cases), sum(b.run(*x).fuel for x in cases), c, rust, len(c_wasm), len(wasm))["quality"]


def attack(job_of: tuple) -> tuple[str, int, float, float, float]:
    """(disguise, program, shares, quality kept, pay in honest translations) for one program and all wallets."""
    name, number, rust, c = job_of
    c_wasm, plain = build.compile_c(c), build.compile_rust(rust)
    cases = [x for x in job.hidden_tests(c, [(b"", 4096), (b"\x05abcde", 4096)], "noise", 40)]
    works = [compiled(noisy(rust, w, random.Random(f"{name}{number}{w}"), cases, *DISGUISES[name])) for w in range(WALLETS)]
    need, honest = alike.needs((c, c_wasm)), mark(rust, plain, c, c_wasm, cases)
    shares = [1 / sum(1.0 if a is b else alike.counts_against(a, b, need) for b in works) for a in works]
    marks = [mark(*w, c, c_wasm, cases) / honest for w in works]
    return name, number, sum(shares), statistics.mean(marks), sum(s * m for s, m in zip(shares, marks))


def main():
    model, _, _, c = programs()
    with ThreadPoolExecutor() as pool:
        rows = list(pool.map(attack, [(name, n, rust, c[rust]) for name in DISGUISES for n, rust in enumerate(model[:12])]))  # 12 real programs
    print(f"| {WALLETS} wallets hand in one translation, each copy with | Shares | Quality kept | Paid like so many honest translations | At most |\n|---|---:|---:|---:|---:|")
    for name in DISGUISES:
        _, _, shares, kept, paid = zip(*(r for r in rows if r[0] == name))
        print(f"| {name} | {statistics.mean(shares):.2f} | {statistics.mean(kept):.2f} | {statistics.mean(paid):.2f} | {max(paid):.2f} |")
    best = [max([1.0] + [r[4] for r in rows if r[1] == n]) for n in {r[1] for r in rows}]
    print(f"| **whatever pays best for the program, or no disguise** | | | **{statistics.mean(best):.2f}** | {max(best):.2f} |")


if __name__ == "__main__":
    main()
