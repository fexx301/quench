"""Source-level symbolic breaker tier.

Breakers see each target's Rust source. For every `if` condition that depends only on the input
bytes, the input length and literals, translate it into a Z3 formula over a symbolic input (a byte
array plus a length), solve for an input that takes the branch (and one that skips it), and graft the
solution onto ordinary seed inputs. Anything the translator can't model (loops, iterators, calls to
other functions, local variables) makes that condition be skipped, not guessed.

shortcut: arithmetic is modelled as 32-bit unsigned (signed comparisons and i64 are approximated);
a full WASM-level symbolic executor would remove that, at a much higher cost.
"""
from __future__ import annotations

import re

import z3

from . import judge

MAX_LEN = 512
TOKEN = re.compile(r"\s*(0x[0-9a-fA-F_]+|\d[\d_]*(?:u8|u16|u32|u64|usize|i8|i16|i32|i64|isize)?|b'(?:\\.|[^'])'|"
                   r"[A-Za-z_]\w*(?:::\w+)*|\.\.|&&|\|\||==|!=|<=|>=|<<|>>|[-+*/%^&|<>!()\[\].,])")


class Unsupported(Exception):
    pass


def _lit(tok: str) -> int:
    if tok.startswith("b'"):
        body = tok[2:-1]
        esc = {"\\n": 10, "\\t": 9, "\\r": 13, "\\0": 0, "\\\\": 92, "\\'": 39}
        return esc.get(body, ord(body[-1]) if body.startswith("\\") else ord(body))
    return int(re.sub(r"(u8|u16|u32|u64|usize|i8|i16|i32|i64|isize)$", "", tok).replace("_", ""), 0)


class _Parser:
    """Pratt parser from a Rust boolean expression to Z3, over input `arg` (Array BV32 -> BV8) and length L."""

    BIN = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 3, ">": 3, "<=": 3, ">=": 3, "|": 4, "^": 5, "&": 6,
           "<<": 7, ">>": 7, "+": 8, "-": 8, "*": 9, "/": 9, "%": 9}

    def __init__(self, text, arg, arr, length):
        self.toks = [t for t in TOKEN.findall(text)]
        if "".join(self.toks).replace(" ", "") != re.sub(r"\s+", "", text):
            raise Unsupported("untokenizable")
        self.i, self.arg, self.arr, self.L, self.bounds, self.indices = 0, arg, arr, length, [], []

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self, want=None):
        t = self.peek()
        if t is None or (want and t != want):
            raise Unsupported(f"expected {want}, got {t}")
        self.i += 1
        return t

    def parse(self):
        e = self.expr(0)
        if self.peek() is not None:
            raise Unsupported(f"trailing {self.peek()}")
        if not z3.is_bool(e):
            raise Unsupported("not a condition")
        return z3.And(e, *self.bounds) if self.bounds else e

    def expr(self, min_bp):
        lhs = self.unary()
        while True:
            op = self.peek()
            if op == "as":
                self.take()
                ty = self.take()
                lhs = self._as_int(lhs)
                lhs = lhs & 0xFF if ty in ("u8", "i8") else lhs & 0xFFFF if ty in ("u16", "i16") else lhs
                continue
            bp = self.BIN.get(op)
            if bp is None or bp <= min_bp:
                return lhs
            self.take()
            rhs = self.expr(bp)
            lhs = self._bin(op, lhs, rhs)

    def _as_int(self, e):
        if z3.is_bool(e):
            return z3.If(e, z3.BitVecVal(1, 32), z3.BitVecVal(0, 32))
        return e

    def _bin(self, op, a, b):
        if op in ("&&", "||"):
            if not (z3.is_bool(a) and z3.is_bool(b)):
                raise Unsupported("logic on ints")
            return z3.And(a, b) if op == "&&" else z3.Or(a, b)
        a, b = self._as_int(a), self._as_int(b)
        return {"==": lambda: a == b, "!=": lambda: a != b, "<": lambda: z3.ULT(a, b), ">": lambda: z3.UGT(a, b),
                "<=": lambda: z3.ULE(a, b), ">=": lambda: z3.UGE(a, b), "|": lambda: a | b, "^": lambda: a ^ b,
                "&": lambda: a & b, "<<": lambda: a << b, ">>": lambda: z3.LShR(a, b), "+": lambda: a + b,
                "-": lambda: a - b, "*": lambda: a * b, "/": lambda: z3.UDiv(a, b), "%": lambda: z3.URem(a, b)}[op]()

    def unary(self):
        t = self.peek()
        if t == "!":
            self.take()
            e = self.unary()
            return z3.Not(e) if z3.is_bool(e) else ~e
        if t == "-":
            self.take()
            return -self._as_int(self.unary())
        return self.postfix(self.primary())

    def postfix(self, e):
        while self.peek() == ".":
            self.take()
            m = self.take()
            self.take("(")
            if m == "len":
                self.take(")")
                if e is not self.arr:
                    raise Unsupported("len of non-input")
                e = self.L
            elif m in ("wrapping_add", "wrapping_sub", "wrapping_mul"):
                b = self.expr(0)
                self.take(")")
                e = self._bin({"wrapping_add": "+", "wrapping_sub": "-", "wrapping_mul": "*"}[m], e, b)
            else:
                raise Unsupported(f"method {m}")
        return e

    def primary(self):
        t = self.take()
        if t == "(":
            e = self.expr(0)
            self.take(")")
            return e
        if re.match(r"0x|\d|b'", t):
            return z3.BitVecVal(_lit(t), 32)
        if t in ("true", "false"):
            return z3.BoolVal(t == "true")
        if t == self.arg:
            if self.peek() == "[":
                self.take("[")
                idx = self._as_int(self.expr(0))
                if self.peek() == "..":
                    raise Unsupported("slice")
                self.take("]")
                self.bounds.append(z3.ULT(idx, self.L))
                self.indices.append(idx)
                return z3.ZeroExt(24, z3.Select(self.arr, idx))
            return self.arr
        m = re.match(r"(u16|u32)::from_(le|be)_bytes$", t)
        if m:
            self.take("(")
            self.take("[")
            parts = [self._as_int(self.expr(0))]
            while self.peek() == ",":
                self.take()
                parts.append(self._as_int(self.expr(0)))
            self.take("]")
            self.take(")")
            if m.group(2) == "be":
                parts = parts[::-1]
            v = z3.BitVecVal(0, 32)
            for k, p in enumerate(parts):
                v = v | ((p & 0xFF) << (8 * k))
            return v
        raise Unsupported(f"name {t}")


def _vars(e):
    seen, stack, out = set(), [e], []
    while stack:
        x = stack.pop()
        if x.get_id() in seen:
            continue
        seen.add(x.get_id())
        if z3.is_const(x) and x.decl().kind() == z3.Z3_OP_UNINTERPRETED:
            out.append(x)
        stack.extend(x.children())
    return out


def conditions(src: str) -> list[str]:
    """The condition text of each single-line `if` in the source."""
    out = []
    for m in re.finditer(r"\bif\s+(?!let\b)(.+?)\s*\{", src):
        out.append(m.group(1))
    return out


def candidates(src: str, bases: list[tuple[bytes, int]], per_cond: int = 3) -> list[tuple[bytes, int]]:
    m = re.search(r"pub fn target\s*\(\s*(?:mut\s+)?(\w+)", src)
    if not m:
        return []
    arg = m.group(1)
    out: list[tuple[bytes, int]] = []
    for cond in conditions(src):
        arr = z3.Array("in", z3.BitVecSort(32), z3.BitVecSort(8))
        L = z3.BitVec("len", 32)
        try:
            parser = _Parser(cond, arg, arr, L)
            phi = parser.parse()
        except (Unsupported, z3.Z3Exception, KeyError, ValueError):
            continue
        uses_len = "len" in {str(v) for v in _vars(phi)}
        for want in (phi, z3.Not(phi)):
            for base, cap in bases[:per_cond]:
                s = z3.Solver()
                s.set("timeout", 500)
                s.add(want, z3.ULE(L, MAX_LEN))
                if not uses_len or s.check(L == len(base)) == z3.sat:
                    s.add(L == len(base))  # stay at the seed's length when the condition allows it
                if s.check() != z3.sat:
                    continue
                mdl = s.model()
                n = mdl.eval(L, model_completion=True).as_long() if uses_len else len(base)
                b = bytearray(base[:n].ljust(n, b"\0"))
                for idx in parser.indices:  # set only the bytes the condition reads
                    k = mdl.eval(idx, model_completion=True).as_long()
                    if k < n:
                        b[k] = mdl.eval(z3.Select(arr, idx), model_completion=True).as_long()
                out.append((bytes(b), cap))
    return out


def find(c_wasm: bytes, rust_wasm: bytes, src: str, bases: list[tuple[bytes, int]]) -> tuple[bytes, int] | None:
    for data, cap in candidates(src, bases):
        if judge.check_witness(c_wasm, rust_wasm, data, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            return data, cap
    return None
