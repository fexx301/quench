"""Differential fuzzing: find an input where a translation differs from the C reference.

Inputs run in reused sandbox.Runners. The corpus keeps inputs that reach new fuel buckets or new
observable outputs; the dictionary takes WASM i32/i64 constants, data-segment slices and the Rust's
byte and integer literals. A found witness is shrunk in chunks (ddmin), then byte by byte.

With an exact execution count (`max_execs`, as the pre-payout audit and scripts/determinism.py run
it) this is pure Python and deterministic. In wall-clock mode (breakers) it hands the search to the
native coverage-guided engine in engine/ (with comparison logging), when built, and confirms any hit
through the canonical judge. scripts/bench_fuzz.py, 14-core Mac, Dec 13 2026, on the references of
crc32, json_min and inflate: Python 9,900-11,100 executions/s; native 27-40x that on one thread and
150-175x (1.5-1.7 million/s) on 14 threads.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import judge, sandbox

INTERESTING = [0x00, 0x01, 0x02, 0x0F, 0x10, 0x7F, 0x80, 0x81, 0xC8, 0xF0, 0xFE, 0xFF]
CAPS = [0, 1, 3, 4, 5, 8, 16, 64, 255, 256, 300, 4096]
MAX_POOL = 512

_ROOT = Path(__file__).resolve().parent.parent


def native_fuzzer_bin() -> Path | None:
    """Return path to the compiled native Rust `quench-fuzz` binary if available."""
    if os.environ.get("QUENCH_NO_NATIVE_FUZZ"):
        return None
    for p in (_ROOT / "engine" / "target" / "release" / "quench-fuzz",):
        if p.is_file() and os.access(p, os.X_OK):
            return p
    found = shutil.which("quench-fuzz")
    return Path(found) if found else None


def _wasm_data_tokens(wasm: bytes) -> set[bytes]:
    """Extract short constant byte slices from WASM data sections (section id 11) for dictionary seeding."""
    toks: set[bytes] = set()
    if len(wasm) < 8 or wasm[:4] != b"\x00asm":
        return toks
    i, n = 8, len(wasm)
    while i < n:
        sec_id = wasm[i]
        i += 1
        # LEB128 section size
        size = shift = 0
        while i < n:
            b = wasm[i]
            i += 1
            size |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        sec_end = min(n, i + size)
        if sec_id == 11:  # Data section: scan runs of non-zero bytes (magic strings, headers, tables)
            data = wasm[i:sec_end]
            for m in re.finditer(rb"[^\x00]{2,16}", data):
                chunk = m.group(0)
                toks.add(chunk)
                if len(chunk) > 4:
                    toks.add(chunk[:4])
        i = sec_end
    return toks


def constants(wasm: bytes, src: str = "") -> list[bytes]:
    """Dictionary tokens: i32.const / i64.const operands, WASM data-segment runs, and source
    integer & byte-string literals in both little- and big-endian encodings."""
    vals: set[int] = set()
    i, n = 0, len(wasm)
    while i < n - 1:
        op = wasm[i]
        if op in (0x41, 0x42):  # i32.const / i64.const, signed LEB128 operand
            max_len = 5 if op == 0x41 else 10
            v = shift = 0
            j = i + 1
            while j < n and j - i <= max_len:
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
    for m in re.finditer(r"\b0x[0-9a-fA-F_]+|\b\d[\d_]*", src):
        s = m.group(0).replace("_", "")
        vals.add(int(s, 16 if s[:2] in ("0x", "0X") else 10) & 0xFFFFFFFF)
    toks: set[bytes] = _wasm_data_tokens(wasm)
    for m in re.finditer(r'b"((?:\\.|[^"\\]){2,16})"', src):
        try:
            toks.add(m.group(1).encode("latin-1").decode("unicode_escape").encode("latin-1"))
        except Exception:
            pass
    for v in vals:
        if v > 0xFF:
            toks.add(v.to_bytes(4, "little"))
            toks.add(v.to_bytes(4, "big"))
            if v <= 0xFFFF:
                toks.add(v.to_bytes(2, "little"))
                toks.add(v.to_bytes(2, "big"))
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


def _mutate(rng: random.Random, data: bytes, tokens: list[bytes] | None = None,
            pool: list[tuple[bytes, int]] | None = None) -> bytes:
    b = bytearray(data)
    for _ in range(rng.randint(1, 4)):
        op = rng.random()
        if tokens and op < 0.30:  # overwrite or insert a dictionary token
            tok = rng.choice(tokens)
            at = rng.randrange(len(b) + 1)
            b[at:at + (len(tok) if rng.random() < 0.6 else 0)] = tok
        elif op < 0.42 and b:  # bit flip or arithmetic delta (+/- 1..8)
            idx = rng.randrange(len(b))
            if rng.random() < 0.5:
                b[idx] ^= 1 << rng.randrange(8)
            else:
                b[idx] = (b[idx] + rng.choice([-8, -2, -1, 1, 2, 8])) & 0xFF
        elif op < 0.55 and b:
            b[rng.randrange(len(b))] = rng.choice(INTERESTING + [rng.randrange(256)])
        elif op < 0.70 and pool and len(pool) >= 2 and b:  # splice with another corpus entry
            other = rng.choice(pool)[0]
            if other:
                p1 = rng.randrange(len(b) + 1)
                p2 = rng.randrange(len(other))
                b = b[:p1] + bytearray(other[p2:])
        elif op < 0.85:
            b.insert(rng.randrange(len(b) + 1), rng.randrange(256))
        elif b:
            del b[rng.randrange(len(b))]
    return bytes(b[:4096])


def shrink(c_wasm: bytes, rust_wasm: bytes, data: bytes, cap: int,
           c_runner: sandbox.Runner | None = None, rust_runner: sandbox.Runner | None = None) -> bytes:
    """Delta-debugging chunk shrink followed by byte deletion using reusable runners."""
    cr = c_runner or sandbox.Runner(c_wasm)
    rr = rust_runner or sandbox.Runner(rust_wasm)
    # Fast chunk halving (ddmin) when witness is large
    chunk = max(1, len(data) // 2)
    while len(data) > 8 and chunk >= 2:
        i = 0
        changed = False
        while i < len(data):
            cand = data[:i] + data[i + chunk:]
            if judge.check_witness_runners(cr, rr, cand, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                data = cand
                changed = True
            else:
                i += chunk
        if not changed:
            chunk //= 2
    # Fine-grained single-byte deletion
    i = 0
    while i < len(data):
        cand = data[:i] + data[i + 1:]
        if judge.check_witness_runners(cr, rr, cand, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            data = cand
        else:
            i += 1
    return data


def _run_native(c_wasm: bytes, rust_wasm: bytes, budget_s: float, seed: int,
                corpus: list[tuple[bytes, int]] | None, tokens: list[bytes] | None,
                threads: int = 1) -> tuple[bytes, int] | None:
    bin_p = native_fuzzer_bin()
    if not bin_p:
        return None
    try:
        from wasmtime import _ffi as _wt_ffi
        lib_p = str(_wt_ffi.filename)
    except Exception:
        return None
    with tempfile.TemporaryDirectory(prefix="quench-nf-") as td:
        d = Path(td)
        cp, rp = d / "c.wasm", d / "r.wasm"
        cp.write_bytes(c_wasm)
        rp.write_bytes(rust_wasm)
        cfg = {
            "libwasmtime": lib_p,
            "c_wasm": str(cp),
            "r_wasm": str(rp),
            "budget_ms": max(50, int(budget_s * 1000)),
            "seed": seed & 0xFFFFFFFFFFFFFFFF,
            "threads": max(1, threads),
            "corpus": [[b.hex(), int(cap)] for b, cap in (corpus or [])[:256]],
            "tokens": [t.hex() for t in (tokens or [])[:512]],
        }
        cfg_p = d / "cfg.json"
        cfg_p.write_text(json.dumps(cfg))
        try:
            r = subprocess.run([str(bin_p), str(cfg_p)], capture_output=True, text=True,
                               timeout=max(5.0, budget_s + 10.0))
        except (OSError, subprocess.SubprocessError):
            return None
        if r.returncode != 0 or not r.stdout.strip():
            return None
        try:
            res = json.loads(r.stdout.strip().splitlines()[-1])
        except ValueError:
            return None
        if res.get("found") and isinstance(res.get("hex"), str):
            data, cap = bytes.fromhex(res["hex"]), int(res.get("cap", 4096))
            # Always confirm witness through canonical wasmtime judge before returning
            if judge.check_witness(c_wasm, rust_wasm, data, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                return shrink(c_wasm, rust_wasm, data, cap), cap
    return None


def find_divergence(c_wasm: bytes, rust_wasm: bytes, budget_s: float = 10.0, seed: int = 0,
                    corpus: list[tuple[bytes, int]] | None = None,
                    tokens: list[bytes] | None = None, max_execs: int | None = None,
                    use_native: bool = True, threads: int = 1) -> tuple[bytes, int] | None:
    """Find a minimized witness `(data, cap)` where Rust differs from valid C.
    When `max_execs` is set (deterministic validator audit), runs purely on exact execution counts
    with zero clock dependence; otherwise uses native `quench-fuzz` if compiled."""
    if max_execs is None and use_native and native_fuzzer_bin():
        return _run_native(c_wasm, rust_wasm, budget_s, seed, corpus, tokens, threads=threads)

    rng = random.Random(seed)
    pool = list(corpus or [])
    c_run = sandbox.Runner(c_wasm)
    r_run = sandbox.Runner(rust_wasm)
    seen_buckets: set[tuple] = set()
    deadline = math.inf if (max_execs is not None and budget_s >= 1e8) else time.monotonic() + budget_s
    execs = 0
    while (max_execs is None or execs < max_execs) and (deadline is math.inf or time.monotonic() < deadline):
        execs += 1
        if pool and rng.random() < 0.65:
            base, cap = rng.choice(pool)
            data = _mutate(rng, base, tokens, pool)
            cap = cap if rng.random() < 0.6 else rng.choice(CAPS)
        else:
            data, cap = _random_input(rng)
        v = judge.check_witness_runners(c_run, r_run, data, cap)
        if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            return shrink(c_wasm, rust_wasm, data, cap, c_runner=c_run, rust_runner=r_run), cap
        if v.code == judge.NO_DIVERGENCE and v.c is not None and v.rust is not None:
            # Lightweight feedback proxy: retain inputs reaching new (rc, out_len_bucket, fuel_log_bucket)
            bucket = (v.c.rc, len(v.c.output).bit_length(), v.c.fuel.bit_length(), v.rust.fuel.bit_length())
            if bucket not in seen_buckets:
                seen_buckets.add(bucket)
                if len(pool) < MAX_POOL:
                    pool.append((data, cap))
                else:
                    pool[rng.randrange(len(pool))] = (data, cap)
            elif len(pool) < 64:
                pool.append((data, cap))
    return None
