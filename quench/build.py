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

CHECKOUT = Path(__file__).resolve().parent.parent
CACHE = CHECKOUT / ".cache" / "wasm"
MAX_CACHE_FILES = 2048
MAX_SOURCE_BYTES = 256 * 1024        # 256 KiB ceiling against mega-source DoS
MAX_WASM_BYTES = 1024 * 1024         # 1 MiB compiled binary ceiling
COMPILE_TIMEOUT_S = 30               # normal compiles take 0.08-0.4 s; caps compile-bomb stalls
WASM_STACK_BYTES = 131_072           # 128 KiB (2 pages) instead of rustc's 1 MiB default stack

# Submissions are compiled on the judge's machine, so anything that reads host files or the environment at
# compile time is refused before the compiler runs. Words that a translation never needs are refused wherever they stand.
# `include` and `env` can be harmless, as in `let env = 1;`, so for those reaches_out() reads the source as rustc does.
# The sandbox around the compiler (_wrap_sandbox) is the second line: there should be nothing to read.
_BANNED_MACROS = r"(?:include|include_str|include_bytes|env|option_env|asm|global_asm)"
FORBIDDEN_RUST = re.compile(
    r"\b(?:include_str|include_bytes|option_env|global_asm|naked_asm|asm)\b|\A\ufeff?#!(?!\s*\[)|"  # the last is a line that rustc skips
    r"(?:\b(?:r#)?" + _BANNED_MACROS + r"\s*(?:!|::|\bas\b))"
    r"|(?:::\s*(?:r#)?" + _BANNED_MACROS + r"\b)"
    r"|(?:\buse\s+[^;]*\b(?:r#)?" + _BANNED_MACROS + r"\b)"
    r"|#\s*!?\s*\[\s*path\b"
    r"|\bmod\s+(?:r#)?[^\W\d]\w*\s*;"
    r"|\bextern\s+crate\b"
)
FORBIDDEN_C = re.compile(
    r"\b(include|include_next|embed|import|pragma|_Pragma|__has_include|__has_include_next|__has_embed|asm|__asm|__asm__)\b|%:|\?\?[=/]"
)
_RUST_LEXEME = re.compile(r"""
    (?P<skip> \s+ | //[^\n]* )
  | (?P<raw> (?:br|cr|r) (?P<hashes>\#*) " )
  | (?P<text> [bc]?" (?: [^"\\] | \\[\s\S] )* " )
  | (?P<char> b?' (?: \\ (?: x[0-9a-fA-F]{2} | u\{[^}]*\} | [^\n] ) | [^\\'\n] ) ' )
  | (?P<word> (?:r\#)? [^\W\d]\w* )
  | (?P<other> [\s\S] )""", re.X)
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


def _rust_tokens(src: str) -> list[str]:
    """Words and single signs, without comments, which nest in Rust, and without the contents of literals."""
    out, i = [], 0
    while i < len(src):
        if src.startswith("/*", i):
            depth, i = 1, i + 2
            while depth and i < len(src):
                step = 1 if src.startswith("/*", i) else -1 if src.startswith("*/", i) else 0
                depth, i = depth + step, i + (2 if step else 1)
            continue
        m = _RUST_LEXEME.match(src, i)
        i = m.end()
        if m["raw"]:
            end = src.find('"' + m["hashes"], i)
            i = len(src) if end < 0 else end + 1 + len(m["hashes"])
        elif m["word"] or m["other"]:
            out.append((m["word"] or m["other"]).removeprefix("r#"))
    return out


def reaches_out(src: str) -> str | None:
    """What in this Rust could make the compiler read another file or its environment, if anything. A macro can put words together
    from pieces, so next to one the words themselves are refused."""
    t = _rust_tokens(src)
    macros, used = "macro_rules" in t or "macro" in t, False
    for k, word in enumerate(t):
        after = t[k + 1] if k + 1 < len(t) else ""
        used = word == "use" or used and word != ";"
        if word in ("include", "env") and (macros or used or after in ("!", "as") or t[k + 1:k + 3] == [":", ":"] or t[max(k - 2, 0):k] == [":", ":"]):
            return word
        if word == "mod" and (macros or next((x for x in t[k:] if x in "{;"), ";") == ";"):
            return "mod"
        if word == "extern" and after == "crate":
            return "extern crate"
        if word == "#" and after in ("[", "!"):
            depth = 0
            for x in t[k + 1:]:
                depth += {"[": 1, "]": -1}.get(x, 0)
                if x == "path":
                    return "path"
                if not depth and x == "]":
                    break
    return None


def screen(src: str, lang: str) -> None:
    """Raise CompileError(forbidden=True) if `src` is oversized or could read host files/env at compile time."""
    if not isinstance(src, str):
        raise CompileError(False, "error: submission source must be text")
    if len(src.encode("utf-8", errors="ignore")) > MAX_SOURCE_BYTES:
        raise CompileError(False, f"error: source exceeds {MAX_SOURCE_BYTES} byte limit")
    flat = re.sub(r"\\[ \t\f\v]*(?:\r\n|\n|\r)", "", src) if lang == "c" else src  # a C directive can be split across lines
    m = (FORBIDDEN_RUST if lang == "rust" else FORBIDDEN_C).search(flat)
    found = m[0] if m else reaches_out(src) if lang == "rust" else None
    if found:
        raise CompileError(False, f"forbidden in submissions: `{found}` (reads host files or environment)", True)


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
    ok = False
    if bw:
        try:
            ok = subprocess.run([bw, "--ro-bind", "/", "/", "--unshare-net", "--", "/bin/true"],
                                capture_output=True, timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    if not ok:  # say so once, loudly: compiles still run, with rlimits and an empty environment but no OS sandbox
        print("WARNING: bubblewrap " + ("can't start" if bw else "isn't installed") + "; compilers run without the "
              "OS sandbox (set QUENCH_NO_BWRAP=1 to silence)", file=sys.stderr, flush=True)
    return bw if ok else None


def _wrap_sandbox(cmd: list[str], d: Path, zig_cache: Path) -> list[str]:
    bw = _bwrap()
    if not bw:
        return cmd
    zig_cache.mkdir(parents=True, exist_ok=True)
    args = [bw, "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid", "--proc", "/proc"]
    # A compiler sees no home folder, no checkout with its round secrets, no other disk (under WSL, all of Windows is in /mnt) and no other
    # process. Only the compilers are put back.
    for hidden in (Path.home(), CHECKOUT, Path("/etc/quench"), Path("/mnt"), Path("/media")):
        if hidden.exists():
            args += ["--tmpfs", str(hidden)]
    for shown in _toolchains():
        args += ["--ro-bind", str(shown), str(shown)]
    args += ["--bind", str(d), str(d), "--bind", str(zig_cache), str(zig_cache), "--unshare-net", "--die-with-parent"]
    return [*args, "--", *cmd]


@lru_cache(maxsize=None)
def _toolchains() -> tuple[Path, ...]:
    """The folders of the two compilers, by the name we call them and by their real one."""
    rust, zig = Path(_rustc()), Path(_zig_cc()[0])
    folders = [f for tool, up in ((rust, 1), (zig, 0)) for f in (tool.parents[up], tool.resolve().parents[up])]
    if zig.name != "zig":  # started through Python
        folders += [Path(sys.prefix), Path(sys.base_prefix)]
    return tuple(dict.fromkeys(folders))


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
    from .c_adapter import prepare
    if not isinstance(src, str) or len(src.encode()) > MAX_SOURCE_BYTES:
        raise CompileError(False, "C source exceeds size limit")
    prefix, body = prepare(src)
    screen(body, "c")
    full = prefix + body + C_HARNESS

    def make() -> bytes:
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "ref.c").write_text(full)
            flags = ["-fno-builtin"] if "q_bound" in prefix else []
            r = _run([*_zig_cc(), "-mbulk-memory", *flags, "-O2", "-nostdlib",
                      *UBSAN, "-c", str(d / "ref.c"), "-o", str(d / "ref.o")], d)
            if r.returncode:
                raise CompileError(False, r.stderr[-2000:])
            # Strip debug data: it names this temporary folder, so one source would give different bytes every time.
            # Not -g0 above, which changes the code clang generates for some programs.
            r = _run([_rust_lld(), "-flavor", "wasm", "--no-entry", "--export-dynamic", "--strip-all",
                      f"-zstack-size={WASM_STACK_BYTES}",
                      str(d / "ref.o"), "-o", str(d / "ref.wasm")], d)
            if r.returncode:
                raise RuntimeError(f"wasm link failed: {r.stderr[-2000:]}")
            return (d / "ref.wasm").read_bytes()

    return _cached(f"c-zig{ZIG}-strip-stk{WASM_STACK_BYTES}-{' '.join(UBSAN)}", full, make)


def compile_rust(src: str, level: str = "2") -> bytes:
    """Miner Rust. `src` must be `#![no_std]` and define `pub fn target(&[u8], &mut [u8]) -> i32`. Rounds run it at `level` 2. "plain" leaves out
    all of LLVM's passes, so that no line changes what becomes of another (quench/alike.py).
    Raises CompileError(unsafe=True) when rustc refuses `unsafe`, CompileError(forbidden=True) when the
    source could read host files or the environment (screen())."""
    screen(src, "rust")
    shim_hash = hashlib.sha256(RUST_SHIM.encode()).hexdigest()[:12]
    speed = ["-C", "opt-level=s", "-C", "no-prepopulate-passes"] if level == "plain" else ["-C", f"opt-level={level}"]

    def make() -> bytes:
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "submission.rs").write_text(src)
            (d / "shim.rs").write_text(RUST_SHIM)
            common = [_rustc(), "--edition=2021", "--target=wasm32-unknown-unknown", *speed,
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

    return _cached(f"rust-{_rustc_version()}-{shim_hash}-stk{WASM_STACK_BYTES}" + (f"-O{level}" if level != "2" else ""), src, make)


def clear_cache() -> None:
    shutil.rmtree(CACHE, ignore_errors=True)
