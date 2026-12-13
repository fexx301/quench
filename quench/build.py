"""Compile the C reference and miner Rust to WASM.

C: clang (pinned, from the ziglang wheel) for wasm32 with the full UBSan set in trap mode (no runtime), so undefined
behaviour (overflow, bad shifts, out-of-bounds indexing, null, misalignment...) becomes a WASM trap.
Rust: the miner's code is compiled as an rlib under `-F unsafe_code` (cannot be re-allowed),
then linked behind a validator-owned shim that owns all memory access.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

CACHE = Path(__file__).resolve().parent.parent / ".cache" / "wasm"
MAX_CACHE_FILES = 2048
MAX_SOURCE_BYTES = 256 * 1024        # 256 KiB ceiling against mega-source DoS
MAX_WASM_BYTES = 1024 * 1024         # 1 MiB compiled binary ceiling
COMPILE_TIMEOUT_S = 30               # normal compiles take 0.08-0.4 s; caps compile-bomb stalls
WASM_STACK_BYTES = 131_072           # 128 KiB (2 pages) instead of rustc's 1 MiB default (8.5x smaller WASM RAM)

# Submissions are compiled on the judge's machine, so anything that reads host files or the environment at
# compile time is refused before the compiler runs. Comments are scanned too (prevents lexer-mismatch hiding),
# while requiring macro/path/import context (`!`, `::`, `as`, `use`) so benign identifiers like `let env = 1;`
# or comments like `// include trailing byte` are not falsely rejected.
_BANNED_MACROS = r"(?:include|include_str|include_bytes|env|option_env|asm|global_asm)"
FORBIDDEN_RUST = re.compile(
    r"(?:\b(?:r#)?" + _BANNED_MACROS + r"\s*(?:!|::|\bas\b))"
    r"|(?:::\s*(?:r#)?" + _BANNED_MACROS + r"\b)"
    r"|(?:\buse\s+[^;]*\b(?:r#)?" + _BANNED_MACROS + r"\b)"
    r"|#\s*!?\s*\[\s*path\b"
    r"|\bmod\s+(?:r#)?\w+\s*;"
    r"|\bextern\s+crate\b"
)
FORBIDDEN_C = re.compile(
    r"\b(include|include_next|embed|import|pragma|_Pragma|__has_include|__has_include_next|__has_embed)\b|%:|\?\?="
)
# Precise rustc diagnostic classifier so syntax errors mentioning a variable named `my_unsafe`
# are reported as COMPILE_FAILED rather than misclassified as UNSAFE_RUST_REJECTED.
UNSAFE_DIAG = re.compile(
    r"error\[E0453\]|forbid\(unsafe_code\)|`unsafe_code`|"
    r"usage of an `unsafe`|unsafe\s+(?:block|function|trait|impl|extern)|"
    r"declaration of a `no_mangle`|declaration of a function with `export_name`|`link_section`"
)

# Pinned C compiler: the clang inside the `ziglang` wheel (same build on macOS and Linux), so every
# validator compiles the C reference to the same WASM. Pinned in pyproject.toml.
ZIG = "0.17.1"


@lru_cache(maxsize=None)
def _zig_cc() -> tuple[str, ...]:
    """Resolve the bundled `zig` binary directly to avoid spawning an extra Python interpreter per compile."""
    try:
        import ziglang
        zig_bin = Path(ziglang.__file__).resolve().parent / "zig"
        if zig_bin.is_file() and os.access(zig_bin, os.X_OK):
            return (str(zig_bin), "cc", "--target=wasm32-freestanding")
    except Exception:
        pass
    return (sys.executable, "-m", "ziglang", "cc", "--target=wasm32-freestanding")


# Kept for backwards compatibility with any external script inspecting `build.CC`.
CC = list(_zig_cc())

# Every UBSan check that works without a runtime, plus local-bounds (accesses past a known-size object).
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
    def __init__(self, unsafe: bool, log: str, forbidden: bool = False):
        super().__init__(log)
        self.unsafe = unsafe
        self.log = log
        self.forbidden = forbidden


def screen(src: str, lang: str) -> None:
    """Raise CompileError(forbidden=True) if `src` is oversized or could read host files/env at compile time."""
    if not isinstance(src, str):
        raise CompileError(False, "error: submission source must be text")
    if len(src.encode("utf-8", errors="ignore")) > MAX_SOURCE_BYTES:
        raise CompileError(False, f"error: source exceeds {MAX_SOURCE_BYTES} byte limit")
    flat = re.sub(r"\\\r?\n", "", src)  # C line splices could break a directive across lines
    m = (FORBIDDEN_RUST if lang == "rust" else FORBIDDEN_C).search(flat)
    if m:
        raise CompileError(False, f"forbidden in submissions: `{m.group(0)}` (reads host files or environment)", True)


def _rlimits():
    """Apply hard CPU and output-file-size limits to untrusted compiler child processes."""
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (COMPILE_TIMEOUT_S, COMPILE_TIMEOUT_S))
        resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024, 64 * 1024 * 1024))
        if platform.system() == "Linux":
            resource.setrlimit(resource.RLIMIT_AS, (2 * 1024 * 1024 * 1024, 2 * 1024 * 1024 * 1024))
    except (OSError, ValueError):
        pass


@lru_cache(maxsize=None)
def _bwrap() -> str | None:
    """Detect bubblewrap on Linux for read-only, no-network compiler sandboxing."""
    if platform.system() != "Linux" or os.environ.get("QUENCH_NO_BWRAP"):
        return None
    bw = shutil.which("bwrap")
    if not bw:
        return None
    try:
        r = subprocess.run([bw, "--ro-bind", "/", "/", "--unshare-net", "--", "/bin/true"],
                           capture_output=True, timeout=5)
        return bw if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _wrap_sandbox(cmd: list[str], d: Path, zig_cache: Path) -> list[str]:
    bw = _bwrap()
    if not bw:
        return cmd
    zig_cache.mkdir(parents=True, exist_ok=True)
    args = [bw, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--bind", str(d), str(d), "--bind", str(zig_cache), str(zig_cache),
            "--unshare-net", "--die-with-parent"]
    # Mask sensitive directories so even a zero-day compiler escape cannot read keys or secrets.
    for secret_dir in (Path.home() / ".bittensor", Path("/etc/quench")):
        if secret_dir.exists():
            args += ["--tmpfs", str(secret_dir)]
    return [*args, "--", *cmd]


def _run(cmd: list[str], d: Path, **kw) -> subprocess.CompletedProcess:
    """Run a compiler with an empty environment, no stdin, OS sandbox (Linux bwrap), rlimits, and timeout."""
    zig_cache = CACHE.parent / "zig"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(d), "TMPDIR": str(d), "LANG": "C",
           "ZIG_GLOBAL_CACHE_DIR": str(zig_cache), "ZIG_LOCAL_CACHE_DIR": str(d / "zig")}
    full_cmd = _wrap_sandbox(cmd, d, zig_cache)
    try:
        return subprocess.run(full_cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=COMPILE_TIMEOUT_S, cwd=d, preexec_fn=_rlimits, **kw)
    except subprocess.TimeoutExpired:
        raise CompileError(False, f"error: compilation exceeded {COMPILE_TIMEOUT_S} s") from None


@lru_cache(maxsize=None)
def _sysroot() -> str:
    # resolved once with the normal environment (rustup + rust-toolchain.toml), then called directly
    return subprocess.check_output(["rustc", "--print", "sysroot"], text=True,
                                   cwd=Path(__file__).resolve().parent.parent).strip()


@lru_cache(maxsize=None)
def _rustc_version() -> str:
    return subprocess.check_output([_rustc(), "--version"], text=True).strip()


def _rustc() -> str:
    return str(Path(_sysroot(), "bin", "rustc"))


def _rust_lld() -> str:
    return str(next(Path(_sysroot(), "lib/rustlib").glob("*/bin/rust-lld")))


def _prune_cache() -> None:
    try:
        files = list(CACHE.glob("*.wasm"))
        if len(files) <= MAX_CACHE_FILES:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for p in files[: len(files) - int(MAX_CACHE_FILES * 0.8)]:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def _cached(kind: str, src: str, make) -> bytes:
    key = hashlib.sha256(f"{kind}\0{src}".encode()).hexdigest()
    path = CACHE / f"{key}.wasm"
    if path.exists():
        return path.read_bytes()
    wasm = make()
    if len(wasm) > MAX_WASM_BYTES:
        raise CompileError(False, f"error: compiled WASM ({len(wasm)} B) exceeds {MAX_WASM_BYTES} B limit")
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(wasm)
    os.replace(tmp, path)  # atomic: parallel compiles of the same source never see a half-written file
    _prune_cache()
    return wasm


def compile_c(src: str) -> bytes:
    """C reference with UBSan traps. `src` must define `int32_t target(const uint8_t*, uint32_t, uint8_t*, uint32_t)`."""
    screen(src, "c")
    full = "#include <stdint.h>\n" + src + C_HARNESS

    def make() -> bytes:
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "ref.c").write_text(full)
            r = _run([*_zig_cc(), "-mbulk-memory", "-O2", "-nostdlib",  # memset -> memory.fill
                      *UBSAN, "-c", str(d / "ref.c"), "-o", str(d / "ref.o")], d)
            if r.returncode:
                raise CompileError(False, r.stderr[-2000:])
            r = _run([_rust_lld(), "-flavor", "wasm", "--no-entry", "--export-dynamic",
                      f"-zstack-size={WASM_STACK_BYTES}",
                      str(d / "ref.o"), "-o", str(d / "ref.wasm")], d)
            if r.returncode:
                raise RuntimeError(f"wasm link failed: {r.stderr[-2000:]}")
            return (d / "ref.wasm").read_bytes()

    return _cached(f"c-zig{ZIG}-stk{WASM_STACK_BYTES}-{' '.join(UBSAN)}", full, make)


def compile_rust(src: str) -> bytes:
    """Miner Rust. `src` must be `#![no_std]` and define `pub fn target(&[u8], &mut [u8]) -> i32`.
    Raises CompileError(unsafe=True) when rustc refuses `unsafe`, CompileError(forbidden=True) when the
    source could read host files or the environment (screen())."""
    screen(src, "rust")
    shim_hash = hashlib.sha256(RUST_SHIM.encode()).hexdigest()[:12]

    def make() -> bytes:
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "submission.rs").write_text(src)
            (d / "shim.rs").write_text(RUST_SHIM)
            common = [_rustc(), "--edition=2021", "--target=wasm32-unknown-unknown", "-C", "opt-level=2",
                      "-C", "embed-bitcode=no", "-C", "panic=abort", "-C", "debuginfo=0",
                      "--remap-path-prefix", f"{d}=/quench"]
            r = _run(common + ["--crate-type=rlib", "--crate-name=miner_crate", "-F", "unsafe_code",
                               str(d / "submission.rs"), "-o", str(d / "libminer_crate.rlib")], d)
            if r.returncode:
                raise CompileError(bool(UNSAFE_DIAG.search(r.stderr)), r.stderr[-2000:])
            r = _run(common + ["--crate-type=cdylib", "-C", "strip=symbols",
                               "-C", f"link-arg=-zstack-size={WASM_STACK_BYTES}",
                               "--extern", f"miner_crate={d / 'libminer_crate.rlib'}",
                               str(d / "shim.rs"), "-o", str(d / "out.wasm")], d)
            if r.returncode:
                raise CompileError(False, r.stderr[-2000:])
            return (d / "out.wasm").read_bytes()

    return _cached(f"rust-{_rustc_version()}-{shim_hash}-stk{WASM_STACK_BYTES}", src, make)


def check_c_asan(src: str, data: bytes, cap: int = 4096) -> bool | None:
    """Optional native AddressSanitizer + UBSan oracle on one input (catches heap/adjacent-buffer
    pointer over-reads that WASM local-bounds cannot see). Returns True if ASan/UBSan traps (UB),
    False if C runs cleanly, or None if native clang/ASan is unavailable on this host."""
    clang = shutil.which("clang")
    if not clang:
        return None
    screen(src, "c")
    harness = (
        "#include <stdint.h>\n#include <stdlib.h>\n#include <string.h>\n#include <stdio.h>\n"
        + src
        + "\nint main(void) {\n"
        "  uint32_t n = 0, cap = 0;\n"
        "  if (fread(&n, 4, 1, stdin) != 1 || fread(&cap, 4, 1, stdin) != 1 || n > 4096 || cap > 4096) return 2;\n"
        "  uint8_t *in = (uint8_t *)malloc(n ? n : 1);\n"
        "  uint8_t *out = (uint8_t *)malloc(cap ? cap : 1);\n"
        "  if (n && fread(in, 1, n, stdin) != n) return 2;\n"
        "  (void)target(in, n, out, cap);\n"
        "  free(in); free(out); return 0;\n}\n"
    )
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        (d / "asan.c").write_text(harness)
        bin_p = d / "asan_bin"
        r = _run([clang, "-O1", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                  str(d / "asan.c"), "-o", str(bin_p)], d)
        if r.returncode != 0:
            return None
        payload = len(data).to_bytes(4, "little") + cap.to_bytes(4, "little") + data
        try:
            rr = subprocess.run([str(bin_p)], input=payload, capture_output=True, timeout=5,
                                env={"ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1",
                                     "UBSAN_OPTIONS": "halt_on_error=1"})
            return rr.returncode != 0
        except subprocess.TimeoutExpired:
            return True


def clear_cache() -> None:
    shutil.rmtree(CACHE, ignore_errors=True)
