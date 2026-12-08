"""Compile the C reference and miner Rust to WASM.

C: clang (pinned, from the ziglang wheel) for wasm32 with the full UBSan set in trap mode (no runtime), so undefined
behaviour (overflow, bad shifts, out-of-bounds indexing, null, misalignment...) becomes a WASM trap.
Rust: the miner's code is compiled as an rlib under `-F unsafe_code` (cannot be re-allowed),
then linked behind a validator-owned shim that owns all memory access.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

CACHE = Path(__file__).resolve().parent.parent / ".cache" / "wasm"

# Pinned C compiler: the clang inside the `ziglang` wheel (same build on macOS and Linux), so every
# validator compiles the C reference to the same WASM. Pinned in pyproject.toml.
ZIG = "0.17.1"
CC = [sys.executable, "-m", "ziglang", "cc", "--target=wasm32-freestanding"]
# Every UBSan check that works without a runtime, plus local-bounds (accesses past a known-size object).
# shortcut: no ASan on wasm, so out-of-bounds pointer arithmetic into another object is not caught; add a
# native ASan replay of the witness if a family ever passes raw pointers between objects.
UBSAN = ["-fsanitize=undefined,local-bounds", "-fsanitize-trap=all"]
# One ABI for every task: target(input, out) -> rc. rc >= 0 means out[..rc] is the output.
C_HARNESS = r"""
static uint8_t g_in[4096], g_out[4096];
__attribute__((export_name("in_ptr"))) uint8_t *in_ptr(void) { return g_in; }
__attribute__((export_name("out_ptr"))) uint8_t *out_ptr(void) { return g_out; }
__attribute__((export_name("run_case"))) int32_t run_case(uint32_t len, uint32_t cap) {
    if (len > 4096 || cap > 4096) return -99;
    return target(g_in, len, g_out, cap);
}
"""

RUST_SHIM = r"""
#![no_std]
extern crate miner_crate;
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! { core::arch::wasm32::unreachable() }
static mut G_IN: [u8; 4096] = [0; 4096];
static mut G_OUT: [u8; 4096] = [0; 4096];
#[unsafe(no_mangle)] pub extern "C" fn in_ptr() -> *mut u8 { core::ptr::addr_of_mut!(G_IN) as *mut u8 }
#[unsafe(no_mangle)] pub extern "C" fn out_ptr() -> *mut u8 { core::ptr::addr_of_mut!(G_OUT) as *mut u8 }
#[unsafe(no_mangle)] pub extern "C" fn run_case(len: u32, cap: u32) -> i32 {
    let (n, c) = (len as usize, cap as usize);
    if n > 4096 || c > 4096 { return -99; }
    let input = unsafe { core::slice::from_raw_parts(core::ptr::addr_of!(G_IN) as *const u8, n) };
    let out = unsafe { core::slice::from_raw_parts_mut(core::ptr::addr_of_mut!(G_OUT) as *mut u8, c) };
    miner_crate::target(input, out)
}
"""


class CompileError(Exception):
    def __init__(self, unsafe: bool, log: str):
        super().__init__(log)
        self.unsafe = unsafe
        self.log = log


@lru_cache(maxsize=None)
def _rust_lld() -> str:
    sysroot = subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip()
    return str(next(Path(sysroot, "lib/rustlib").glob("*/bin/rust-lld")))


def _cached(kind: str, src: str, make) -> bytes:
    key = hashlib.sha256(f"{kind}\0{src}".encode()).hexdigest()
    path = CACHE / f"{key}.wasm"
    if path.exists():
        return path.read_bytes()
    wasm = make()
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wasm)
    return wasm


def compile_c(src: str) -> bytes:
    """C reference with UBSan traps. `src` must define `int32_t target(const uint8_t*, uint32_t, uint8_t*, uint32_t)`."""
    full = "#include <stdint.h>\n" + src + C_HARNESS

    def make() -> bytes:
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "ref.c").write_text(full)
            subprocess.run([*CC, "-mbulk-memory", "-O2", "-nostdlib",  # memset -> memory.fill
                            *UBSAN, "-c", str(d / "ref.c"), "-o", str(d / "ref.o")],
                           check=True, capture_output=True)
            r = subprocess.run([_rust_lld(), "-flavor", "wasm", "--no-entry", "--export-dynamic",
                                str(d / "ref.o"), "-o", str(d / "ref.wasm")], capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError(f"wasm link failed: {r.stderr[-2000:]}")
            return (d / "ref.wasm").read_bytes()

    return _cached(f"c-zig{ZIG}-{' '.join(UBSAN)}", full, make)  # key includes compiler and flags


def compile_rust(src: str) -> bytes:
    """Miner Rust. `src` must be `#![no_std]` and define `pub fn target(&[u8], &mut [u8]) -> i32`.
    Raises CompileError(unsafe=True) when rustc refuses `unsafe`.
    shortcut: rustc runs on the host, so include_bytes!/include_str! can read host files at
    compile time; move compilation into a no-network, read-only sandbox before mainnet."""

    def make() -> bytes:
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "submission.rs").write_text(src)
            (d / "shim.rs").write_text(RUST_SHIM)
            common = ["rustc", "--edition=2021", "--target=wasm32-unknown-unknown", "-C", "opt-level=2",
                      "-C", "panic=abort", "-C", "debuginfo=0", "--remap-path-prefix", f"{d}=/quench"]
            r = subprocess.run(common + ["--crate-type=rlib", "--crate-name=miner_crate", "-F", "unsafe_code",
                                         str(d / "submission.rs"), "-o", str(d / "libminer_crate.rlib")],
                               capture_output=True, text=True)
            if r.returncode:
                raise CompileError("unsafe" in r.stderr, r.stderr[-2000:])
            subprocess.run(common + ["--crate-type=cdylib", "-C", "strip=symbols",
                                     "--extern", f"miner_crate={d / 'libminer_crate.rlib'}",
                                     str(d / "shim.rs"), "-o", str(d / "out.wasm")],
                           check=True, capture_output=True)
            return (d / "out.wasm").read_bytes()

    return _cached("rust", src, make)


def clear_cache() -> None:
    shutil.rmtree(CACHE, ignore_errors=True)
