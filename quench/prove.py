"""Break a translation or prove it: every input of up to N bytes, at every output capacity.

The engine is prover/, a Rust crate with no dependencies. It runs both compiled modules on all inputs at once, as a
circuit, and asks for one input on which the C is defined and the Rust differs. The answer is that input, or a proof
that none exists. Finding a proof takes a search. Checking one is a replay, usually a few milliseconds.

What a proof covers: these two exact WebAssembly modules, inputs up to its length, and the harness in build.py. It
says nothing about longer inputs, nor about inputs on which the C traps as undefined.
"""
from __future__ import annotations

import base64
import json
import os
import platform
import resource
import subprocess
import tempfile
import time
import zlib
from functools import lru_cache
from pathlib import Path

from . import build

CRATE = Path(__file__).resolve().parent.parent / "prover"
MAX_PROOF_BYTES = 16_000_000
_RAM = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
MEMORY_BYTES = min(3 << 30, _RAM * 3 // 10)  # for one prover. It fails rather than take the machine down
GATES = min(1 << 22, _RAM // 4000)           # the largest circuit worth starting here, at about 310 bytes a gate


@lru_cache(maxsize=1)
def binary() -> Path:
    """The prover, built on first use and again when its source changes. rustup, which every compile here needs, has cargo."""
    path = CRATE / "target" / "release" / "quench-prove"
    newest = max(f.stat().st_mtime for f in (CRATE / "Cargo.toml", CRATE / "Cargo.lock", *(CRATE / "src").glob("*.rs")))
    if not path.is_file() or path.stat().st_mtime < newest:
        r = subprocess.run(["cargo", "build", "--release", "--locked", "--offline", "--manifest-path", str(CRATE / "Cargo.toml")],
                           capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise FileNotFoundError(f"could not build the prover: {r.stderr[-500:]}")
        path.touch()  # cargo leaves an unchanged result alone, and it is current now
    return path


def built() -> bool:
    try:
        return bool(binary())
    except (OSError, subprocess.SubprocessError):
        return False


def _run(command: str, c_wasm: bytes, rust_wasm: bytes, *args: str, files: dict[str, bytes] | None = None,
         timeout: float = 60, nice: int = 0) -> tuple[list, dict[str, bytes]]:
    """Run the engine in a private folder. `{name}` in args is a file there. Returns its JSON lines and those files."""
    files = files or {}

    def limits():
        os.nice(nice)
        if platform.system() == "Linux":
            resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))

    with tempfile.TemporaryDirectory(prefix="quench-prove-") as t:
        d = Path(t)
        for name, data in {"c.wasm": c_wasm, "rust.wasm": rust_wasm, **files}.items():
            (d / name).write_bytes(data)
        cmd = [str(binary()), command, "c.wasm", "rust.wasm", *args]
        r = subprocess.run(cmd, cwd=d, capture_output=True, text=True, timeout=timeout, preexec_fn=limits)
        rows = [json.loads(line) for line in r.stdout.splitlines()]
        if r.returncode not in (0, 1) or not rows and command != "eval":
            why = rows[-1].get("why") if rows and isinstance(rows[-1], dict) else r.stderr[-300:]
            raise ValueError(why or f"prover exited with {r.returncode}")
        return rows, {p.name: p.read_bytes() for p in d.iterdir() if p.name == "proof"}


def _lines(examples) -> bytes:
    return "".join(f"{d.hex() or '-'} {cap}\n" for d, cap in examples).encode()


def search(c_wasm: bytes, rust_wasm: bytes, length: int, seconds: float = 30, examples=(), effort: int | None = None,
           gates: int = GATES, nice: int = 0) -> dict:
    """{"result": "proved", "proof": bytes}, {"result": "broken", "hex", "cap"} or {"result": "stopped", "why"}.
    `effort` (millions of steps) and `gates` stop every machine at the same place, so validators that fix both agree."""
    limit = ("--effort", str(effort)) if effort else ()
    try:
        rows, out = _run("prove", c_wasm, rust_wasm, "--bytes", str(length), "--seconds", str(max(1, int(seconds))), *limit,
                         "--gates", str(gates), "--examples", "examples", "--out", "proof", files={"examples": _lines(examples)},
                         timeout=seconds * 3 + 30, nice=nice)
    except (ValueError, subprocess.TimeoutExpired) as e:  # out of memory, or a program it cannot model
        return {"result": "stopped", "why": str(e), "bytes": length}
    if rows[-1]["result"] != "proved":
        return rows[-1]
    if len(out["proof"]) > MAX_PROOF_BYTES:  # true, but nobody would accept it
        return rows[-1] | {"result": "stopped", "why": "proof too large"}
    return rows[-1] | {"proof": out["proof"]}


def needed(c_wasm: bytes, rust_wasm: bytes, library: bytes, tests) -> dict:
    """{"needed": the operations of a translation that its tests need, for each function that `library` does not have too, "origins": a label for each, by what it
    was computed from, "tests": how many it passes, "steps"}
    (prover/src/needed.rs). ValueError if the module holds something that the engine does not read, like SIMD, or is too slow to read."""
    rows, _ = _run("needed", c_wasm, rust_wasm, "--library", "library", "--examples", "examples",
                   files={"library": library, "examples": _lines(tests)}, timeout=600)  # it stops by itself after counted steps, long before
    return rows[-1]


def climb(c_wasm: bytes, rust_wasm: bytes, lengths, examples=(), seconds: float = 30, effort: int | None = None,
          gates: int = GATES, start: int = 0) -> tuple[dict | None, tuple[bytes, int] | None]:
    """Prove longer and longer inputs until two lengths in a row are too hard, one breaks, or `seconds` are up. `effort` is
    per length. One hard length is no reason to stop: the next can be easier, and its proof covers both.
    Returns (the longest proof or None, a witness (input, cap) or None)."""
    best, end, failed = None, time.monotonic() + seconds, 0
    for n in lengths:
        if n <= start:
            continue
        r = search(c_wasm, rust_wasm, n, seconds=end - time.monotonic(), examples=examples, effort=effort, gates=gates)
        if r["result"] == "broken":
            return best, (bytes.fromhex(r["hex"]), min(r["cap"], 4096))
        failed = 0 if r["result"] == "proved" else failed + 1
        if failed == 2 or time.monotonic() > end:
            break
        best = r if r["result"] == "proved" else best
    return best, None


def pack(proof: bytes) -> str:
    return base64.b64encode(zlib.compress(proof, 9)).decode()


def unpack(text: str) -> bytes:
    """Undo pack() on untrusted text, without letting a small reply inflate past the size limit."""
    proof = zlib.decompressobj().decompress(base64.b64decode(text, validate=True), MAX_PROOF_BYTES + 1)
    if len(proof) > MAX_PROOF_BYTES:
        raise ValueError("proof too large")
    return proof


def check(c_wasm: bytes, rust_wasm: bytes, proof: bytes) -> dict:
    """What the proof establishes about these two modules. Raises ValueError if it does not hold."""
    if len(proof) > MAX_PROOF_BYTES:
        raise ValueError("proof too large")
    rows, _ = _run("check", c_wasm, rust_wasm, "proof", files={"proof": proof})
    return rows[-1]


def sweep(c_wasm: bytes, rust_wasm: bytes, examples, width: int = 4, seconds: float = 60, each: float = 2,
          part: int = 0, parts: int = 1) -> dict:
    """Longer inputs than climb() reaches: in each example, let every stretch of `width` bytes be anything, one at a time.
    `parts` processes can share the work, each with its own `part`.
    {"result": "swept", "proved", "stopped", "skipped", "proofs": bytes} or {"result": "broken", "hex", "cap"}."""
    rows, out = _run("sweep", c_wasm, rust_wasm, "--examples", "examples", "--width", str(width), "--seconds", str(max(1, int(seconds))),
                     "--each", str(max(1, int(each))), "--part", str(part), "--parts", str(parts), "--out", "proof", files={"examples": _lines(examples)}, timeout=seconds + 60 * each)
    return rows[-1] | ({"proofs": out["proof"]} if rows[-1]["result"] == "swept" else {})


def check_all(c_wasm: bytes, rust_wasm: bytes, proofs: bytes) -> list[dict]:
    """What each proof in a file from sweep() establishes. Raises ValueError if any does not hold."""
    return _run("check", c_wasm, rust_wasm, "proof", files={"proof": proofs}, timeout=300)[0] if proofs else []


def check_source(c_src: str, rust_src: str, proof: bytes) -> dict:
    """As a validator does it: compile both sides here, then check."""
    return check(build.compile_c(c_src), build.compile_rust(rust_src), proof)


def evaluate(c_wasm: bytes, rust_wasm: bytes, length: int, inputs) -> list:
    """What the circuit says both programs do on concrete inputs, to compare with the real sandbox. None is a trap."""
    rows, _ = _run("eval", c_wasm, rust_wasm, "--bytes", str(length), "--examples", "examples", files={"examples": _lines(inputs)}, timeout=120)
    return rows
