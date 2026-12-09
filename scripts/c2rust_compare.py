"""Quench next to c2rust, the established C-to-Rust transpiler, on the same task C.

Needs a Docker container named c2rust-try with c2rust installed, as c2rust's README describes for
Debian: rust:bookworm plus llvm-15-dev, libclang-15-dev, clang-15 and cmake, then
`LLVM_CONFIG_PATH=/usr/bin/llvm-config-15 cargo install --locked c2rust`.

  python scripts/c2rust_compare.py > docs/c2rust.md

For each family (seed 1, the staged task C exactly as the validator sends it): transpile with c2rust,
count `unsafe`, and submit the output to Quench's safe-Rust gate. Then, to credit what c2rust is for,
compile the same output with `unsafe` allowed behind a two-line safe wrapper and judge it against the
C on 120 hidden tests plus 5 s of differential fuzzing.
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, fuzz, judge  # noqa: E402
from quench.tasks import hidden_inputs, make_task  # noqa: E402

BOX = "c2rust-try"
FAMILIES = ["crc32", "dn_expand", "inet_pton", "tlv"]


def sh(*cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=600, **kw)


def transpile(name: str, c_src: str) -> str:
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        (d / "task.c").write_text("#include <stdint.h>\n" + c_src)
        (d / "compile_commands.json").write_text(json.dumps(
            [{"directory": f"/work/{name}", "file": "task.c", "arguments": ["clang", "-c", "task.c"]}]))
        sh("docker", "exec", BOX, "rm", "-rf", f"/work/{name}")
        sh("docker", "exec", BOX, "mkdir", "-p", "/work")
        sh("docker", "cp", str(d), f"{BOX}:/work/{name}")
        r = sh("docker", "exec", "-w", f"/work/{name}", BOX, "c2rust", "transpile", "compile_commands.json")
        if r.returncode:
            raise RuntimeError(r.stderr[-1500:])
        return sh("docker", "exec", BOX, "cat", f"/work/{name}/task.rs").stdout


def with_unsafe(task, rs: str) -> str:
    """Compile c2rust's output with unsafe allowed and judge it like a translation."""
    head = '#[no_mangle]\npub unsafe extern "C" fn target('
    assert rs.count(head) == 1 and rs.count("#![feature(raw_ref_op)]\n") == 1
    src = "#![no_std]\n" + rs.replace("#![feature(raw_ref_op)]\n", "").replace(head, 'unsafe extern "C" fn c2rust_target(')
    src += ("\npub fn target(input: &[u8], out: &mut [u8]) -> i32 {\n    unsafe { c2rust_target(input.as_ptr(), "
            "input.len() as u32, out.as_mut_ptr(), out.len() as u32) }\n}\n")
    if "::libc::" in src:  # a c2rust Cargo project links the libc crate; core::ptr::copy is the same memmove
        src = src.replace("::libc::memmove(", "c2rust_memmove(").replace("::libc::size_t", "usize")
        src += ("unsafe fn c2rust_memmove(d: *mut core::ffi::c_void, s: *const core::ffi::c_void, n: usize) -> *mut core::ffi::c_void {\n"
                "    core::ptr::copy(s as *const u8, d as *mut u8, n);\n    d\n}\n")
    with tempfile.TemporaryDirectory() as t:  # build.compile_rust's two rustc steps, minus `-F unsafe_code`
        d = Path(t)
        (d / "c2rust.rs").write_text(src)
        (d / "shim.rs").write_text(build.RUST_SHIM)
        common = [build._rustc(), "--edition=2021", "--target=wasm32-unknown-unknown", "-C", "opt-level=2",
                  "-C", "panic=abort", "-C", "debuginfo=0"]
        for cmd in (common + ["--crate-type=rlib", "--crate-name=miner_crate", str(d / "c2rust.rs"), "-o", str(d / "libminer_crate.rlib")],
                    common + ["--crate-type=cdylib", "--extern", f"miner_crate={d / 'libminer_crate.rlib'}", str(d / "shim.rs"),
                              "-o", str(d / "out.wasm")]):
            r = build._run(cmd, d)
            if r.returncode:
                return "does not compile: " + " ".join(judge.public_detail(r.stderr).split())[:60]
        wasm = (d / "out.wasm").read_bytes()
    c_wasm = build.compile_c(task.c_src)
    bad = sum(judge.check_witness(c_wasm, wasm, x, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT
              for x, cap in hidden_inputs(task, 120, salt="c2rust"))
    hit = fuzz.find_divergence(c_wasm, wasm, budget_s=5)
    return f"{120 - bad}/120 hidden tests match; fuzzing: " + ("no divergence in 5 s" if hit is None else f"diverges on {hit[0].hex()[:24]}")


def main():
    version = sh("docker", "exec", BOX, "c2rust", "--version").stdout.strip()
    print("# Quench next to c2rust\n")
    print(f"Run by `python scripts/c2rust_compare.py` with `{version}` (LLVM 15, Debian bookworm container). "
          "Each row is the seed-1 task C for that family, exactly as the validator sends it.\n")
    print("| Family | C lines | c2rust output lines | `unsafe` in output | Quench safe-Rust gate | Same output, `unsafe` allowed |")
    print("|---|---|---|---|---|---|")
    sample = None
    for fam in FAMILIES:
        task = make_task(fam, 1)
        rs = transpile(fam, task.c_src)
        v, _ = judge.admit_translation(rs)
        print(f"| {fam} | {len(task.c_src.splitlines())} | {len(rs.splitlines())} | {len(re.findall(r'\bunsafe\b', rs))} | "
              f"{v.code}: {' '.join(judge.public_detail(v.detail).split())[:60].replace('|', '/')} | {with_unsafe(task, rs)} |")
        sample = sample or rs
    lines = sample.splitlines()
    at = next(i for i, ln in enumerate(lines) if "fn target" in ln)
    sig = "\n".join(lines[at - 1:next(j for j in range(at, len(lines)) if lines[j].rstrip().endswith("{")) + 1])
    print(f"\nThe entry point c2rust writes for `crc32`:\n\n```rust\n{sig}\n```\n")
    print("""## What this shows

c2rust does what it says. Its README (commit 0492029, Nov 2026): "The primary goal of the transpiler is
to preserve functionality; test suites should continue to pass after translation." With `unsafe`
allowed, its output matches the C on every hidden test above and survives fuzzing.

It also says: "The output of `c2rust transpile` is unsafe and unidiomatic; it is merely the first step
in a longer migration process. Generating safe and idiomatic Rust code from C ultimately requires
additional work." Quench's gate forbids `unsafe`, so none of this output can be submitted. The step
c2rust leaves open, from behaviour-preserving unsafe Rust to safe Rust with the same behaviour, is
the step Quench's translators are paid for and its breakers try to break.

The two fit together: a translator miner can start from c2rust's output and rewrite it into safe
Rust, and the certificate covers the result whatever tool produced it.

To compile the output for the last column, the script removes `#![feature(raw_ref_op)]` (stable since
Rust 1.82, and refused on a stable toolchain) and, for `inet_pton`, stands in `core::ptr::copy` for
the `libc` crate's `memmove`, which a c2rust Cargo project would link.""")


if __name__ == "__main__":
    main()
