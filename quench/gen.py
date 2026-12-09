"""Generated output stages. Every task's C is the family program followed by a stage built fresh from the
round's seed: a byte loop that may drop some bytes, maps each byte through a random integer expression,
escapes some results, folds everything into an accumulator, and appends 1-4 accumulator bytes.

The C and the Rust come from one description, so the reference translation is exact by construction.
The expressions carry C's own traps: `uint8_t` promoted to `int`, `int8_t` sign extension, `int` mixed
with `uint32_t` converting silently to unsigned (so `(int8_t)c < 1u` is false for negative bytes),
arithmetic right shifts, truncating division. Every `int` subexpression has a tracked range, and an
operation that could overflow is done in `uint32_t` instead, so the C never hits undefined behaviour.

Why it exists: family parameters are literals in the C, so without a stage a miner could rebuild the
reference from this public repo and earn full pay without translating anything. The stage's structure
and constants come from validator-private randomness revealed only after the round, and its space is
far too large to enumerate. A miner that parses this stage grammar and emits Rust for it is writing a
real C-to-safe-Rust translator for that subset, which is the work the subnet pays for.
"""
from __future__ import annotations

import random
import re

INT_MIN, INT_MAX, M32 = -(2 ** 31), 2 ** 31 - 1, 2 ** 32 - 1
STAGE_FULL = 11  # error kind for the stage running out of output: -(11*65536 + position)


class E:
    """An expression node: C text, Rust text, C type ('i' = int, 'u' = uint32_t), int range, evaluator."""

    def __init__(self, c, r, ty, ev, lo=0, hi=M32):
        self.c, self.r, self.ty, self.ev, self.lo, self.hi = c, r, ty, ev, lo, hi


def _u(e: E) -> E:  # explicit conversion to uint32_t (Rust `as u32` is the same two's-complement wrap)
    return e if e.ty == "u" else E(f"((uint32_t)({e.c}))", f"(({e.r}) as u32)", "u", lambda v, f=e.ev: f(v) & M32)


def _ri(v: int) -> str:
    return f"({v}i32)" if v < 0 else f"{v}i32"


def _ci(v: int) -> str:
    return f"({v})" if v < 0 else str(v)


def _tdiv(a: int, b: int) -> int:  # C and Rust integer division truncates toward zero
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def _leaves(ctx: set[str]) -> list:
    out = [
        lambda rng: E("p", "(p as i32)", "i", lambda v: v["p"], 0, 255),
        lambda rng: E("(int8_t)p", "(p as i8 as i32)", "i", lambda v: v["p"] - 256 if v["p"] > 127 else v["p"], -128, 127),
        lambda rng: E("i", "i", "u", lambda v: v["i"]),
    ]
    if "acc" in ctx:
        out.append(lambda rng: E("acc", "acc", "u", lambda v: v["acc"]))
    return out


def _const(rng) -> E:
    if rng.random() < 0.75:
        k = rng.choice([rng.randint(1, 255), rng.randint(-20, 20), rng.choice([7, 31, 127, 128, 255])])
        return E(_ci(k), _ri(k), "i", lambda v, k=k: k, k, k)
    k = rng.choice([rng.randint(1, 255), rng.getrandbits(32) | 1])
    return E(f"{k}u", f"{k}u32", "u", lambda v, k=k: k)


def _arith(rng, op, a: E, b: E) -> E:
    f = {"+": lambda x, y: x + y, "-": lambda x, y: x - y, "*": lambda x, y: x * y}[op]
    if a.ty == "i" and b.ty == "i":
        cands = [f(x, y) for x in (a.lo, a.hi) for y in (b.lo, b.hi)]
        lo, hi = min(cands), max(cands)
        if INT_MIN <= lo and hi <= INT_MAX:
            return E(f"({a.c} {op} {b.c})", f"({a.r} {op} {b.r})", "i", lambda v: f(a.ev(v), b.ev(v)), lo, hi)
        a = _u(a)  # could overflow as int: do it in uint32_t, explicitly in both languages
    ua, ub = _u(a), _u(b)
    meth = {"+": "wrapping_add", "-": "wrapping_sub", "*": "wrapping_mul"}[op]
    # C converts a mixed int/uint32_t pair silently; Rust needs the casts spelled out
    return E(f"({a.c} {op} {b.c})", f"({ua.r}.{meth}({ub.r}))", "u", lambda v: f(ua.ev(v), ub.ev(v)) & M32)


def _bits(rng, op, a: E, b: E) -> E:
    f = {"^": lambda x, y: x ^ y, "&": lambda x, y: x & y, "|": lambda x, y: x | y}[op]
    if a.ty == "i" and b.ty == "i":
        n = max(abs(a.lo), abs(a.hi), abs(b.lo), abs(b.hi)).bit_length()
        lo = 0 if min(a.lo, b.lo) >= 0 else -(2 ** n)
        return E(f"({a.c} {op} {b.c})", f"({a.r} {op} {b.r})", "i", lambda v: f(a.ev(v), b.ev(v)), lo, 2 ** n - 1)
    ua, ub = _u(a), _u(b)
    return E(f"({a.c} {op} {b.c})", f"({ua.r} {op} {ub.r})", "u", lambda v: f(ua.ev(v), ub.ev(v)) & M32)


def _shift(rng, a: E) -> E:
    if rng.random() < 0.5:  # right shift: arithmetic on int (clang and Rust agree), logical on uint32_t
        k = rng.randint(1, 7 if a.ty == "i" else 31)
        return E(f"({a.c} >> {k})", f"({a.r} >> {k})", a.ty, lambda v: a.ev(v) >> k, a.lo >> k, a.hi >> k)
    k = rng.randint(1, 7)
    if a.ty == "i" and a.lo >= 0 and a.hi << k <= INT_MAX:
        return E(f"({a.c} << {k})", f"({a.r} << {k})", "i", lambda v: a.ev(v) << k, a.lo << k, a.hi << k)
    ua = _u(a)  # left shift of a negative or too-large int is undefined in C
    return E(f"({ua.c} << {k})", f"({ua.r} << {k})", "u", lambda v: (ua.ev(v) << k) & M32)


def _div(rng, a: E) -> E:
    d, op = rng.randint(2, 9), rng.choice("/%")
    if a.ty == "i":
        if op == "/":
            return E(f"({a.c} / {d})", f"({a.r} / {d})", "i", lambda v: _tdiv(a.ev(v), d), _tdiv(a.lo, d), _tdiv(a.hi, d))
        return E(f"({a.c} % {d})", f"({a.r} % {d})", "i", lambda v: a.ev(v) - d * _tdiv(a.ev(v), d),
                 -(d - 1) if a.lo < 0 else 0, d - 1)
    f = (lambda x: x // d) if op == "/" else (lambda x: x % d)
    return E(f"({a.c} {op} {d}u)", f"({a.r} {op} {d}u32)", "u", lambda v: f(a.ev(v)))


def _cmp(rng, a: E, b: E) -> E:
    op = rng.choice(["<", "<=", ">", ">=", "==", "!="])
    f = {"<": lambda x, y: x < y, "<=": lambda x, y: x <= y, ">": lambda x, y: x > y, ">=": lambda x, y: x >= y,
         "==": lambda x, y: x == y, "!=": lambda x, y: x != y}[op]
    ua, ub = (_u(a), _u(b)) if a.ty != b.ty else (a, b)
    # the C keeps the implicit conversion (int becomes unsigned, so (int8_t)c < 1u is false for c >= 0x80);
    # the Rust has to spell it out
    return E(f"({a.c} {op} {b.c})", f"(({ua.r} {op} {ub.r}) as i32)", "i", lambda v: int(f(ua.ev(v), ub.ev(v))), 0, 1)


def _tern(rng, k: E, a: E, b: E) -> E:
    if a.ty == "i" and b.ty == "i":
        return E(f"({k.c} ? {a.c} : {b.c})", f"(if {k.r} != 0 {{ {a.r} }} else {{ {b.r} }})", "i",
                 lambda v: a.ev(v) if k.ev(v) else b.ev(v), min(a.lo, b.lo), max(a.hi, b.hi))
    ua, ub = _u(a), _u(b)
    return E(f"({k.c} ? {a.c} : {b.c})", f"(if {k.r} != 0 {{ {ua.r} }} else {{ {ub.r} }})", "u",
             lambda v: ua.ev(v) if k.ev(v) else ub.ev(v))


def _unary(rng, a: E) -> E:
    if a.ty == "i":
        return E(f"(~{a.c})", f"(!{a.r})", "i", lambda v: ~a.ev(v), -a.hi - 1, -a.lo - 1)
    return E(f"(~{a.c})", f"(!{a.r})", "u", lambda v: ~a.ev(v) & M32)


def expr(rng: random.Random, depth: int, ctx: set[str]) -> E:
    if depth <= 0 or rng.random() < 0.18:
        return rng.choice(_leaves(ctx))(rng) if rng.random() < 0.7 else _const(rng)
    sub = lambda: expr(rng, depth - 1, ctx)  # noqa: E731
    k = rng.random()
    if k < 0.3:
        return _arith(rng, rng.choice("+-*"), sub(), sub())
    if k < 0.55:
        return _bits(rng, rng.choice("^&|"), sub(), sub())
    if k < 0.67:
        return _shift(rng, sub())
    if k < 0.75:
        return _div(rng, sub())
    if k < 0.87:
        return _tern(rng, _cmp(rng, sub(), sub()), sub(), sub())
    if k < 0.94:
        return _cmp(rng, sub(), sub())
    return _unary(rng, sub())


def _pred(rng, var: str) -> tuple[str, str, object]:
    """A byte predicate on `var` (a uint8_t): (C, Rust, python)."""
    a, m = rng.randint(0, 255), rng.choice([0x07, 0x0F, 0x1F, 0x3F, 0xC0, 0xF0])
    return rng.choice([
        (f"{var} == {a}", f"{var} == {a}", lambda x: x == a),
        (f"(int8_t){var} < 0", f"({var} as i8) < 0", lambda x: x > 127),
        (f"{var} < {a}", f"{var} < {a}", lambda x: x < a),
        (f"({var} & {m}) == {a & m}", f"({var} & {m}) == {a & m}", lambda x: (x & m) == (a & m)),
    ])


def _fits(e: E, lo: int, hi: int) -> E:
    """`e` if `x + e` (x in [lo, hi]) can't overflow int, else `e` done in uint32_t."""
    return e if e.ty == "u" or (e.lo + lo >= INT_MIN and e.hi + hi <= INT_MAX) else _u(e)


def stage(rng: random.Random) -> dict:
    """A fresh stage description, deterministic in `rng`. Each output byte is the input byte through a
    bijection keyed by earlier state, so two different core outputs always give different stage outputs
    (no masking), and the accumulator takes each byte in one-to-one."""
    acc0, p0 = rng.getrandbits(32), rng.randrange(256)
    mul, rot = rng.getrandbits(32) | 1, rng.randint(1, 31)
    ue = expr(rng, 2, set())
    upd = rng.choice(["mul", "rot", "add"])
    if upd == "mul":
        acc_c = f"acc = acc * {mul}u + (c ^ {ue.c});"
        acc_r = f"acc = acc.wrapping_mul({mul}u32).wrapping_add((c as u32) ^ {_u(ue).r});"
        acc_f = lambda acc, v: (acc * mul + ((v["c"] ^ ue.ev(v)) & M32)) & M32  # noqa: E731
    elif upd == "rot":
        ce = _fits(ue, 0, 255)
        acc_c = f"acc = ((acc << {rot}) | (acc >> {32 - rot})) ^ (c + {ce.c});"
        acc_r = f"acc = ((acc << {rot}) | (acc >> {32 - rot})) ^ (c as u32).wrapping_add({_u(ue).r});"
        acc_f = lambda acc, v: ((((acc << rot) | (acc >> (32 - rot))) & M32) ^ ((v["c"] + ue.ev(v)) & M32))  # noqa: E731
    else:
        acc_c = f"acc += (c ^ {ue.c}) * {mul}u;"
        acc_r = f"acc = acc.wrapping_add(((c as u32) ^ {_u(ue).r}).wrapping_mul({mul}u32));"
        acc_f = lambda acc, v: (acc + ((v["c"] ^ ue.ev(v)) & M32) * mul) & M32  # noqa: E731
    base = rng.choice(["c", "rot", "mul"])
    k8, odd = rng.randint(1, 7), rng.randrange(3, 256, 2)
    base_c, base_r, base_f, base_hi = {
        "c": ("c", "(c as u32)", lambda c: c, 255),
        "rot": (f"((c << {k8}) | (c >> {8 - k8}))", f"(((c as u32) << {k8}) | ((c as u32) >> {8 - k8}))",
                lambda c: (c << k8) | (c >> (8 - k8)), 255 << k8),
        "mul": (f"(c * {odd})", f"((c as u32) * {odd})", lambda c: c * odd, 255 * odd),
    }[base]
    op = rng.choice(["^", "+", "-"])
    for _ in range(50):  # the key must vary, or the stage would leave most bytes alone
        key = expr(rng, rng.randint(2, 4), {"acc"})
        envs = [{"i": i, "p": (p0 + 37 * i) & 255, "acc": (acc0 * (i + 1)) & M32} for i in range(8)]
        if sum(key.ev(e) & 255 != 0 for e in envs) >= 5 or base != "c":
            break
    kc = _fits(key, 0, base_hi) if op == "+" else _fits(key, -base_hi, 0) if op == "-" else key
    meth = {"^": None, "+": "wrapping_add", "-": "wrapping_sub"}[op]
    map_c = f"({base_c} {op} {kc.c})"
    map_r = f"({base_r} ^ {_u(key).r})" if op == "^" else f"({base_r}.{meth}({_u(key).r}))"
    fop = {"^": lambda x, y: x ^ y, "+": lambda x, y: x + y, "-": lambda x, y: x - y}[op]
    map_f = lambda v: fop(base_f(v["c"]), key.ev(v)) & 255  # noqa: E731
    a8 = rng.randrange(256)
    filt = (f"c == {a8}", f"c == {a8}", lambda x: x == a8) if rng.random() < 0.3 else None
    esc = _pred(rng, "v") if rng.random() < 0.5 else None
    return {"acc0": acc0, "p0": p0, "acc": (acc_c, acc_r, acc_f), "map": (map_c, map_r, map_f), "filter": filt,
            "esc": esc, "esc_byte": rng.randrange(256), "esc_xor": rng.randint(1, 255),
            "trailer": [rng.choice([0, 8, 16, 24]) for _ in range(rng.randint(1, 4))]}


def emit_c(s: dict) -> str:
    full = f"return -({STAGE_FULL} * 65536 + (int32_t)i);"
    body = ["        uint8_t c = q[i];"]
    if s["filter"]:
        body.append(f"        if ({s['filter'][0]}) {{ p = c; continue; }}")
    body.append(f"        {s['acc'][0]}")
    body.append(f"        uint8_t v = (uint8_t){s['map'][0]};")
    if s["esc"]:
        body += [f"        if ({s['esc'][0]}) {{",
                 f"            if (w + 2 > cap) {full}",
                 f"            out[w++] = {s['esc_byte']};",
                 f"            out[w++] = (uint8_t)(v ^ {s['esc_xor']});",
                 "        } else {",
                 f"            if (w >= cap) {full}",
                 "            out[w++] = v;",
                 "        }"]
    else:
        body += [f"        if (w >= cap) {full}", "        out[w++] = v;"]
    body.append("        p = c;")
    trailer = "".join(f"    if (w >= cap) return -({STAGE_FULL} * 65536 + (int32_t)m);\n"
                      f"    out[w++] = (uint8_t)(acc >> {sh});\n" for sh in s["trailer"])
    return (f"\nstatic uint8_t QUENCH_BUF[4096];\n\n"
            f"static int32_t quench_post(const uint8_t *q, uint32_t m, uint8_t *out, uint32_t cap) {{\n"
            f"    uint32_t i, w = 0, acc = {s['acc0']}u;\n    uint8_t p = {s['p0']};\n"
            f"    for (i = 0; i < m; i++) {{\n" + "\n".join(body) + "\n    }\n" + trailer +
            "    return (int32_t)w;\n}\n\n"
            "int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {\n"
            "    int32_t r = quench_core(in, n, QUENCH_BUF, cap < 4096u ? cap : 4096u);\n"
            "    if (r < 0) return r;\n"
            "    return quench_post(QUENCH_BUF, (uint32_t)r, out, cap);\n}\n")


def emit_rust(s: dict) -> str:
    full = f"return -({STAGE_FULL} * 65536 + i as i32);"
    body = []
    if s["filter"]:
        body.append(f"        if {s['filter'][1]} {{ p = c; continue; }}")
    body.append(f"        {s['acc'][1]}")
    body.append(f"        let v: u8 = {s['map'][1]} as u8;")
    if s["esc"]:
        body += [f"        if {s['esc'][1]} {{",
                 f"            if w + 2 > cap {{ {full} }}",
                 f"            out[w] = {s['esc_byte']};",
                 f"            out[w + 1] = v ^ {s['esc_xor']};",
                 "            w += 2;",
                 "        } else {",
                 f"            if w >= cap {{ {full} }}",
                 "            out[w] = v;",
                 "            w += 1;",
                 "        }"]
    else:
        body += [f"        if w >= cap {{ {full} }}", "        out[w] = v;", "        w += 1;"]
    body.append("        p = c;")
    trailer = "".join(f"    if w >= cap {{ return -({STAGE_FULL} * 65536 + q.len() as i32); }}\n"
                      f"    out[w] = (acc >> {sh}) as u8;\n    w += 1;\n" for sh in s["trailer"])
    return ("\n#[allow(unused_variables, unused_assignments, unused_mut, unused_parens)]\n"
            "fn quench_post(q: &[u8], out: &mut [u8]) -> i32 {\n"
            f"    let cap = out.len();\n    let mut w: usize = 0;\n    let mut acc: u32 = {s['acc0']};\n"
            f"    let mut p: u8 = {s['p0']};\n"
            "    for (ix, &c) in q.iter().enumerate() {\n        let i = ix as u32;\n" + "\n".join(body) + "\n    }\n" +
            trailer + "    w as i32\n}\n\n"
            "pub fn target(input: &[u8], out: &mut [u8]) -> i32 {\n"
            "    let mut buf = [0u8; 4096];\n"
            "    let r = quench_core(input, &mut buf[..out.len().min(4096)]);\n"
            "    if r < 0 { return r; }\n"
            "    quench_post(&buf[..r as usize], out)\n}\n")


def wrap_c(core_c: str, s: dict) -> str:
    c, k = re.subn(r"\bint32_t\s+target\s*\(", "static int32_t quench_core(", core_c, count=1)
    assert k == 1, "family C must define target()"
    return c + emit_c(s)


def wrap_rust(core_rust: str, s: dict) -> str:
    r, k = re.subn(r"\bpub\s+fn\s+target\s*\(", "fn quench_core(", core_rust, count=1)
    assert k == 1, "family Rust must define pub fn target()"
    return r + emit_rust(s)


def post(s: dict, q: bytes, cap: int) -> tuple[int, bytes]:
    """Python model of the stage (used by tests to check the emitters): returns (rc, output)."""
    out, acc, p = bytearray(), s["acc0"], s["p0"]
    for i, c in enumerate(q):
        if s["filter"] and s["filter"][2](c):
            p = c
            continue
        env = {"c": c, "i": i, "p": p, "acc": acc}
        acc = s["acc"][2](acc, env)
        v = s["map"][2]({**env, "acc": acc})
        if s["esc"] and s["esc"][2](v):
            if len(out) + 2 > cap:
                return -(STAGE_FULL * 65536 + i), b""
            out += bytes([s["esc_byte"], v ^ s["esc_xor"]])
        else:
            if len(out) >= cap:
                return -(STAGE_FULL * 65536 + i), b""
            out.append(v)
        p = c
    for sh in s["trailer"]:
        if len(out) >= cap:
            return -(STAGE_FULL * 65536 + len(q)), b""
        out.append((acc >> sh) & 255)
    return len(out), bytes(out)
