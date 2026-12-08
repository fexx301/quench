# Quench

A Bittensor subnet that turns legacy C into memory-safe Rust, and pays miners to prove translations wrong.

**Testnet subnet: NetUID 692** · 2026 Bittensor Global Hackathon, Track 1 (Build a Subnet) · MIT

## The problem

Memory-unsafe C still runs parsers, codecs and firmware, and the two common migration paths both fail:

- **c2rust** produces `unsafe` Rust that keeps C's raw pointers.
- **One-shot LLM rewrites** compile and pass unit tests, yet change behaviour on edge cases such as C integer promotion, signed shifts, boundary bytes and overflow checks.

Nobody is paid to find the inputs where a translation goes wrong.

## How Quench works

| Role | Submits | Paid for |
|---|---|---|
| Translator | `#![no_std]` safe Rust, compiled under `-F unsafe_code` | surviving a break window |
| Breaker | an input where Rust and C behave differently | each valid break |
| Validator | — | deterministic checks, then weights |

Every verdict is decided by code, never by an LLM judge:

| Verdict | Meaning |
|---|---|
| `UNSAFE_RUST_REJECTED` | rustc refused `unsafe` (`-F unsafe_code` cannot be re-allowed) |
| `COMPILE_FAILED` | not valid Rust |
| `C_UB_OUT_OF_DOMAIN` | the input makes the C reference itself undefined (UBSan trap), so it is not a valid break |
| `SEMANTIC_DIVERGENCE_CAUGHT` | C and Rust disagree on a valid input: the translation is broken |
| `NO_DIVERGENCE` | they agree on this input |

C and Rust both run as WASM with no imports, in a fresh fuel-metered wasmtime store per input. Every validator gets the same result.

All tasks share one interface: `target(input, out) -> rc`. An `rc` of 0 or more means `out[..rc]` is the output. Each round draws fresh constants for every task family, so answers can't be memorised.

| Family | Trap for translators |
|---|---|
| `wire_frame` | C promotes `uint8_t` to `int` before `-` and `>>` |
| `rle` | a count byte of 0 means a long run, not an empty one |
| `crc32` | empty input is valid |
| `leb128` | the 5th byte may only carry 4 bits |

## Incentives (summary)

- Translators post a bond and are paid once after surviving a break window. A valid break pays the breaker that bond, so attacking your own translator gains nothing.
- Breakers commit `hash(witness)` and must reveal every commit. The earliest commit wins.
- Validators plant buggy mutants (canaries), which keep breakers paid and active.

The design and its attack simulations will be documented in `docs/MECHANISM.md`.

## Quick start

Requires Python ≥ 3.11, clang with the wasm32 target, and rustc with `wasm32-unknown-unknown`.

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

## What is real and what isn't yet

| Component | Status |
|---|---|
| C reference to WASM with UBSan traps | real |
| Safe-Rust gate (`-F unsafe_code`) and validator shim | real |
| Witness check: fuel-metered, import-free, deterministic | real |
| 4 task families with per-round parameters | real |
| Testnet subnet (NetUID 692, owner registered) | real |
| Miner and validator neurons on testnet | in progress |
| Translator miner (LLM + compiler repair) and breaker miner (fuzzing + Z3) | in progress |
| Bond escrow contract on Bittensor EVM | planned |

## Prior work and independent origin

Quench was designed independently. After choosing the idea, we ran a prior-art search and found [Probus](https://github.com/aryarakshit/Probus), an entry in the Bittensor Global Subnet Hackathon (Sep 2026) built on a similar core: translator and breaker miners checking C against safe Rust. We share no code with it. Since the core idea overlaps, here is how the two differ:

| | Probus (per its README) | Quench |
|---|---|---|
| Bittensor layer | mocked in-process, not registered on testnet | testnet subnet NetUID 692 |
| Breaker reward | 50% of the broken translator's score | the translator's bond; witnesses commit-reveal |
| Verification | native binaries, stdout compared | import-free WASM, fuel-metered, deterministic |

We credit Probus for reaching this design space first. This table will be completed as the build lands.

## License

MIT
