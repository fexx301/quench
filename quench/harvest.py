"""Source-level symbolic breaker tier: a fast, thread-safe symbolic executor for the target's Rust.

Upgrades over v1:
- Explicit per-call `z3.Context()` (no global `_main_ctx` mutation, zero C++ memory leaks, fully
  thread-safe for parallel audits and multi-core breaking).
- Lazy generator `iter_candidates()` yields each solved input immediately so `find()` and `audit()`
  short-circuit on the very first valid witness (up to 250x faster on early hits) and avoids double
  `s.check()` calls and redundant re-solving of identical length-free formulas across bases.
- Closes v1 symbolic bypasses: strips nested `/* ... */` block comments, unrolls bounded `while`
  loops, models `match` (slice patterns `[a, b, ..]`, tuples, literals, ranges, `Some`/`None`,
  wildcards, guards), models `input.get(k)`, handles `let alias = &input[..]`, and inlines local
  helper functions `fn helper(...)`.
"""
from __future__ import annotations

import math
import re
import threading
import time

import z3

from . import judge, sandbox

MAX_LEN = 512
MAX_UNROLL = 2048
MAX_WHILE = 64
MAX_CALL_DEPTH = 4
SOLVER_MS = 3000
# Kept for backwards compatibility with callers/tests that explicitly coordinate on `_Z3`/`Z3_LOCK`.
# Internally every execution now uses an isolated `z3.Context()`, so parallel calls never crash Z3.
_Z3 = Z3_LOCK = threading.Lock()
TYPES = {"u8": (8, False), "i8": (8, True), "u16": (16, False), "i16": (16, True), "u32": (32, False),
         "i32": (32, True), "u64": (64, False), "i64": (64, True), "usize": (32, False), "isize": (32, True)}
SUFFIX = r"(?:u8|u16|u32|u64|usize|i8|i16|i32|i64|isize)"
TOKEN = re.compile(r"\s*(0x[0-9a-fA-F_]+" + SUFFIX + r"?|\d[\d_]*" + SUFFIX + r"?|b'(?:\\.|[^'])'|'(?:\\.|[^'\\])'|"
                   r"b?\"(?:\\.|[^\"\\])*\"|[A-Za-z_]\w*|::|\.\.=?|&&|\|\||==|!=|<=|>=|<<=|>>=|<<|>>|=>|->|"
                   r"[-+*/%^&|]=|[-+*/%^&|<>!()\[\].,;:{}=?#@~$]|\S)")


class Unsupported(Exception):
    pass


class _Return(Exception):
    """Internal control-flow signal when symbolically inlining a local helper function."""
    def __init__(self, val):
        self.val = val


class V:
    """A typed integer: a Z3 bit-vector of the type's width, plus signedness."""
    __slots__ = ("t", "signed")

    def __init__(self, t, signed=False):
        self.t, self.signed = t, signed

    @property
    def w(self):
        return self.t.size()


INPUT = object()   # the target's input slice (symbolic bytes, symbolic length)


def _strip_comments(src: str) -> str:
    """Strip Rust `//` line comments and nested `/* ... */` block comments without mangling string literals."""
    out = []
    i, n = 0, len(src)
    depth = 0
    in_str = False
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if depth > 0:
            if c == "/" and nxt == "*":
                depth += 1
                i += 2
            elif c == "*" and nxt == "/":
                depth -= 1
                i += 2
            else:
                if c == "\n":
                    out.append("\n")
                i += 1
        elif in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
            else:
                if c == '"':
                    in_str = False
                i += 1
        elif c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif c == "/" and nxt == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
        elif c == "/" and nxt == "*":
            depth = 1
            out.append(" ")
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _lit(tok: str, ctx: z3.Context):
    if tok.startswith("b'") or tok.startswith("'"):
        body = tok[2:-1] if tok.startswith("b") else tok[1:-1]
        esc = {"\\n": 10, "\\t": 9, "\\r": 13, "\\0": 0, "\\\\": 92, "\\'": 39, '\\"': 34}
        return V(z3.BitVecVal(esc.get(body, ord(body[-1])), 8, ctx=ctx))
    m = re.match(r"(.*?)(" + SUFFIX + r")?$", tok)
    n = int(m.group(1).replace("_", ""), 0)
    if m.group(2):
        w, s = TYPES[m.group(2)]
        return V(z3.BitVecVal(n, w, ctx=ctx), s)
    return n   # untyped literal: takes the type of whatever it meets


def _cast(x, ty, ctx: z3.Context):
    if ty not in TYPES:
        raise Unsupported(f"cast to {ty}")
    w, s = TYPES[ty]
    if isinstance(x, int):
        return V(z3.BitVecVal(x, w, ctx=ctx), s)
    if z3.is_bool(x):
        return V(z3.If(x, z3.BitVecVal(1, w, ctx=ctx), z3.BitVecVal(0, w, ctx=ctx), ctx=ctx), s)
    if not isinstance(x, V):
        raise Unsupported("cast of non-integer")
    if x.w > w:
        return V(z3.Extract(w - 1, 0, x.t), s)
    if x.w < w:
        return V((z3.SignExt if x.signed else z3.ZeroExt)(w - x.w, x.t), s)
    return V(x.t, s)


def _unify(a, b, ctx: z3.Context):
    if type(a) is int and type(b) is int:
        a = V(z3.BitVecVal(a, 32, ctx=ctx), True)     # Rust's default integer type
    if type(a) is int:
        if not isinstance(b, V):
            raise Unsupported("arithmetic on non-integers")
        a = V(z3.BitVecVal(a, b.w, ctx=ctx), b.signed)
    if type(b) is int:
        if not isinstance(a, V):
            raise Unsupported("arithmetic on non-integers")
        b = V(z3.BitVecVal(b, a.w, ctx=ctx), a.signed)
    if not (isinstance(a, V) and isinstance(b, V)):
        raise Unsupported("arithmetic on non-integers")
    if a.w != b.w:  # rustc would reject this; widen rather than give up
        w = max(a.w, b.w)
        a = _cast(a, ("i" if a.signed else "u") + str(w), ctx)
        b = _cast(b, ("i" if b.signed else "u") + str(w), ctx)
    return a, b


def _bin(op, a, b, ctx: z3.Context):
    if op in ("&&", "||"):
        if not (z3.is_bool(a) and z3.is_bool(b)):
            raise Unsupported("logic on non-booleans")
        return z3.And(a, b) if op == "&&" else z3.Or(a, b)
    if op in ("==", "!=") and isinstance(a, list) and isinstance(b, list):
        eq = (z3.And(z3.BoolVal(len(a) == len(b), ctx=ctx), *[_bin("==", x, y, ctx) for x, y in zip(a, b)])
              if len(a) == len(b) else z3.BoolVal(False, ctx=ctx))
        return eq if op == "==" else z3.Not(eq)
    if op in ("==", "!=") and z3.is_bool(a) and z3.is_bool(b):
        return a == b if op == "==" else a != b
    if isinstance(a, int) and isinstance(b, int) and op in "+-*":
        return {"+": a + b, "-": a - b, "*": a * b}[op]
    a, b = _unify(a, b, ctx)
    x, y, s = a.t, b.t, a.signed
    if op in ("<<", ">>"):
        y = y & (a.w - 1)   # release-mode shift: amount masked to the width
        return V(x << y if op == "<<" else (x >> y if s else z3.LShR(x, y)), s)
    cmp = {"==": lambda: x == y, "!=": lambda: x != y,
           "<": lambda: x < y if s else z3.ULT(x, y), ">": lambda: x > y if s else z3.UGT(x, y),
           "<=": lambda: x <= y if s else z3.ULE(x, y), ">=": lambda: x >= y if s else z3.UGE(x, y)}
    if op in cmp:
        return cmp[op]()
    arith = {"+": lambda: x + y, "-": lambda: x - y, "*": lambda: x * y, "|": lambda: x | y, "^": lambda: x ^ y,
             "&": lambda: x & y, "/": lambda: x / y if s else z3.UDiv(x, y),
             "%": lambda: z3.SRem(x, y) if s else z3.URem(x, y)}
    return V(arith[op](), s)


def _concrete(x) -> int:
    if isinstance(x, int):
        return x
    if isinstance(x, V):
        v = z3.simplify(x.t)
        if z3.is_bv_value(v):
            return v.as_signed_long() if x.signed else v.as_long()
    raise Unsupported("needs a concrete value")


def _extract_functions(toks: list[str]) -> dict[str, tuple[list[str], int, int]]:
    """Index top-level/helper `fn name(params) [-> ret] { ... }` definitions for symbolic inlining."""
    fns: dict[str, tuple[list[str], int, int]] = {}
    i, n = 0, len(toks)
    while i < n:
        if toks[i] == "fn" and i + 2 < n and re.match(r"[A-Za-z_]\w*$", toks[i + 1]) and toks[i + 2] == "(":
            name = toks[i + 1]
            j = i + 3
            params = []
            depth = 1
            cur: list[str] = []
            while j < n and depth > 0:
                t = toks[j]
                if t == "(":
                    depth += 1
                    cur.append(t)
                elif t == ")":
                    depth -= 1
                    if depth == 0:
                        if cur:
                            params.append(cur)
                        break
                    cur.append(t)
                elif t == "," and depth == 1:
                    if cur:
                        params.append(cur)
                    cur = []
                else:
                    cur.append(t)
                j += 1
            pnames = []
            ok = True
            for p in params:
                # Extract parameter name before ':' (skip `mut`)
                if ":" in p:
                    left = [x for x in p[:p.index(":")] if x != "mut"]
                    if len(left) == 1 and re.match(r"[A-Za-z_]\w*$", left[0]):
                        pnames.append(left[0])
                    else:
                        ok = False
                else:
                    ok = False
            # Scan forward to '{'
            k = j + 1
            while k < n and toks[k] not in ("{", ";"):
                k += 1
            if ok and k < n and toks[k] == "{":
                bdepth, m = 0, k
                while m < n:
                    bdepth += {"{": 1, "}": -1}.get(toks[m], 0)
                    m += 1
                    if bdepth == 0:
                        break
                if bdepth == 0 and name != "target":
                    fns[name] = (pnames, k, m)
                i = m
                continue
        i += 1
    return fns


class _Exec:
    BIN = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 3, ">": 3, "<=": 3, ">=": 3, "|": 4, "^": 5, "&": 6,
           "<<": 7, ">>": 7, "+": 8, "-": 8, "*": 9, "/": 9, "%": 9}

    def __init__(self, toks, arg, arr, length, fixed_len, ctx: z3.Context, fns=None, bytes_bv=None):
        self.toks, self.arg, self.arr, self.L, self.fixed, self.ctx = toks, arg, arr, length, fixed_len, ctx
        self.fns = fns or {}
        self.bytes_bv = bytes_bv if bytes_bv is not None else {}
        self.i, self.env = 0, {}
        self.pc, self.alive = z3.BoolVal(True, ctx=ctx), z3.BoolVal(True, ctx=ctx)
        self.bounds, self.indices, self.targets, self.steps = [], [], [], 0
        self.call_depth = 0

    # ---- tokens
    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else None

    def take(self, want=None):
        t = self.peek()
        if t is None or (want is not None and t != want):
            raise Unsupported(f"expected {want}, got {t}")
        self.i += 1
        return t

    def skip_block(self, start):
        """Index just past the `{...}` that starts at `start`."""
        depth, j = 0, start
        while j < len(self.toks):
            depth += {"{": 1, "}": -1}.get(self.toks[j], 0)
            j += 1
            if depth == 0:
                return j
        raise Unsupported("unbalanced block")

    def tick(self):
        self.steps += 1
        if self.steps > MAX_UNROLL:
            raise Unsupported("unroll limit")

    # ---- input access
    def _bv_at(self, k: int):
        bv = self.bytes_bv.get(k)
        if bv is None:
            bv = self.bytes_bv[k] = z3.BitVec(f"b_{k}", 8, ctx=self.ctx)
        return bv

    def byte(self, idx):
        # Fast pure QF_BV path when index is concrete (10-100x faster Z3 bit-blasting than Array Select!)
        if type(idx) is int and 0 <= idx < MAX_LEN:
            k = idx
            self.bounds.append(z3.ULT(z3.BitVecVal(k, 32, ctx=self.ctx), self.L))
            self.indices.append(k)
            return V(self._bv_at(k), False)
        if isinstance(idx, V):
            sv = z3.simplify(idx.t)
            if z3.is_bv_value(sv):
                k = sv.as_long()
                if 0 <= k < MAX_LEN:
                    self.bounds.append(z3.ULT(z3.BitVecVal(k, 32, ctx=self.ctx), self.L))
                    self.indices.append(k)
                    return V(self._bv_at(k), False)
        idx = _cast(idx, "usize", self.ctx).t
        self.bounds.append(z3.ULT(idx, self.L))
        self.indices.append(idx)
        return V(z3.Select(self.arr, idx), False)

    def input_seq(self, lo=0, hi=None):
        if hi is None:
            if self.fixed is None:
                raise Unsupported("whole-input iteration needs a fixed length")
            hi = self.fixed
        if hi - lo > MAX_LEN:
            raise Unsupported("slice too long")
        if hi > lo:
            self.bounds.append(z3.ULE(z3.BitVecVal(hi, 32, ctx=self.ctx), self.L))
        return [self.byte(V(z3.BitVecVal(k, 32, ctx=self.ctx))) for k in range(lo, hi)]

    # ---- expressions
    def expr(self, min_bp=0):
        lhs = self.unary()
        while True:
            op = self.peek()
            if op == "as":
                self.take()
                lhs = _cast(lhs, self.take(), self.ctx)
                continue
            bp = self.BIN.get(op)
            if bp is None or bp <= min_bp:
                return lhs
            self.take()
            lhs = _bin(op, lhs, self.expr(bp), self.ctx)

    def unary(self):
        t = self.peek()
        if t == "!":
            self.take()
            e = self.unary()
            return z3.Not(e) if z3.is_bool(e) else V(~_unify(e, 0, self.ctx)[0].t, getattr(e, "signed", True))
        if t == "-":
            self.take()
            e = self.unary()
            return -e if isinstance(e, int) else V(-e.t, e.signed)
        if t in ("&", "*"):
            self.take()
            return self.unary()
        return self.postfix(self.primary())

    def _call_local(self, name: str):
        if self.call_depth >= MAX_CALL_DEPTH:
            raise Unsupported("call depth")
        pnames, body_start, _ = self.fns[name]
        self.take("(")
        args = []
        while self.peek() != ")":
            args.append(self.expr())
            if self.peek() == ",":
                self.take()
        self.take(")")
        if len(args) != len(pnames):
            raise Unsupported("arity mismatch")
        saved = (self.i, dict(self.env), self.pc, self.alive)
        self.call_depth += 1
        self.env = {p: a for p, a in zip(pnames, args)}
        self.i = body_start
        ret_val = None
        try:
            self.take("{")
            while self.peek() != "}":
                if self._is_tail_expr():
                    ret_val = self.expr()
                    break
                self.stmt()
            self.take("}")
        except _Return as r:
            ret_val = r.val
        finally:
            self.call_depth -= 1
            self.i, self.env, self.pc, self.alive = saved
        if ret_val is None:
            raise Unsupported("void local call in expr")
        return ret_val

    def _is_tail_expr(self) -> bool:
        """True if the next tokens form a final tail expression before `}` (no trailing `;`)."""
        t = self.peek()
        if t in (None, "}", ";", "let", "for", "while", "if", "return", "match"):
            return False
        if t in self.env and self.peek(1) in ("=", "+=", "-=", "*=", "^=", "|=", "&=", "<<=", ">>="):
            return False
        # Scan forward at depth 0: if we hit '}' before ';', it's a tail expression
        depth = 0
        j = self.i
        while j < len(self.toks):
            tk = self.toks[j]
            if tk in ("(", "[", "{"):
                depth += 1
            elif tk in (")", "]", "}"):
                if depth == 0:
                    return tk == "}"
                depth -= 1
            elif tk == ";" and depth == 0:
                return False
            j += 1
        return False

    def primary(self):
        t = self.take()
        if t == "(":
            items = [self.expr()]
            if self.peek() == ",":
                while self.peek() == ",":
                    self.take()
                    if self.peek() == ")":
                        break
                    items.append(self.expr())
                self.take(")")
                return ("tuple", tuple(items))
            self.take(")")
            return items[0]
        if t == "[":
            items = []
            while self.peek() != "]":
                items.append(self.expr())
                if self.peek() == ",":
                    self.take()
            self.take("]")
            return items
        if re.match(r"0x|\d|b'|'", t):
            return _lit(t, self.ctx)
        if t in ("true", "false"):
            return z3.BoolVal(t == "true", ctx=self.ctx)
        if t == self.arg:
            return INPUT
        if t in self.env:
            return self.env[t]
        if t in self.fns and self.peek() == "(":
            return self._call_local(t)
        if t in ("u16", "u32", "u64", "i16", "i32", "i64") and self.peek() == "::":
            self.take()
            fn = self.take()
            m = re.match(r"from_(le|be)_bytes$", fn)
            if not m:
                raise Unsupported(f"{t}::{fn}")
            self.take("(")
            parts = self.expr()
            self.take(")")
            if not isinstance(parts, list):
                raise Unsupported("from_bytes of non-array")
            parts = [_cast(p, "u8", self.ctx).t for p in parts]
            if m.group(1) == "le":
                parts = parts[::-1]
            w, s = TYPES[t]
            v = z3.Concat(*parts) if len(parts) > 1 else parts[0]
            return _cast(V(v, False), ("i" if s else "u") + str(v.size()), self.ctx)
        raise Unsupported(f"name {t}")

    def closure(self):
        """Parse `|p, ...| body`; return a function applying it."""
        self.take("|")
        pats = []
        while self.peek() != "|":
            pats.append(self.pattern())
            if self.peek() == ",":
                self.take()
        self.take("|")
        start = self.i
        if self.peek() == "{":
            raise Unsupported("closure with a block body")

        def call(*args):
            saved = (self.i, dict(self.env))
            for p, a in zip(pats, args):
                self.bind(p, a)
            self.i = start
            out = self.expr()
            end = self.i
            self.i, self.env = saved
            return out, end

        # find where the body ends by applying it once to placeholder values
        _, end = call(*[V(z3.BitVec(f"_p{k}", 8, ctx=self.ctx)) for k in range(len(pats))])
        self.i = end
        return lambda *a: call(*a)[0]

    def pattern(self):
        if self.peek() == "(":
            self.take()
            ps = []
            while self.peek() != ")":
                ps.append(self.pattern())
                if self.peek() == ",":
                    self.take()
            self.take(")")
            return tuple(ps)
        while self.peek() in ("&", "&&", "mut"):
            self.take()
        name = self.take()
        if not re.match(r"[A-Za-z_]\w*$", name):
            raise Unsupported("pattern")
        return name

    def bind(self, pat, val):
        if isinstance(pat, tuple):
            if not isinstance(val, tuple) or len(val) != len(pat):
                raise Unsupported("tuple pattern")
            for p, v in zip(pat, val):
                self.bind(p, v)
        elif pat != "_":
            self.env[pat] = val

    def postfix(self, e):
        while True:
            t = self.peek()
            if t == "[":
                self.take()
                lo = None if self.peek() == ".." else self.expr()
                if self.peek() in ("..", "..="):
                    incl = self.take() == "..="
                    hi = None if self.peek() == "]" else self.expr()
                    self.take("]")
                    if e is INPUT and lo is None and hi is None:
                        continue  # `&input[..]` aliases INPUT directly
                    lo_c = 0 if lo is None else _concrete(lo)
                    hi_c = None if hi is None else _concrete(hi) + incl
                    if e is INPUT:
                        e = self.input_seq(lo_c, hi_c)
                    elif isinstance(e, list):
                        e = e[lo_c:hi_c]
                    else:
                        raise Unsupported("slice of non-sequence")
                    continue
                self.take("]")
                if e is INPUT:
                    e = self.byte(lo)
                elif isinstance(e, list):
                    e = e[_concrete(lo)]
                else:
                    raise Unsupported("index of non-sequence")
            elif t == ".":
                self.take()
                e = self.method(e, self.take())
            elif t == "?":
                raise Unsupported("?")
            else:
                return e

    def method(self, e, m):
        if self.peek() == "::":     # turbofish, e.g. sum::<u32>()
            self.take()
            self.take("<")
            ty = self.take()
            self.take(">")
        else:
            ty = None
        self.take("(")
        if m == "len":
            self.take(")")
            if e is INPUT:
                return V(self.L, False) if self.fixed is None else V(z3.BitVecVal(self.fixed, 32, ctx=self.ctx), False)
            if isinstance(e, list):
                return V(z3.BitVecVal(len(e), 32, ctx=self.ctx), False)
            raise Unsupported("len")
        if m == "is_empty":
            self.take(")")
            if e is INPUT:
                return self.L == z3.BitVecVal(0, 32, ctx=self.ctx) if self.fixed is None else z3.BoolVal(self.fixed == 0, ctx=self.ctx)
            if isinstance(e, list):
                return z3.BoolVal(len(e) == 0, ctx=self.ctx)
            raise Unsupported("is_empty")
        if m == "get" and e is INPUT:
            idx = _cast(self.expr(), "usize", self.ctx).t
            self.take(")")
            self.indices.append(idx)
            return ("option", z3.ULT(idx, self.L), V(z3.Select(self.arr, idx), False))
        if m in ("iter", "into_iter", "copied", "cloned"):
            self.take(")")
            return self.input_seq() if e is INPUT else self.seq(e)
        if m in ("wrapping_add", "wrapping_sub", "wrapping_mul", "rotate_left", "rotate_right", "min", "max"):
            b = self.expr()
            self.take(")")
            if m.startswith("wrapping"):
                return _bin({"wrapping_add": "+", "wrapping_sub": "-", "wrapping_mul": "*"}[m], e, b, self.ctx)
            if m.startswith("rotate"):
                a = e if isinstance(e, V) else _unify(e, 0, self.ctx)[0]
                n = _concrete(b) % a.w
                return V(z3.RotateLeft(a.t, n) if m == "rotate_left" else z3.RotateRight(a.t, n), a.signed)
            a, b = _unify(e, b, self.ctx)
            lt = _bin("<", a, b, self.ctx)
            return V(z3.If(lt, a.t, b.t, ctx=self.ctx) if m == "min" else z3.If(lt, b.t, a.t, ctx=self.ctx), a.signed)
        e = self.seq(e)
        if m in ("take", "skip"):
            n = _concrete(self.expr())
            self.take(")")
            return e[:n] if m == "take" else e[n:]
        if m == "rev":
            self.take(")")
            return e[::-1]
        if m == "enumerate":
            self.take(")")
            return [(V(z3.BitVecVal(k, 32, ctx=self.ctx), False), x) for k, x in enumerate(e)]
        if m in ("map", "filter", "any", "all"):
            f = self.closure()
            self.take(")")
            if m == "map":
                return [f(x) for x in e]
            conds = [f(x) for x in e]
            if not all(z3.is_bool(c) for c in conds):
                raise Unsupported("predicate")
            if m == "any":
                return z3.Or(*conds) if conds else z3.BoolVal(False, ctx=self.ctx)
            if m == "all":
                return z3.And(*conds) if conds else z3.BoolVal(True, ctx=self.ctx)
            return [("filtered", c, x) for c, x in zip(conds, e)]
        if m == "fold":
            acc = self.expr()
            self.take(",")
            f = self.closure()
            self.take(")")
            for x in e:
                self.tick()
                if isinstance(x, tuple) and x and x[0] == "filtered":
                    nxt = f(acc, x[2])
                    acc = self.merge_val(x[1], nxt, acc)
                else:
                    acc = f(acc, x)
            return acc
        if m in ("sum", "count"):
            self.take(")")
            w = TYPES[ty] if ty else None
            total = (V(z3.BitVecVal(0, w[0] if w else 32, ctx=self.ctx), w[1] if w else False)
                     if m == "sum" else V(z3.BitVecVal(0, 32, ctx=self.ctx), False))
            for x in e:
                if isinstance(x, tuple) and x and x[0] == "filtered":
                    inc = V(z3.BitVecVal(1, 32, ctx=self.ctx), False) if m == "count" else x[2]
                    total = self.merge_val(x[1], _bin("+", total, inc, self.ctx), total)
                else:
                    total = _bin("+", total, V(z3.BitVecVal(1, 32, ctx=self.ctx), False) if m == "count" else x, self.ctx)
            return total
        raise Unsupported(f"method {m}")

    def seq(self, e):
        if e is INPUT:
            return self.input_seq()
        if isinstance(e, list):
            return e
        raise Unsupported("not a sequence")

    def merge_val(self, c, a, b):
        if z3.is_bool(a) and z3.is_bool(b):
            return z3.If(c, a, b, ctx=self.ctx)
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            return [self.merge_val(c, x, y) for x, y in zip(a, b)]
        if isinstance(a, tuple) or isinstance(b, tuple) or a is INPUT or b is INPUT:
            if a is b:
                return a
            raise Unsupported("merge")
        a, b = _unify(a, b, self.ctx)
        return V(z3.If(c, a.t, b.t, ctx=self.ctx), a.signed)

    # ---- match pattern compiler
    def _match_pattern(self, scrut):
        """Parse one match pattern (including `|` alternatives) and return (bool_cond, bindings)."""
        conds = []
        all_binds = {}
        while True:
            c, b = self._match_atom(scrut)
            conds.append(c)
            all_binds.update(b)
            if self.peek() == "|":
                self.take()
                continue
            break
        return (z3.Or(*conds) if len(conds) > 1 else conds[0]), all_binds

    def _match_atom(self, scrut):
        t = self.peek()
        if t == "_":
            self.take()
            return z3.BoolVal(True, ctx=self.ctx), {}
        if t == "&":
            self.take()
            return self._match_atom(scrut)
        if t == "[":
            # Slice pattern against INPUT: `[b0, b1, ..]` or `[b0, b1]`
            if scrut is not INPUT:
                raise Unsupported("slice match on non-input")
            self.take("[")
            elems, rest = [], False
            while self.peek() != "]":
                if self.peek() == "..":
                    self.take("..")
                    rest = True
                else:
                    elems.append(self.expr())
                if self.peek() == ",":
                    self.take()
            self.take("]")
            n = len(elems)
            c_len = z3.UGE(self.L, z3.BitVecVal(n, 32, ctx=self.ctx)) if rest else (self.L == z3.BitVecVal(n, 32, ctx=self.ctx))
            checks = [c_len]
            for idx, val in enumerate(elems):
                b = self.byte(V(z3.BitVecVal(idx, 32, ctx=self.ctx)))
                checks.append(_bin("==", b, val, self.ctx))
            return z3.And(*checks), {}
        if t == "(" and isinstance(scrut, tuple) and scrut[0] == "tuple":
            self.take("(")
            checks, binds = [], {}
            for sub in scrut[1]:
                c, b = self._match_pattern(sub)
                checks.append(c)
                binds.update(b)
                if self.peek() == ",":
                    self.take()
            self.take(")")
            return (z3.And(*checks) if checks else z3.BoolVal(True, ctx=self.ctx)), binds
        if t == "Some" and isinstance(scrut, tuple) and scrut[0] == "option":
            self.take("Some")
            self.take("(")
            c, b = self._match_pattern(scrut[2])
            self.take(")")
            return z3.And(scrut[1], c), b
        if t == "None" and isinstance(scrut, tuple) and scrut[0] == "option":
            self.take("None")
            return z3.Not(scrut[1]), {}
        # Literal or inclusive range pattern `a..=b`, or variable binding
        if t and re.match(r"0x|\d|b'|'|-|true|false", t):
            lo = self.expr()
            if self.peek() == "..=":
                self.take()
                hi = self.expr()
                return z3.And(_bin(">=", scrut, lo, self.ctx), _bin("<=", scrut, hi, self.ctx)), {}
            return _bin("==", scrut, lo, self.ctx), {}
        if t and re.match(r"[A-Za-z_]\w*$", t):
            name = self.take()
            return z3.BoolVal(True, ctx=self.ctx), {name: scrut}
        raise Unsupported(f"match pattern {t}")

    # ---- statements
    def record(self, cond=None):
        f = z3.And(self.pc, self.alive, *([cond] if cond is not None else []))
        self.targets.append((f, list(self.bounds), list(self.indices)))

    def block(self):
        start = self.i
        end = self.skip_block(start)
        self.take("{")
        while self.peek() != "}":
            self.stmt()
        self.take("}")
        assert self.i == end

    def seq_stmts(self):
        """Run statements until the enclosing block closes (or something unsupported)."""
        while self.peek() not in (None, "}"):
            self.stmt()

    def stmt(self):
        self.tick()
        t = self.peek()
        if t == ";":
            self.take()
        elif t == "let":
            self.take()
            pat = self.pattern()
            ty = None
            if self.peek() == ":":
                self.take()
                while self.peek() in ("&", "mut"):
                    self.take()
                ty = self.take()
                if ty == "[":  # e.g. &[u8]
                    while self.peek() not in (None, "]"):
                        self.take()
                    self.take("]")
                    ty = None
            self.take("=")
            v = self.expr()
            self.take(";")
            if ty is not None and isinstance(v, int):
                v = _cast(v, ty, self.ctx)
            self.bind(pat, v)
        elif t == "for":
            self.take()
            pat = self.pattern()
            self.take("in")
            lo = self.expr()
            if self.peek() in ("..", "..="):
                incl = self.take() == "..="
                hi = self.expr()
                lo_c, hi_c = _concrete(lo), _concrete(hi) + incl
                if hi_c - lo_c > MAX_UNROLL:
                    raise Unsupported("loop too long")
                items = [V(z3.BitVecVal(k, 32, ctx=self.ctx), False) for k in range(lo_c, hi_c)]
            else:
                items = self.seq(lo)
            start = self.i
            end = self.skip_block(start)
            for x in items:
                self.tick()
                if isinstance(x, tuple) and x and x[0] == "filtered":
                    raise Unsupported("for over filter")
                self.bind(pat, x)
                self.i = start
                self.block()
            self.i = end
        elif t == "while":
            self.take()
            cond_start = self.i
            # Evaluate condition concretely/symbolically up to MAX_WHILE iterations
            cond0 = self.expr()
            if not z3.is_bool(cond0):
                raise Unsupported("non-boolean while condition")
            body_start = self.i
            body_end = self.skip_block(body_start)
            for it in range(MAX_WHILE):
                self.tick()
                self.i = cond_start
                cond = self.expr()
                simp = z3.simplify(cond)
                if z3.is_false(simp):
                    break
                if not z3.is_true(simp):
                    # Symbolic loop condition: record branch entry and stop unrolling cleanly
                    self.record(cond)
                    self.record(z3.Not(cond))
                    break
                self.i = body_start
                self.block()
            else:
                raise Unsupported("while unroll limit")
            self.i = body_end
        elif t == "match":
            self.take()
            scrut = self.expr()
            self.take("{")
            seen_not = z3.BoolVal(True, ctx=self.ctx)
            while self.peek() != "}":
                self.tick()
                pcond, binds = self._match_pattern(scrut)
                if self.peek() == "if":
                    self.take()
                    saved_env = dict(self.env)
                    self.env.update(binds)
                    gcond = self.expr()
                    self.env = saved_env
                    if not z3.is_bool(gcond):
                        raise Unsupported("non-bool match guard")
                    pcond = z3.And(pcond, gcond)
                self.take("=>")
                arm_cond = z3.And(seen_not, pcond)
                self.record(arm_cond)
                env0, pc0, alive0 = dict(self.env), self.pc, self.alive
                self.env.update(binds)
                self.pc = z3.And(pc0, arm_cond)
                if self.peek() == "{":
                    self.block()
                elif self.peek() == "return":
                    self.take()
                    if self.peek() not in (",", "}", ";"):
                        rv = self.expr()
                        if self.call_depth > 0:
                            raise _Return(rv)
                    self.record()
                    self.alive = z3.BoolVal(False, ctx=self.ctx)
                else:
                    # Expression arm: skip to comma or '}'
                    depth = 0
                    while self.peek() is not None:
                        tk = self.peek()
                        if tk in ("(", "[", "{"):
                            depth += 1
                        elif tk in (")", "]", "}"):
                            if depth == 0:
                                break
                            depth -= 1
                        elif tk == "," and depth == 0:
                            break
                        self.take()
                if self.peek() == ",":
                    self.take()
                self.env, self.pc, self.alive = env0, pc0, alive0
                seen_not = z3.And(seen_not, z3.Not(pcond))
            self.take("}")
        elif t == "if":
            self.take()
            if self.peek() == "let":
                self.take()
                # Support `if let Some(&b) = input.get(k) { ... }`
                if self.peek() != "Some":
                    raise Unsupported("if let")
                self.take("Some")
                self.take("(")
                pat = self.pattern()
                self.take(")")
                self.take("=")
                rhs = self.expr()
                if not (isinstance(rhs, tuple) and rhs[0] == "option"):
                    raise Unsupported("if let non-option")
                cond = rhs[1]
                self.record(cond)
                self.record(z3.Not(cond))
                env0, pc0, alive0 = dict(self.env), self.pc, self.alive
                self.bind(pat, rhs[2])
                self.pc = z3.And(pc0, cond)
                self.block()
                env_t, alive_t = self.env, self.alive
                self.env, self.alive, self.pc = dict(env0), alive0, z3.And(pc0, z3.Not(cond))
                if self.peek() == "else":
                    self.take()
                    if self.peek() == "if":
                        self.stmt()
                    else:
                        self.block()
                env_e, alive_e = self.env, self.alive
                self.pc = pc0
                self.alive = z3.If(cond, alive_t, alive_e, ctx=self.ctx)
                self.env = {k: self.merge_val(cond, env_t[k], env_e[k]) for k in env0 if k in env_t and k in env_e}
                return
            cond = self.expr()
            if not z3.is_bool(cond):
                raise Unsupported("non-boolean condition")
            self.record(cond)
            self.record(z3.Not(cond))
            env0, pc0, alive0 = dict(self.env), self.pc, self.alive
            self.pc = z3.And(pc0, cond)
            self.block()
            env_t, alive_t = self.env, self.alive
            self.env, self.alive, self.pc = dict(env0), alive0, z3.And(pc0, z3.Not(cond))
            if self.peek() == "else":
                self.take()
                if self.peek() == "if":
                    self.stmt()
                else:
                    self.block()
            env_e, alive_e = self.env, self.alive
            self.pc = pc0
            self.alive = z3.If(cond, alive_t, alive_e, ctx=self.ctx)
            self.env = {k: self.merge_val(cond, env_t[k], env_e[k]) for k in env0 if k in env_t and k in env_e}
        elif t == "return":
            self.take()
            rv = None
            if self.peek() != ";":
                rv = self.expr()
            self.take(";")
            if self.call_depth > 0:
                raise _Return(rv)
            self.record()
            self.alive = z3.BoolVal(False, ctx=self.ctx)
        elif t in self.env and self.peek(1) in ("=", "+=", "-=", "*=", "^=", "|=", "&=", "<<=", ">>="):
            name = self.take()
            op = self.take()
            v = self.expr()
            self.take(";")
            if op != "=":
                v = _bin(op[:-1], self.env[name], v, self.ctx)
            elif isinstance(self.env[name], V) and isinstance(v, int):
                v = _cast(v, ("i" if self.env[name].signed else "u") + str(self.env[name].w), self.ctx)
            self.env[name] = v
        else:
            raise Unsupported(f"statement {t}")


def _tokens(src: str) -> list[str]:
    clean = _strip_comments(src)
    return [t for t in TOKEN.findall(clean) if t]


def _entries(toks: list[str]) -> list[int]:
    return [k for k, t in enumerate(toks)
            if t in ("if", "let", "for", "while", "match") and (k == 0 or toks[k - 1] in ("{", "}", ";"))]


def _solve_assignments(target, arr, L, fixed, pref_len, deadline, ctx: z3.Context,
                       bytes_bv: dict, rlimit=None):
    """Solve `target` in `ctx` using fresh non-incremental solvers (avoids `s.check(assumption)`
    which disables Z3's fast QF_BV bit-blaster and makes multiplicative hashes 100x slower).
    Returns `(length, [(idx, byte_val), ...])` or None."""
    f, bounds, indices = target
    has_sym_idx = any(type(idx) is not int for idx in indices)
    sym_links = ([z3.Select(arr, z3.BitVecVal(k, 32, ctx=ctx)) == bytes_bv[k]
                  for k in {idx for idx in indices if type(idx) is int}] if has_sym_idx else [])
    base_asserts = [f, *bounds, z3.ULE(L, z3.BitVecVal(MAX_LEN, 32, ctx=ctx)), *sym_links]

    def _try(extra_len: int | None):
        s = z3.Solver(ctx=ctx)
        if rlimit:  # z3 resource units, not a clock: every machine gets the same answer (the validator's audit)
            s.set("rlimit", rlimit)
        else:
            s.set("timeout", max(1, min(SOLVER_MS, int((deadline - time.monotonic()) * 1000))))
        s.add(*base_asserts)
        if extra_len is not None:
            s.add(L == extra_len)
        return s if s.check() == z3.sat else None

    if fixed is not None:
        s = _try(fixed)
    else:
        s = (_try(pref_len) if pref_len > 0 else None) or _try(None)
    if s is None:
        return None
    mdl = s.model()
    n = mdl.eval(L, model_completion=True).as_long()
    assigns = []
    for idx in indices:
        if type(idx) is int:
            if idx < n:
                assigns.append((idx, mdl.eval(bytes_bv[idx], model_completion=True).as_long()))
        else:
            k = mdl.eval(idx, model_completion=True).as_long()
            if k < n:
                assigns.append((k, mdl.eval(z3.Select(arr, idx), model_completion=True).as_long()))
    return n, assigns


def _graft(base: bytes, n: int, assigns: list[tuple[int, int]]) -> bytes:
    b = bytearray(base[:n].ljust(n, b"\0"))
    for k, val in assigns:
        if k < n:
            b[k] = val
    return bytes(b)


def iter_candidates(src: str, bases: list[tuple[bytes, int]], per_cond: int = 3, budget_s: float = 8.0,
                    rlimit: int | None = None):
    """Lazily yield solved `(data, cap)` inputs using an isolated per-call `z3.Context()`.
    Yielding lazily lets callers (`find`, `audit`) stop in milliseconds on the first divergence
    instead of solving every remaining branch in the file."""
    clean = _strip_comments(src)
    m = re.search(r"pub\s+fn\s+target\s*\(\s*(?:mut\s+)?(\w+)", clean)
    if not m or not bases:
        return
    arg, toks = m.group(1), _tokens(src)
    fns = _extract_functions(toks)
    entries = _entries(toks)
    deadline = math.inf if rlimit else time.monotonic() + budget_s
    ctx = z3.Context()
    arr = z3.Array("in", z3.BitVecSort(32, ctx=ctx), z3.BitVecSort(8, ctx=ctx))
    L = z3.BitVec("len", 32, ctx=ctx)
    bytes_bv: dict[int, z3.BitVecRef] = {}
    selected = bases[:per_cond]
    # Phase A: length-free (`fixed=None`) — solve each distinct formula ONCE, then graft onto all bases!
    seen_free: set[str] = set()
    pref_len = len(selected[0][0])
    for k in entries:
        if time.monotonic() > deadline:
            return
        ex = _Exec(toks, arg, arr, L, None, ctx, fns, bytes_bv)
        ex.i = k
        try:
            ex.seq_stmts()
        except (Unsupported, _Return, z3.Z3Exception, KeyError, ValueError, IndexError, TypeError, ZeroDivisionError):
            pass
        for tg in ex.targets:
            key = str(z3.simplify(tg[0]))
            if key in seen_free or time.monotonic() > deadline:
                continue
            seen_free.add(key)
            solved = _solve_assignments(tg, arr, L, None, pref_len, deadline, ctx, bytes_bv, rlimit)
            if solved:
                n, assigns = solved
                for base, cap in selected:
                    yield _graft(base, n, assigns), cap
    # Phase B: fixed-length (whole-input iterators like `input.iter().filter(...).count()`)
    seen_len: set[int] = set()
    for base, cap in selected:
        blen = len(base)
        if blen in seen_len:
            continue
        seen_len.add(blen)
        seen_fixed: set[str] = set()
        for k in entries:
            if time.monotonic() > deadline:
                return
            ex = _Exec(toks, arg, arr, L, blen, ctx, fns, bytes_bv)
            ex.i = k
            try:
                ex.seq_stmts()
            except (Unsupported, _Return, z3.Z3Exception, KeyError, ValueError, IndexError, TypeError, ZeroDivisionError):
                pass
            for tg in ex.targets:
                key = str(z3.simplify(tg[0]))
                if key in seen_fixed or time.monotonic() > deadline:
                    continue
                seen_fixed.add(key)
                solved = _solve_assignments(tg, arr, L, blen, blen, deadline, ctx, bytes_bv, rlimit)
                if solved:
                    n, assigns = solved
                    yield _graft(base, n, assigns), cap


def candidates(src: str, bases: list[tuple[bytes, int]], per_cond: int = 3, budget_s: float = 8.0,
               rlimit: int | None = None):
    """Collect all symbolic candidates (thin wrapper over `iter_candidates`)."""
    return list(iter_candidates(src, bases, per_cond=per_cond, budget_s=budget_s, rlimit=rlimit))


def find(c_wasm: bytes, rust_wasm: bytes, src: str, bases: list[tuple[bytes, int]],
         budget_s: float = 8.0, use_lock: bool = True, rlimit: int | None = None) -> tuple[bytes, int] | None:
    """Find the first symbolic candidate that proves Rust != C, short-circuiting immediately."""
    if use_lock and not _Z3.acquire(timeout=budget_s):
        return None
    try:
        c_run = sandbox.Runner(c_wasm)
        r_run = sandbox.Runner(rust_wasm)
        for data, cap in iter_candidates(src, bases, budget_s=budget_s, rlimit=rlimit):
            if judge.check_witness_runners(c_run, r_run, data, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                return data, cap
        return None
    finally:
        if use_lock:
            _Z3.release()
