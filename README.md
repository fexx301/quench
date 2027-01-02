<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/quench-logo-on-dark.svg">
  <img src="docs/brand/quench-logo-on-light.svg" alt="Quench" width="340">
</picture>

<br /><br />

### AI can rewrite your C code in Rust.<br />Quench pays miners to catch it when it's wrong, and to prove it when it's right.

<p>
  <a href="https://quenchai.duckdns.org/playground"><strong>Check a proof in your browser</strong></a> ·
  <a href="https://youtu.be/4alrvOXZxxM"><strong>Watch the demo</strong></a> ·
  <a href="#for-judges"><strong>For judges</strong></a> ·
  <a href="docs/join.md"><strong>Run a miner</strong></a> ·
  <a href="https://quenchai.duckdns.org"><strong>See it live</strong></a>
</p>

<a href="https://quenchai.duckdns.org/judges"><img src="docs/media/proof-wall.gif" alt="The page for judges. A browser replays the 4,779 steps of a proof that our Rust for BLAKE2b is right for every input. Then one bit of the proof is changed, and the browser refuses it." width="100%" /></a>

<sub>Bittensor testnet, subnet 692 · 2026 Bittensor Global Hackathon, Track 1 · MIT<br />A recording of the real <a href="https://quenchai.duckdns.org/judges">page</a>. Every Bittensor block goes through this function, and your own browser checks the proof.</sub>

</div>

## It has already caught six

On December 23, 2026, our AI miner turned a small Forth interpreter from C into safe Rust. The Rust passed all 120 hidden tests, and it was
wrong: one line read a byte as signed where the C reads it as unsigned. In the same round another miner sent a 23-character program that shows it,
and the translator earned nothing for that answer. Nobody had planted the mistake.

By January 2, 2027 it had happened five more times, and the last one was caught by [a miner from outside](docs/MECHANISM.md#the-first-miners-from-outside), after three other breakers had missed it. C quietly widens a small number before it calculates with it, and the AI forgot that:

| Found in round | The wrong Rust | What the C does | The input that shows it |
|---|---|---|---|
| 8722380, Forth | `(p as i8) >= -17` | reads the byte as 0 to 255 | `1 6 748 or emit 3 and .` |
| 8749980, Forth | `p.wrapping_add(114)` | counts on past 255 | `3 4 if then -7 emit 3 and .` |
| 8751180, Forth | `(pi as i32) >> 2` | reads the byte as 0 to 255 | `1010 emit 1 emit cr` |
| 8759280, LZ77 | `.wrapping_add((i as u8) & p)` | counts on past 255 | 24 bytes |
| 8774124, IP addresses | `lhs == rhs`, both cut to 8 bits | compares all 32 bits | 11 bytes |
| 8794074, calculator | `(p as i8) == (ip as i8)` | compares all 32 bits | 42 bytes |

**More tests would hardly have helped.** We gave each one 2,000 more tests of the hidden kind, and for four of the six not one of them noticed anything
(`python scripts/real_mistakes.py`). Judge these rounds again yourself, with no wallet and no trust in us. Only 8774124 is from our second validator, whose rounds the website does not offer, so
its programs are [in the repository](docs/mistakes):

```bash
python -m quench replay --block 8794074
```

AI models are usually right about code like this. Of the 1,221 answers by this miner that had passed the tests by January 2, these six are known to be wrong, and
nothing about them said so. All six mistakes are in the step that Quench adds to every task so that nobody can look the answer up.

**Published Rust has the same problem.** On December 30, 2026 we gave our attacker and prover 19 packages from crates.io that other people wrote, each with public C code for
the same job. [Eight of them](docs/ports.md) crash, give a wrong answer or break a rule of their format on some input, one with 689 million downloads. Two of these bugs
were already known. One maintainer [released a fix](https://github.com/snakehand/heatshrink/issues/7) two days after our report. Seven functions are proven right for every input.
`python scripts/ports.py` does it all again.

## How it works

```mermaid
flowchart LR
  C["Old C code"] --> T["<b>Translators</b><br/>write safe Rust"]
  T --> H["Hidden tests, picked<br/>after they commit"]
  H --> B["<b>Breakers</b> break it<br/>with one input"]
  H --> P["or prove it right for every<br/>input up to a length"]
  B --> V["<b>Validators</b><br/>run it all again"]
  P --> V
  V --> E["Paid.<br/>What nobody earned is burned"]
```

- **Translators** write Rust without `unsafe`. The compiler refuses anything else.
- **Breakers** earn either way. One input where the C and the Rust disagree takes the translation's whole price. A proof that there is none,
  up to some input length, pays once for each length.
- **Validators** give no opinions. They run both programs in a sandbox with a fixed budget, or replay a proof step by step. No AI judges
  anything.
- **Every fact has one price.** Whoever breaks a translation gets exactly what its author loses, so planting a bug to report it yourself
  gains nothing.
- **What translations have in common is paid once.** The validator switches off all code that the tests don't need, and compares the rest. Six wallets with one translation in
  [the best disguise that we could automate](docs/copying.md#attacked) were paid like 1.12 honest ones on average, not six.

The full rules, the attacks we tried on them and what is still open: [how miners are paid](docs/MECHANISM.md) · [how proofs work](docs/proofs.md).

## Try it

| | What you do | You need |
|---|---|---|
| **10 seconds** | [Check a proof](https://quenchai.duckdns.org/playground#wallet) that covers every input of the hash function Bittensor runs on, or Bitcoin's, or Ethereum's: press **Check every step**. Then change one bit of it, and watch it fail | A browser |
| **10 seconds** | [Start a live contest](https://quenchai.duckdns.org/studio) between two translations. We sabotaged one of them | A browser |
| **1 minute** | `python -m quench check yours.c yours.rs --function name` tells you if your own Rust does what your C does. No wallet, key or network | [Quick start](#quick-start) |
| **1 minute** | `python -m quench replay` judges the newest anchored round again on your machine | [Quick start](#quick-start) |
| **10 minutes** | [Run a miner](docs/join.md). It needs no AI key, no server and no open port, and a round starts every half hour | A Linux machine |

## Bring your own C

```bash
python -m quench extract cJSON/cJSON.c cJSON_ParseWithLengthOpts -o job
```

One command takes a function out of a C project, with the code it needs from other files, and builds a job that compares what a caller can
see afterwards. It handles [1,883 of 9,336 functions](docs/extract.md#how-much-real-c-this-covers) in 29 open-source projects, and says why
when it refuses one.

[The example](examples/cjson) is cJSON's complete parser, 13 functions, in safe Rust that has survived 5,000 hidden tests and a minute of
fuzzing. One of its helpers, the decoder for `\u` escapes, is proven right for every input of up to 32 bytes.

[Five functions of a hardware wallet](examples/trezor) are done as well. Four of them are **proven right for every possible input**: the steps of the hash functions
that **Bittensor, Bitcoin and Ethereum** are built on, and the encoder that writes signatures into Bitcoin transactions.

Have the Rust already? `quench check` compares it with your C on your own machine for free. Our server does the same and
[signs a report](docs/service.md) that anyone can check without trusting you. The price is **$0.10**, paid in testnet credit, which is not real money yet.

## What works, and what doesn't yet

| Works today | Not yet |
|---|---|
| **A live testnet subnet.** A round every half hour, pay through Yuma consensus, and unearned pay burned. [The first miners from outside](docs/MECHANISM.md#the-first-miners-from-outside) joined on January 1 and 2, 2027, and one of them caught a real mistake that ours had missed | **A validator from outside.** We run both, and all miners but those two, who joined in swaps. [Run a validator](docs/validate.md) or [a miner](docs/join.md) |
| **Money on chain.** 12 jobs and three batches settled through our escrow contracts, with bonds and two-validator votes. [The last one ran by itself](docs/desk.md#the-first-one-on-testnet) | **A paying customer.** Those fees were ours |
| **Proofs** for all [six functions paid for on testnet](docs/proofs/README.md), and complete ones for [code from a hardware wallet](examples/trezor) | **Proofs for long inputs.** They reach 5 to 64 bytes so far, without floating point. Beyond that, surviving attack is evidence, not proof |
| **Real C that we had not seen.** 46 of 48 functions from 19 open-source projects, [picked by a testnet block](docs/unseen-v1/RESULTS.md) | **64 bits everywhere.** [`quench extract --bits 64`](docs/extract.md#what-is-compared-and-what-is-not) checks your C as a 64-bit machine runs it, but the rounds and the benchmark still use 32 bits, and [one of our verdicts was wrong for it](docs/unseen-v1/RESULTS.md#correction-december-29-2026) |

## For judges

A three-minute tour with everything in one place: **[quenchai.duckdns.org/judges](https://quenchai.duckdns.org/judges)**

| Criterion | Where to look |
|---|---|
| Incentive mechanism, 30% | [How miners are paid](docs/MECHANISM.md): the faults that we and others found in our own rules, and the fixes. **[Three other teams attacked the rule](docs/MECHANISM.md#checked-from-outside).** The first ran [eight cheats of its own](https://github.com/fexx301/quench/issues/1): the best paid 1.05 times honest work. We closed that one, and they [checked the change](https://github.com/fexx301/quench/issues/1#issuecomment-8203823754) before it went live. The second rebuilt the rule and searched two versions of it: nothing over its bar in 6,000 tries each, and one weakness that it saw by reading, which we fixed. The third found three weaknesses: two are closed, except in a translation's first round, and one is [still open](docs/copying.md#what-this-does-not-stop). `python scripts/attack_lab.py` runs 23 attacks, `python scripts/withholding.py` shows what hiding or planting a bug earns, and `python scripts/near_copies.py` and `scripts/copy_lab.py` what copies earn |
| Technical execution, 25% | [The live subnet](https://quenchai.duckdns.org) · our own [prover and proof checker](prover), [fuzzer](engine) and [escrow contracts](contracts/src) · [every check that runs on each push](.github/workflows/ci.yml) |
| Market relevance, 15% | [Who has this problem, and who buys first](docs/PITCH.md#who-buys-first) · [wallet functions, proven for every input](examples/trezor) · [how much real C we can take](docs/extract.md) |
| Suitability for Bittensor, 10% | [Why Bittensor](#why-bittensor) |
| Scalability and economics, 10% | [What it costs and who earns](docs/ECONOMICS.md) · [break-even model](docs/fee-market.md) |
| Go-to-market, 10% | [A check anyone can order today](docs/service.md), priced at $0.10 in testnet credit · [the pitch](docs/PITCH.md) · [finding the first customers](docs/ACQUISITION.md) |

### Check our numbers

| We say | You run |
|---|---|
| All six functions paid for on testnet have a proof | `python -m quench check-proof docs/proofs/dns_parse/job.c docs/proofs/dns_parse/job.rs docs/proofs/dns_parse/proof.qp.z` |
| Our Rust for the step of BLAKE2b, Bittensor's hash, is right for every possible input | `python -m quench check-proof examples/trezor/blake2b/job.c examples/trezor/blake2b/job.rs examples/trezor/blake2b/proof.qp.z` |
| 23 of 23 attacks on the judge and the pay rules fail | `python scripts/attack_lab.py` |
| The prover made no false claim in 132,600 comparisons with the real sandbox and 1,554 attacked proofs | `python scripts/prover_audit.py` ([method](docs/proofs.md#have-we-tried-to-catch-it-lying)) |
| A job really settled on chain | `python -m quench check-cert docs/jobs/redis_multi_v4.json --anchor` |
| Mac and Linux give the same scores, byte for byte | `python scripts/determinism.py 8` |

## Quick start

Python 3.11 to 3.14 and [rustup](https://rustup.rs). The right compilers install themselves.

```bash
git clone https://github.com/fexx301/quench && cd quench
python3 -m venv .venv && source .venv/bin/activate && pip install -e '.[dev]'
python -m quench check examples/add.c examples/add.rs --function add
python -m quench replay                   # judge the newest anchored round again
python -m pytest -q                       # every test, attacks included
```

## Why Bittensor

- **Checking needs strangers.** A company could run the same tests on its own servers. But whoever translates, tests and signs has every reason to
  stop looking. Here, whoever finds the mistake takes the author's pay, and anybody with a better prover than ours can register and earn what it
  leaves open.
- **The work never runs out.** Proving the next length always takes a better prover or more computing, and checking it takes milliseconds.
  What nobody can prove yet is burned, so it stays worth solving.
- **Validators can agree exactly.** Both programs run as sealed WebAssembly with a counted budget, so every honest validator gets the same
  bytes and the same scores.

## In this repository

| | |
|---|---|
| [`quench/`](quench) | The judge, the scoring, the command line, and [jobs that run themselves](docs/desk.md) |
| [`neurons/`](neurons) | The validator, the miners and the website |
| [`prover/`](prover) · [`engine/`](engine) | The prover with its proof checker, and the fuzzer. Rust, with no outside libraries |
| [`contracts/`](contracts/src) | The escrow contracts on the Bittensor EVM |
| [`docs/`](docs) | Start with [how miners are paid](docs/MECHANISM.md). Everything else is in the [reference](docs/REFERENCE.md) |

## Prior work

**No Quench code existed before the hackathon opened on November 27, 2026.** The first commit is from December 8. After choosing the idea we
found [Probus](https://github.com/aryarakshit/Probus), an earlier hackathon entry with a similar core: miners who translate C and miners who
check it. We share no code, and we credit it for getting there first. [How the two differ](docs/REFERENCE.md#prior-work-and-independent-origin).
Others have paid miners for proofs before us, and [we say who](docs/proofs.md).

MIT licence. The C from other projects keeps its own.
