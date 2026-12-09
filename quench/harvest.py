"""Source-level symbolic breaker tier: a small symbolic executor for the target's Rust.

Breakers see each target's Rust source. Starting at every statement that begins with `if`, `let` or
`for`, the executor runs the code that follows over a symbolic input: a byte array plus a length.
It keeps locals and Rust integer types (u8 to u64, signed or unsigned, wrapping arithmetic as in a
release build) and unrolls loops: `for` over input slices, `0..k` ranges and iterator chains (`iter`,
`take`, `skip`, `rev`, `enumerate`, `map`, `filter`, `fold`, `sum`, `count`, `any`, `all`). It
handles `if`/`else` by merging both branches. At every branch and every `return` it records the
path condition, then Z3 solves each one for an input that reaches it, grafted onto ordinary seed
inputs. Anything outside that subset (calls to other functions, `while`, `match`, writes through
slices, `break`) ends that run: what was recorded before it stays valid and the rest is skipped, not
guessed.

shortcut: loops are fully unrolled (at most MAX_UNROLL steps per run) and whole-input iteration
fixes the length to the seed's; a WASM-level symbolic executor would remove both limits, at a much
higher cost.
"""
from __future__ import annotations

import math
import re
import threading
import time

import z3

from . import judge

MAX_LEN = 512
MAX_UNROLL = 2048
SOLVER_MS = 3000
# z3's default context is shared and not thread-safe: two validators querying one breaker at once
# crashed it ("invalid dec_ref command", Dec 9). One search at a time; a request that waits out its budget fuzzes.
_Z3 = Z3_LOCK = threading.Lock()
TYPES = {"u8": (8, False), "i8": (8, True), "u16": (16, False), "i16": (16, True), "u32": (32, False),
         "i32": (32, True), "u64": (64, False), "i64": (64, True), "usize": (32, False), "isize": (32, True)}
SUFFIX = r"(?:u8|u16|u32|u64|usize|i8|i16|i32|i64|isize)"
TOKEN = re.compile(r"\s*(0x[0-9a-fA-F_]+" + SUFFIX + r"?|\d[\d_]*" + SUFFIX + r"?|b'(?:\\.|[^'])'|'(?:\\.|[^'\\])'|"
                   r"\"(?:\\.|[^\"\\])*\"|[A-Za-z_]\w*|::|\.\.=?|&&|\|\||==|!=|<=|>=|<<=|>>=|<<|>>|=>|->|"
                   r"[-+*/%^&|]=|[-+*/%^&|<>!()\[\].,;:{}=?#@~$]|\S)")


class Unsupported(Exception):
    pass


class V:
    """A typed integer: a Z3 bit-vector of the type's width, plus signedness."""
    __slots__ = ("t", "signed")

    def __init__(self, t, signed=False):
        self.t, self.signed = t, signed

    @property
    def w(self):
        return self.t.size()


INPUT = object()   # the target's input slice (symbolic bytes, symbolic length)


def _lit(tok: str):
    if tok.startswith("b'") or tok.startswith("'"):
        body = tok[2:-1] if tok.startswith("b") else tok[1:-1]
        esc = {"\\n": 10, "\\t": 9, "\\r": 13, "\\0": 0, "\\\\": 92, "\\'": 39, '\\"': 34}
        return V(z3.BitVecVal(esc.get(body, ord(body[-1])), 8))
    m = re.match(r"(.*?)(" + SUFFIX + r")?$", tok)
    n = int(m.group(1).replace("_", ""), 0)
    if m.group(2):
        w, s = TYPES[m.group(2)]
        return V(z3.BitVecVal(n, w), s)
    return n   # untyped literal: takes the type of whatever it meets


def _cast(x, ty):
    if ty not in TYPES:
        raise Unsupported(f"cast to {ty}")
    w, s = TYPES[ty]
    if isinstance(x, int):
        return V(z3.BitVecVal(x, w), s)
    if z3.is_bool(x):
        return V(z3.If(x, z3.BitVecVal(1, w), z3.BitVecVal(0, w)), s)
    if not isinstance(x, V):
        raise Unsupported("cast of non-integer")
    if x.w > w:
        return V(z3.Extract(w - 1, 0, x.t), s)
    if x.w < w:
        return V((z3.SignExt if x.signed else z3.ZeroExt)(w - x.w, x.t), s)
    return V(x.t, s)


def _unify(a, b):
    if isinstance(a, int) and isinstance(b, int):
        a = V(z3.BitVecVal(a, 32), True)     # Rust's default integer type
    if isinstance(a, int):
        a = V(z3.BitVecVal(a, b.w), b.signed)
    if isinstance(b, int):
        b = V(z3.BitVecVal(b, a.w), a.signed)
    if not (isinstance(a, V) and isinstance(b, V)):
        raise Unsupported("arithmetic on non-integers")
    if a.w != b.w:  # rustc would reject this; widen rather than give up
        w = max(a.w, b.w)
        a, b = _cast(a, ("i" if a.signed else "u") + str(w)), _cast(b, ("i" if b.signed else "u") + str(w))
    return a, b


def _bin(op, a, b):
    if op in ("&&", "||"):
        if not (z3.is_bool(a) and z3.is_bool(b)):
            raise Unsupported("logic on non-booleans")
        return z3.And(a, b) if op == "&&" else z3.Or(a, b)
    if op in ("==", "!=") and isinstance(a, list) and isinstance(b, list):
        eq = z3.And(len(a) == len(b), *[_bin("==", x, y) for x, y in zip(a, b)]) if len(a) == len(b) else z3.BoolVal(False)
        return eq if op == "==" else z3.Not(eq)
    if op in ("==", "!=") and z3.is_bool(a) and z3.is_bool(b):
        return a == b if op == "==" else a != b
    if isinstance(a, int) and isinstance(b, int) and op in "+-*":
        return {"+": a + b, "-": a - b, "*": a * b}[op]
    a, b = _unify(a, b)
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


class _Exec:
    BIN = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 3, ">": 3, "<=": 3, ">=": 3, "|": 4, "^": 5, "&": 6,
           "<<": 7, ">>": 7, "+": 8, "-": 8, "*": 9, "/": 9, "%": 9}

    def __init__(self, toks, arg, arr, length, fixed_len):
        self.toks, self.arg, self.arr, self.L, self.fixed = toks, arg, arr, length, fixed_len
        self.i, self.env = 0, {}
        self.pc, self.alive = z3.BoolVal(True), z3.BoolVal(True)
        self.bounds, self.indices, self.targets, self.steps = [], [], [], 0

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
    def byte(self, idx):
        idx = _cast(idx, "usize").t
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
            self.bounds.append(z3.ULE(z3.BitVecVal(hi, 32), self.L))
        return [self.byte(V(z3.BitVecVal(k, 32))) for k in range(lo, hi)]

    # ---- expressions
    def expr(self, min_bp=0):
        lhs = self.unary()
        while True:
            op = self.peek()
            if op == "as":
                self.take()
                lhs = _cast(lhs, self.take())
                continue
            bp = self.BIN.get(op)
            if bp is None or bp <= min_bp:
                return lhs
            self.take()
            lhs = _bin(op, lhs, self.expr(bp))

    def unary(self):
        t = self.peek()
        if t == "!":
            self.take()
            e = self.unary()
            return z3.Not(e) if z3.is_bool(e) else V(~_unify(e, 0)[0].t, getattr(e, "signed", True))
        if t == "-":
            self.take()
            e = self.unary()
            return -e if isinstance(e, int) else V(-e.t, e.signed)
        if t in ("&", "*"):
            self.take()
            return self.unary()
        return self.postfix(self.primary())

    def primary(self):
        t = self.take()
        if t == "(":
            e = self.expr()
            if self.peek() == ",":
                raise Unsupported("tuple")
            self.take(")")
            return e
        if t == "[":
            items = []
            while self.peek() != "]":
                items.append(self.expr())
                if self.peek() == ",":
                    self.take()
            self.take("]")
            return items
        if re.match(r"0x|\d|b'|'", t):
            return _lit(t)
        if t in ("true", "false"):
            return z3.BoolVal(t == "true")
        if t == self.arg:
            return INPUT
        if t in self.env:
            return self.env[t]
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
            parts = [_cast(p, "u8").t for p in parts]
            if m.group(1) == "le":
                parts = parts[::-1]
            w, s = TYPES[t]
            v = z3.Concat(*parts) if len(parts) > 1 else parts[0]
            return _cast(V(v, False), ("i" if s else "u") + str(v.size()))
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
        _, end = call(*[V(z3.BitVec(f"_p{k}", 8)) for k in range(len(pats))])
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
                return V(self.L, False) if self.fixed is None else V(z3.BitVecVal(self.fixed, 32), False)
            if isinstance(e, list):
                return V(z3.BitVecVal(len(e), 32), False)
            raise Unsupported("len")
        if m in ("iter", "into_iter", "copied", "cloned"):
            self.take(")")
            return self.input_seq() if e is INPUT else self.seq(e)
        if m in ("wrapping_add", "wrapping_sub", "wrapping_mul", "rotate_left", "rotate_right", "min", "max"):
            b = self.expr()
            self.take(")")
            if m.startswith("wrapping"):
                return _bin({"wrapping_add": "+", "wrapping_sub": "-", "wrapping_mul": "*"}[m], e, b)
            if m.startswith("rotate"):
                a = e if isinstance(e, V) else _unify(e, 0)[0]
                n = _concrete(b) % a.w
                return V(z3.RotateLeft(a.t, n) if m == "rotate_left" else z3.RotateRight(a.t, n), a.signed)
            a, b = _unify(e, b)
            lt = _bin("<", a, b)
            return V(z3.If(lt, a.t, b.t) if m == "min" else z3.If(lt, b.t, a.t), a.signed)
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
            return [(V(z3.BitVecVal(k, 32), False), x) for k, x in enumerate(e)]
        if m in ("map", "filter", "any", "all"):
            f = self.closure()
            self.take(")")
            if m == "map":
                return [f(x) for x in e]
            conds = [f(x) for x in e]
            if not all(z3.is_bool(c) for c in conds):
                raise Unsupported("predicate")
            if m == "any":
                return z3.Or(*conds) if conds else z3.BoolVal(False)
            if m == "all":
                return z3.And(*conds) if conds else z3.BoolVal(True)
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
            total = V(z3.BitVecVal(0, w[0] if w else 32), w[1] if w else False) if m == "sum" else V(z3.BitVecVal(0, 32), False)
            for x in e:
                if isinstance(x, tuple) and x and x[0] == "filtered":
                    inc = V(z3.BitVecVal(1, 32), False) if m == "count" else x[2]
                    total = self.merge_val(x[1], _bin("+", total, inc), total)
                else:
                    total = _bin("+", total, V(z3.BitVecVal(1, 32), False) if m == "count" else x)
            return total
        raise Unsupported(f"method {m}")

    def seq(self, e):
        if e is INPUT:
            return self.input_seq()
        if isinstance(e, list):
            if any(isinstance(x, tuple) and x and x[0] == "filtered" for x in e) and False:
                raise Unsupported("filtered sequence")
            return e
        raise Unsupported("not a sequence")

    def merge_val(self, c, a, b):
        if z3.is_bool(a) and z3.is_bool(b):
            return z3.If(c, a, b)
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            return [self.merge_val(c, x, y) for x, y in zip(a, b)]
        if isinstance(a, tuple) or isinstance(b, tuple) or a is INPUT or b is INPUT:
            if a is b:
                return a
            raise Unsupported("merge")
        a, b = _unify(a, b)
        return V(z3.If(c, a.t, b.t), a.signed)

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
                ty = self.take()
            self.take("=")
            v = self.expr()
            self.take(";")
            if ty is not None and isinstance(v, int):
                v = _cast(v, ty)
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
                items = [V(z3.BitVecVal(k, 32), False) for k in range(lo_c, hi_c)]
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
        elif t == "if":
            self.take()
            if self.peek() == "let":
                raise Unsupported("if let")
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
            self.alive = z3.If(cond, alive_t, alive_e)
            self.env = {k: self.merge_val(cond, env_t[k], env_e[k]) for k in env0 if k in env_t and k in env_e}
        elif t == "return":
            self.take()
            if self.peek() != ";":
                self.expr()
            self.take(";")
            self.record()
            self.alive = z3.BoolVal(False)
        elif t in self.env and self.peek(1) in ("=", "+=", "-=", "*=", "^=", "|=", "&=", "<<=", ">>="):
            name = self.take()
            op = self.take()
            v = self.expr()
            self.take(";")
            if op != "=":
                v = _bin(op[:-1], self.env[name], v)
            elif isinstance(self.env[name], V) and isinstance(v, int):
                v = _cast(v, ("i" if self.env[name].signed else "u") + str(self.env[name].w))
            self.env[name] = v
        else:
            raise Unsupported(f"statement {t}")


def _tokens(src: str) -> list[str]:
    src = re.sub(r"//[^\n]*", "", src)
    return [t for t in TOKEN.findall(src) if t]


def _entries(toks: list[str]) -> list[int]:
    return [k for k, t in enumerate(toks) if t in ("if", "let", "for") and (k == 0 or toks[k - 1] in ("{", "}", ";"))]


def _solve(target, L, fixed, base, cap, deadline, rlimit=None):
    f, bounds, indices = target
    s = z3.Solver()
    if rlimit:  # z3 resource units, not a clock: every machine gets the same answer (the validator's audit)
        s.set("rlimit", rlimit)
    else:
        s.set("timeout", max(1, min(SOLVER_MS, int((deadline - time.monotonic()) * 1000))))
    s.add(f, *bounds, z3.ULE(L, MAX_LEN))
    if fixed is not None:
        s.add(L == fixed)
    elif s.check(L == len(base)) == z3.sat:
        s.add(L == len(base))
    if s.check() != z3.sat:
        return None
    mdl = s.model()
    n = mdl.eval(L, model_completion=True).as_long()
    b = bytearray(base[:n].ljust(n, b"\0"))
    arr = z3.Array("in", z3.BitVecSort(32), z3.BitVecSort(8))
    for idx in indices:   # set only the bytes the code reads; keep the seed elsewhere
        k = mdl.eval(idx, model_completion=True).as_long()
        if k < n:
            b[k] = mdl.eval(z3.Select(arr, idx), model_completion=True).as_long()
    return bytes(b), cap


def candidates(src: str, bases: list[tuple[bytes, int]], per_cond: int = 3, budget_s: float = 8.0,
               rlimit: int | None = None):
    """With `rlimit`, every solve is capped in z3 resource units and there is no clock, so the result
    is the same on every machine; without it, the search stops at `budget_s` (the breaker miner)."""
    m = re.search(r"pub fn target\s*\(\s*(?:mut\s+)?(\w+)", src)
    if not m or not bases:
        return []
    arg, toks = m.group(1), _tokens(src)
    deadline = math.inf if rlimit else time.monotonic() + budget_s
    out, seen = [], set()
    arr = z3.Array("in", z3.BitVecSort(32), z3.BitVecSort(8))
    L = z3.BitVec("len", 32)
    for base, cap in bases[:per_cond]:
        for fixed in (None, len(base)):
            for k in _entries(toks):
                if time.monotonic() > deadline:
                    return out
                ex = _Exec(toks, arg, arr, L, fixed)
                ex.i = k
                try:
                    ex.seq_stmts()
                except (Unsupported, z3.Z3Exception, KeyError, ValueError, IndexError, TypeError, ZeroDivisionError):
                    pass   # targets recorded before the unsupported statement are still valid
                for tg in ex.targets:
                    key = (str(z3.simplify(tg[0])), fixed is None)
                    if key in seen or time.monotonic() > deadline:
                        continue
                    seen.add(key)
                    hit = _solve(tg, L, fixed, base, cap, deadline, rlimit)
                    if hit:
                        out.append(hit)
            seen.clear()
    return out


def find(c_wasm: bytes, rust_wasm: bytes, src: str, bases: list[tuple[bytes, int]],
         budget_s: float = 8.0) -> tuple[bytes, int] | None:
    if not _Z3.acquire(timeout=budget_s):
        return None
    try:
        for data, cap in candidates(src, bases, budget_s=budget_s):
            if judge.check_witness(c_wasm, rust_wasm, data, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                return data, cap
        return None
    finally:
        _Z3.release()
