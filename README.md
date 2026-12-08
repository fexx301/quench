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
| `lz77` | overlapping back-references copy byte by byte; `copy_within` is wrong |
| `tlv` | `char` is signed; `~sum == 0` is never true after integer promotion |
| `vm` | a `switch` case falls through; the argument is sign-extended from 5 bits |
| `fmt` | printf rules: precision 0 prints no digits for 0; `-` and precision cancel `0` padding |
| `calc` | whole program: a 200-line interpreter whose `&&`, `||` and `?:` skip side effects; positional error codes |

## Incentives (summary)

- **Break window.** A surviving translation stays open to breakers for W rounds and pays its translator only if it comes out unbroken. A kill inside the window pays the breaker instead, so hiding a bug you found forfeits it.
- **Canaries.** Each round the validator plants a fresh wrong translation under an opaque id. Half are planted backdoors, so breakers are paid to build tools that find them.
- **Customer jobs** settle in TAO through `QuenchEscrow` on the Bittensor EVM. Translators bond. A kill attested by a quorum of permitted validators pays the breaker the bond, with the witness bytes on chain for anyone to replay. Survivors split the fee, and 10% of it is staked into the subnet.
- **Measured:** a strong model's honest mistakes are rare (Claude Haiku 5.5: 1/40 first answers wrong, 0/40 after repair), so breakers mainly defend against planted backdoors. On the backdoor shape the dictionary breaker was built for, plain fuzzing finds 0/18 and dictionary fuzzing 18/18 in 10 s. On held-out shapes, plain and dictionary fuzzing miss guards that pin distant bytes or an exact length; a source-level symbolic tier (Z3 over `if` conditions) solves those in about 10 ms. All tiers combined catch 37/45 and 45/45 on two held-out sets. A hashed trigger still escapes every tier, which is the open end of the arms race breakers are paid to win ([`docs/breaker-tiers.md`](docs/breaker-tiers.md)).

Details, attacks and residual risks: [`docs/MECHANISM.md`](docs/MECHANISM.md). Evidence: [`docs/difficulty.md`](docs/difficulty.md), [`docs/backdoor-race.md`](docs/backdoor-race.md), [`docs/backdoor-heldout.md`](docs/backdoor-heldout.md), [`docs/escrow-run.md`](docs/escrow-run.md).

## Use it

```bash
python -m quench translate examples/base64_decode.c   # LLM translation + local break attempt
python -m quench verify                               # re-check the validator's round log
```

Economics and go-to-market: [`docs/ECONOMICS.md`](docs/ECONOMICS.md).

## Quick start

Requires Python ≥ 3.11, clang with the wasm32 target, and rustc with `wasm32-unknown-unknown`.

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

## On-chain evidence (Bittensor testnet)

| What | Where |
|---|---|
| Subnet | NetUID 692 on testnet: `btcli subnets show --netuid 692 --network test` |
| Validator (UID 0) | `5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ` |
| Translator miner (UID 1) | `5ERRFJzw1s8YkwhKrLXEEff54G8THUREMEvCjJWTBc9oz3RM` |
| Breaker miner (UID 2) | `5D7gKpsoN756Hnku5i2aJMDNCP33fivLNPDiLdDXRfXzmzbn` |
| Weights (commit-reveal) | `btcli query weights --netuid 692 --network test` |
| First Yuma payout | epoch 8616298: translator 58.6%, breaker 41.4% of miner emission |
| Round-log anchor (record digest as calldata) | [0xd5fedafc39…](https://evm-testscan.dev.opentensor.ai/tx/0xd5fedafc3950bf894b997d1466cc201de724873a1120c7f3f41720fb15c1c993); every new round is anchored, `python -m quench verify` reads them back |
| Escrow contract v2 | [`0x1Fde4C1F…77DA`](https://evm-testscan.dev.opentensor.ai/address/0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA) |
| Escrow kill with the witness on chain | [0x636a5fe96d…](https://evm-testscan.dev.opentensor.ai/tx/0x636a5fe96ddb68b00cb667d7b39fae013399a49d1f34d473cfca0bb02c9007db) |
| Escrow close: fee split, 10% staked via 0x805 | [0xa1a2ab5baa…](https://evm-testscan.dev.opentensor.ai/tx/0xa1a2ab5baa11dc5733551344d7e8d546d4d1cd996b826792818af4d07df3d959) |

Full escrow run: [`docs/escrow-run.md`](docs/escrow-run.md).

## What is real and what isn't yet

| Component | Status |
|---|---|
| C reference to WASM with UBSan traps | real |
| Safe-Rust gate (`-F unsafe_code`) and validator shim | real |
| Witness check: fuel-metered, import-free, deterministic | real |
| 9 task families with per-round parameters, including one whole program (`calc`) | real |
| Testnet subnet NetUID 692: owner, a translator miner and a breaker miner registered; started | real |
| Validator and miner neurons on testnet (signed HTTP, commit-reveal of translations, weights via commit-reveal) | real, running |
| Miner incentives paid by Yuma consensus (epoch 8616298: translator 58.6%, breaker 41.4%) | real |
| Translator miner: LLM (any OpenAI-compatible API) + compile/fuzz repair loop | real |
| Breaker miner: source-level symbolic tier (Z3), then differential fuzzing with family seeds and a constant dictionary | real |
| `QuenchEscrow` v2 on Bittensor EVM testnet (chain 945) at `0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA`: validator check via precompiles 0x806 + 0x802, quorum attestations (deployed with quorum 1, since NetUID 692 has one validator), buyback via 0x805 | real; the [run](docs/escrow-run.md) is a scripted driver (reference translation plus a generated backdoor), not miner traffic |
| More whole programs; loop-aware symbolic tier (hashed triggers) | in progress |
| Sandboxed Rust compilation (needed before mainnet) | planned |

## Prior work and independent origin

Quench was designed independently. After choosing the idea, we ran a prior-art search and found [Probus](https://github.com/aryarakshit/Probus), an entry in the Bittensor Global Subnet Hackathon (Sep 2026) built on a similar core: translator and breaker miners checking C against safe Rust. We share no code with it. Since the core idea overlaps, here is how the two differ:

| | Probus (per its README; repo unchanged since Sep 12, 2026, rechecked Dec 8) | Quench |
|---|---|---|
| Bittensor layer | mocked in-process, not registered on testnet | testnet subnet NetUID 692; miners paid by Yuma consensus since epoch 8616298 |
| Breaker reward | 50% of the broken translator's score | emission rounds: break window (translator paid only after W unbroken rounds; a kill pays the breaker). Customer jobs: the translator's bond, in an on-chain escrow |
| Verification | native binaries, stdout compared | import-free WASM, fuel-metered, deterministic; UBSan traps rule out undefined-behaviour inputs |
| Audit trail | Merkle-chained ledger, offline verify | hash-chained round log; `quench verify` also re-judges logged rounds from scratch |
| Economics | none | `QuenchEscrow` on the Bittensor EVM: bonds, quorum-attested kills with on-chain witnesses, 10% fee buyback staked via 0x805 |

We credit Probus for reaching this design space first.

## License

MIT
