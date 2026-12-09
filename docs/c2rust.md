# Quench next to c2rust

Run by `python scripts/c2rust_compare.py` with `C2Rust 0.22.1` (LLVM 15, Debian bookworm container). Each row is the seed-1 task C for that family, exactly as the validator sends it.

| Family | C lines | c2rust output lines | `unsafe` in output | Quench safe-Rust gate | Same output, `unsafe` allowed |
|---|---|---|---|---|---|
| crc32 | 40 | 133 | 3 | UNSAFE_RUST_REJECTED: error: declaration of an `unsafe` function error: declaratio | 120/120 hidden tests match; fuzzing: no divergence in 5 s |
| dn_expand | 65 | 199 | 4 | UNSAFE_RUST_REJECTED: error: declaration of an `unsafe` function error: declaratio | 120/120 hidden tests match; fuzzing: no divergence in 5 s |
| inet_pton | 116 | 309 | 5 | UNSAFE_RUST_REJECTED: error: declaration of an `unsafe` function error: declaratio | 120/120 hidden tests match; fuzzing: no divergence in 5 s |
| tlv | 57 | 174 | 3 | UNSAFE_RUST_REJECTED: error: declaration of an `unsafe` function error: declaratio | 120/120 hidden tests match; fuzzing: no divergence in 5 s |

The entry point c2rust writes for `crc32`:

```rust
#[no_mangle]
pub unsafe extern "C" fn target(
    mut in_0: *const uint8_t,
    mut n: uint32_t,
    mut out: *mut uint8_t,
    mut cap: uint32_t,
) -> int32_t {
```

## What this shows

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
the `libc` crate's `memmove`, which a c2rust Cargo project would link.
