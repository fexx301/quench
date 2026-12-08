"""Differential fuzzing: find an input where a translation differs from the C reference.
Used by the breaker miner, and by the translator miner to test its own output before submitting."""
from __future__ import annotations

import random
import re
import time

from . import judge

INTERESTING = [0x00, 0x01, 0x02, 0x0F, 0x10, 0x7F, 0x80, 0x81, 0xC8, 0xF0, 0xFE, 0xFF]
CAPS = [0, 1, 3, 4, 5, 8, 16, 64, 255, 256, 300, 4096]


def constants(wasm: bytes, src: str = "") -> list[bytes]:
    """Dictionary tokens: i32.const operands found in the module bytes, plus integer literals in the
    source, as 1/2/4-byte little-endian strings. A raw scan over-collects, which is harmless here."""
    vals: set[int] = set()
    i = 0
    while i < len(wasm) - 1:
        if wasm[i] == 0x41:  # i32.const, signed LEB128 operand
            v = shift = 0
            j = i + 1
            while j < len(wasm) and j - i <= 5:
                b = wasm[j]
                v |= (b & 0x7F) << shift
                shift += 7
                j += 1
                if not b & 0x80:
                    if b & 0x40:
                        v -= 1 << shift
                    vals.add(v & 0xFFFFFFFF)
                    break
        i += 1
    for m in re.finditer(r"\b0x[0-9a-fA-F]+|\b\d+", src):
        s = m.group(0)  # base 16 for 0x..., else base 10 (int(s, 0) rejects leading zeros like "0123")
        vals.add(int(s, 16 if s[:2] in ("0x", "0X") else 10) & 0xFFFFFFFF)
    toks: set[bytes] = set()
    for v in vals:
        if v > 0xFF:
            toks.add(v.to_bytes(4, "little"))
            if v <= 0xFFFF:
                toks.add(v.to_bytes(2, "little"))
        else:
            toks.add(bytes([v]))
    return sorted(toks)


def _random_input(rng: random.Random) -> tuple[bytes, int]:
    n = rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 8, rng.randint(9, 64), rng.randint(65, 600)])
    mode = rng.random()
    if mode < 0.35:
        data = bytes(rng.randrange(256) for _ in range(n))
    elif mode < 0.7:
        data = bytes(rng.choice(INTERESTING) for _ in range(n))
    else:  # runs and ramps: rising/falling sequences hit sign and overflow edges
        start, step = rng.randrange(256), rng.choice([-37, -1, 1, 3, 101])
        data = bytes((start + i * step) & 0xFF for i in range(n))
    return data, rng.choice(CAPS)


def _mutate(rng: random.Random, data: bytes, tokens: list[bytes] | None = None) -> bytes:
    b = bytearray(data)
    for _ in range(rng.randint(1, 4)):
        op = rng.random()
        if tokens and op < 0.3:  # overwrite or insert a dictionary token
            tok = rng.choice(tokens)
            at = rng.randrange(len(b) + 1)
            b[at:at + (len(tok) if rng.random() < 0.6 else 0)] = tok
        elif op < 0.4 and b:
            b[rng.randrange(len(b))] = rng.choice(INTERESTING + [rng.randrange(256)])
        elif op < 0.7:
            b.insert(rng.randrange(len(b) + 1), rng.randrange(256))
        elif b:
            del b[rng.randrange(len(b))]
    return bytes(b[:4096])


def shrink(c_wasm: bytes, rust_wasm: bytes, data: bytes, cap: int) -> bytes:
    """Delete bytes while the divergence persists (smaller witnesses are easier to read)."""
    i = 0
    while i < len(data):
        cand = data[:i] + data[i + 1:]
        if judge.check_witness(c_wasm, rust_wasm, cand, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            data = cand
        else:
            i += 1
    return data


def find_divergence(c_wasm: bytes, rust_wasm: bytes, budget_s: float = 10.0, seed: int = 0,
                    corpus: list[tuple[bytes, int]] | None = None,
                    tokens: list[bytes] | None = None, max_execs: int | None = None) -> tuple[bytes, int] | None:
    rng = random.Random(seed)
    pool = list(corpus or [])
    deadline = time.monotonic() + budget_s
    execs = 0
    while time.monotonic() < deadline and (max_execs is None or execs < max_execs):
        execs += 1
        if pool and rng.random() < 0.5:
            base, cap = rng.choice(pool)
            data, cap = _mutate(rng, base, tokens), rng.choice([cap, rng.choice(CAPS)])
        else:
            data, cap = _random_input(rng)
        v = judge.check_witness(c_wasm, rust_wasm, data, cap)
        if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            return shrink(c_wasm, rust_wasm, data, cap), cap
        if v.code == judge.NO_DIVERGENCE and len(pool) < 256:
            pool.append((data, cap))
    return None
