"""How far one translation is the same work as another.

Dressing one translation up as many must not pay, so this looks at what is costly to change. In the source, names, numbers, comments,
attributes and the order of functions make no difference. In the compiled code, operations are compared without their operands and
without the author's inlining wishes, which also sees through macros.

What works against a plain comparison, all in scripts/near_copies.py and scripts/copy_lab.py:
- Useless code around every copy, of another kind each time, or noise inside every line. So the compiled code counts only as far as it
  matters: operations are switched off, and stay off if all hidden tests still end the same (prover/src/needed.rs). What is compared is what is left.
- Detours that the tests do need: a value stored and read back, or changed and changed back. Whatever only gives an earlier value again does not count.
- Useless words in the source. No program counts as larger there than the C needs: two that share as many words as the whole C has share the
  work, however much is wrapped around it.
- Padding only one copy. So this asks how much of the SMALLER program is inside the larger one.
- One giant that contains every common phrase, to make strangers look like its copies. So a program counts only against those that
  are at least half its size. The larger one is the copy, and is paid only for what is new in it.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache

from . import quality

SOURCE, COMPILED = (0.60, 0.80), (0.70, 0.85)   # of the smaller program found in the larger: independent up to the first, the same work from the second
NEEDED = 0.63, 0.78                             # the same, for what the tests need of the compiled code, in either of two views
LARGER = 2                                      # how much larger a program may be and still count against this one
NEED = 1.2, 1.0                                 # what a translation needs at most, in tokens and compiled operations of the C (docs/copying.md)
WORDS, WIDTH = 6, 5                             # words, and operations, in a row that are compared
KEYWORDS = frozenset("as break const continue else enum fn for if impl in let loop match mod move mut pub ref return self static struct trait type where while "
                     "i8 u8 i16 u16 i32 u32 i64 u64 usize isize bool true false".split())
INLINING = re.compile(r"#!?\s*\[[^\]]*\b(?:inline|cold)\b[^\]]*\]")
NOISE = {0x01, 0x0B, 0x20, 0x21, 0x22, 0x1A}  # nop, end, moving locals about, drop


def _operations(wasm: bytes) -> list[list[int]]:
    """The operations of each function."""
    at = 8

    def number() -> int:
        nonlocal at
        value = shift = 0
        while True:
            b = wasm[at]
            at += 1
            value |= (b & 0x7F) << shift
            shift += 7
            if b < 0x80:
                return value
    functions = []
    while at < len(wasm):
        section, size = wasm[at], 0
        at += 1
        size = number()
        after = at + size
        if section == 10:
            for _ in range(number()):
                size = number()
                end, ops = at + size, []
                for _ in range(number()):
                    number()
                    at += 1
                while at < end:
                    op = wasm[at]
                    at += 1
                    if op > 0xFC:  # SIMD: its operands are unknown here, and guessing could run away. The source is still compared
                        break
                    if op == 0xFC:
                        sub = number()
                        op = 0xFC00 | sub
                        for _ in range({8: 2, 9: 1, 10: 2, 11: 1, 12: 2, 13: 1, 14: 2, 15: 1, 16: 1, 17: 1}.get(sub, 0)):
                            number()
                    elif op in (0x02, 0x03, 0x04, 0x0C, 0x0D, 0x10, 0x12, 0x41, 0x42, 0x3F, 0x40, 0xD0, 0xD2) or 0x20 <= op <= 0x26:
                        number()
                    elif op in (0x11, 0x13) or 0x28 <= op <= 0x3E:
                        number(), number()
                    elif op == 0x0E:
                        for _ in range(number() + 1):
                            number()
                    elif op == 0x1C:
                        for _ in range(number()):
                            at += 1
                    elif op in (0x43, 0x44):
                        at += 4 if op == 0x43 else 8
                    if op not in NOISE:
                        ops.append(op)
                functions.append(ops)
                at = end
        at = after
    return functions


def _in_a_row(functions: list[list[int]]) -> Counter:
    return Counter(tuple(f[i:i + WIDTH]) for f in functions for i in range(max(0, len(f) - WIDTH + 1)))


def _runs(wasm: bytes) -> Counter:
    return _in_a_row(_operations(wasm))


@lru_cache(maxsize=1)
def _everybodys() -> Counter:
    """What the compiler puts into every translation: our entry points, bounds checks and copying."""
    from . import build
    return _runs(build.compile_rust("#![no_std]\npub fn target(i: &[u8], o: &mut [u8]) -> i32 { let n = i.len() / 2; o[..n].copy_from_slice(&i[n..]); i32::from(o[n]) }"))


@lru_cache(maxsize=1024)
def _words(rust: str) -> Counter:
    """Runs of words, with every name as `x` and every number as `0`."""
    from . import build
    plain = []
    for w in build._rust_tokens(re.sub(r"#!?\s*\[[^\]]*\]", "", rust)):
        w = w if w in KEYWORDS else "x" if w[0] == "_" or w[0].isalpha() else "0" if w.isdigit() else w
        if w != "0" or plain[-1:] != ["0"]:
            plain.append(w)
    return Counter(tuple(plain[i:i + WORDS]) for i in range(max(0, len(plain) - WORDS + 1)))


@lru_cache(maxsize=1024)
def _built(rust: str, wasm: bytes) -> Counter:
    """Runs of operations, built without the author's inlining wishes."""
    from . import build
    plain = INLINING.sub("", rust)
    if plain != rust:
        try:
            wasm = build.compile_rust(plain)
        except build.CompileError:
            pass
    return _runs(wasm) - _everybodys()


@lru_cache(maxsize=2)
def _library(level: str) -> bytes:
    """A module with what the compiler brings along to copy, fill and compare memory."""
    from . import build
    return build.compile_rust("#![no_std]\npub fn target(i: &[u8], o: &mut [u8]) -> i32 { let n = i.len() / 2; o[..n].copy_from_slice(&i[n..]); o[n..].fill(3); "
                              "o.copy_within(1..n, 2); i32::from(o[..n] == i[..n]) }", level)


def needed(rust: str, c_wasm: bytes, tests: list[tuple[bytes, int]]) -> tuple[Counter, Counter] | None:
    """What the tests need of the compiled code, in two views: the operations in a row, in a small build, and what each operation was computed from, in a build
    that is not optimised. Optimising cleans noise up, but it also rearranges everything around a detour. None if a module can't be read: it uses SIMD, or is
    far too slow."""
    from . import build, prove
    read = []
    for level in ("z", "plain"):
        try:
            wasm = build.compile_rust(INLINING.sub("", rust), level)
        except build.CompileError:
            wasm = build.compile_rust(rust, level)
        try:
            read.append(prove.needed(c_wasm, wasm, _library(level), tests))
        except ValueError:
            return None
    return _in_a_row(read[0]["needed"]), Counter(read[1]["origins"])


def needs(c: tuple[str, bytes]) -> tuple[float, float]:
    """How much source and compiled code a translation of this C, given as (source, module), needs at most."""
    return NEED[0] * quality.tokens(c[0]), NEED[1] * _runs(c[1]).total()


def _overlap(mine: Counter, other: Counter, line: tuple[float, float], need: float | None) -> float:
    if other.total() > LARGER * mine.total():
        return 0.0
    found = (mine & other).total() / max(1, min(mine.total(), other.total(), need or mine.total()))
    same = min(1.0, max(0.0, (found - line[0]) / (line[1] - line[0])))
    # A program over twice as large as one that it contains brings only 1 - same of new work, so it gets that part of a share.
    return same / max(1e-9, 1 - same) if need and mine.total() > LARGER * other.total() else same


def counts_against(mine: tuple, other: tuple, need: tuple = (None, None)) -> float:
    """How far `other` is the same work as `mine`: 0 for a stranger, 1 for a copy, more if `mine` is a much larger program around `other`.
    Each is (Rust, module, needed()). The source or the compiled code is enough. Without needed(), it is the rule of scoring versions 4 and 5, and
    without needs() of the C as well, that of version 3."""
    source = _overlap(_words(mine[0]), _words(other[0]), SOURCE, need[0])
    if len(mine) == 2:
        return max(source, _overlap(_built(*mine), _built(*other), COMPILED, need[1]))
    return max(source, *(_overlap(a, b, NEEDED, math.inf) for a, b in zip(mine[2], other[2])))
