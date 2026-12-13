# Throughput and cost per certified function

Measured by `python scripts/throughput.py` on arm64 Darwin (14 cores), from the 8 most recent live translations that passed. Every compile is cold.

## Judging one translation

| Family | C compile | Rust admit (safe-Rust gate + compile) | 120 hidden tests |
|---|---|---|---|
| vm | 0.23 s | 0.28 s | 0.02 s |
| crc32 | 0.09 s | 0.08 s | 0.02 s |
| rle | 0.10 s | 0.08 s | 0.02 s |
| utf8_conv | 0.12 s | 0.10 s | 0.02 s |
| leb128 | 0.10 s | 0.08 s | 0.02 s |
| rle | 0.10 s | 0.08 s | 0.02 s |
| ini | 0.16 s | 0.14 s | 0.02 s |
| b64tool | 0.11 s | 0.09 s | 0.02 s |
| **median** | 0.11 s | 0.09 s | 0.02 s |

One witness re-check (what a kill costs the validator): 0.1 ms.

## Parallel judging

14 translations of one task judged at once: **0.4 s**, against about 1.9 s one after another. Each compile is its own `rustc` process, so judging scales with cores. The C compiles once per round.

## Capacity of one validator

- Each validator starts a round on a fixed 900 s clock slot; the two live validators sit 450 s apart, so a round starts every 7.5 minutes and one never runs into the other's. Commits have 300 s, judging is the parallel time above, and the break phase is capped at 240 s (live rounds since Dec 13, 12:45 UTC, with one fuzz worker per breaker: about 225 s of breaking, 255-291 s in all).
- Even judged one at a time (0.21 s each, C compile included), 240 s covers about 1,154 translations a round, so judging is not the limit at today's 3 translators. The first `rustc` run in a process takes about 0.4 s longer while it loads.
- The break phase: every breaker gets every target while targets x per-target time fits in 240 s. Past that, per-target time shrinks to a 1 s floor, then targets are sharded by a salt-ordered rotation with the canary sent to all, so each target still meets at least one breaker per round (`round.assign_targets`, tested). Sharding lowers q, the per-round chance an outside breaker finds a bug; `scripts/withholding.py` already covers q from 0.01 to 0.5.

## Cost per certified function

Assumptions: W = 20 rounds, 3 breakers, 10 s of breaker time per target per round, $0.02 per vCPU-hour (an assumption, not a quote).

| Item | Amount | Cost |
|---|---|---|
| Translator LLM | 1.02 attempts x $0.0005 | $0.0005 |
| Validator judging | 0.21 CPU-s (cold) | under $0.00001 |
| Breakers over the window | 20 x 10 s x 3 = 600 CPU-s | $0.0033 |
| Escrow gas (create, commit, settle) | about 0.0005 τ | see ECONOMICS.md |
| **Total, before gas** | | **$0.0038** |

Breaker search time is most of the cost, and it's also what buys the guarantee. A longer window or more breakers costs more and gives a stronger certificate, which is why the price scales with window length.
