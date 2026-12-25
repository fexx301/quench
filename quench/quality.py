"""How good is Rust that already passed? Two counts, no opinion, the same on every validator.

speed: compute used on the hidden tests, against the C's. size: source tokens or compiled code, whichever is worse, against the C's.
A few tokens of macro can unfold into a megabyte, which nobody reads and a prover chokes on.
Each is capped at 1 once the Rust is good enough, so nobody gains from shaving tokens or checks past that point.
"""
from __future__ import annotations

import re

FLOOR = 0.4        # a correct translation always keeps this much of its slot
SPEED = 0.3        # the rest is earned, half for speed and half for size
SIZE = 0.3
FUEL_ALLOWANCE = 1.0   # full marks up to this many times the C's compute
TOKEN_ALLOWANCE = 1.5  # full marks up to this many times the C's tokens
CODE_ALLOWANCE = 4096, 3   # and up to these bytes, for what every Rust module carries, plus this many times the C's compiled size

LITERAL = re.compile(r"""
    (?P<raw>\b[bc]?r(?P<hash>\#*)"[\s\S]*?"(?P=hash)) | (?P<text>(?:\b[bcLuU])?"(?:\\[\s\S]|[^"\\])*")
  | (?P<char>(?:\b[bLuU])?'(?:\\(?:x[0-9a-fA-F]+|u\{[^}]*\}|[0-7]{1,3}|[\s\S])|[^'\\\n])') | (?P<life>'[A-Za-z_]\w*)
  | (?P<number>\b\d\w*(?:\.\d\w*)?) | (?P<word>(?:r\#)?[^\W\d]\w*) | (?P<line>//[^\n]*) | (?P<block>/\*) | (?P<other>\S)
""", re.X)


def tokens(src: str) -> int:
    """Size of C or Rust source. Comments, spacing and ordinary names cost nothing extra, so documenting code is
    free. Literals and very long names count by length, so a program cannot hide inside one."""
    at = total = 0
    while m := LITERAL.search(src, at):
        at, kind = m.end(), m.lastgroup
        if kind == "block":  # Rust nests these
            depth = 1
            while depth and (edge := re.compile(r"/\*|\*/").search(src, at)):
                depth += 1 if edge[0] == "/*" else -1
                at = edge.end()
            if depth:
                break
        elif kind != "line":
            total += -(-len(m[0]) // (4 if kind in ("raw", "text", "number") else 32))
    return total


def score(fuel_c: int, fuel_rust: int, c_src: str, rust: str, code_c: int | None = None, code_rust: int | None = None) -> dict:
    """Share of an equal slot that a surviving translation is paid, with its two parts. Never above 1. `code_*` are compiled bytes."""
    speed = min(1.0, FUEL_ALLOWANCE * fuel_c / max(1, fuel_rust))
    size = min(1.0, TOKEN_ALLOWANCE * tokens(c_src) / max(1, tokens(rust)))
    if code_c is not None and code_rust is not None:
        size = min(size, (CODE_ALLOWANCE[0] + CODE_ALLOWANCE[1] * code_c) / max(1, code_rust))
    return dict(speed=round(speed, 4), size=round(size, 4), quality=round(FLOOR + SPEED * speed + SIZE * size, 4))
