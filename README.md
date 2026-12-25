<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/quench-logo-on-dark.svg">
  <img src="docs/brand/quench-logo-on-light.svg" alt="Quench" width="360">
</picture>

<br /><br />

**Legacy C in, memory-safe Rust out, and a Bittensor market that pays miners to break the translation or prove it right.**

<p>
  <a href="https://quenchai.duckdns.org/judges"><strong>Review the evidence</strong></a> ·
  <a href="https://quenchai.duckdns.org/studio"><strong>Open Studio</strong></a> ·
  <a href="https://quenchai.duckdns.org/playground"><strong>Try the Playground</strong></a> ·
  <a href="https://quenchai.duckdns.org/operators"><strong>Run a role</strong></a> ·
  <a href="https://youtu.be/4alrvOXZxxM"><strong>Watch the demo</strong></a> ·
  <a href="#verify-it-yourself"><strong>Verify the evidence</strong></a>
</p>

<img src="docs/media/studio-replay.gif" alt="Quench Studio: choosing the musl dns_parse job, replaying its 400 recorded cases in the browser, and opening the surviving safe Rust" width="100%" />

<sub>Scripted capture of the real <a href="https://quenchai.duckdns.org/studio">Studio</a> page, with an added cursor and slowed pacing: the replay itself takes about 0.1 s. It replays an archived musl <code>dns_parse</code> job (escrow v3, every participant run by Quench), re-running C and Rust on 400 recorded cases in the browser. No wallet, upload or model.</sub>

<br /><br />

| 6 / 6 | 23 / 23 | 14 | 0 |
| :---: | :---: | :---: | :---: |
| **functions paid for on testnet now carry a [proof](docs/proofs/README.md) anyone can check, five of them in the browser** | **attacks on the judge and the pay rules refused or worth nothing** | **settlements on testnet, including two batches** | **[false claims by the prover](docs/proofs.md#have-we-tried-to-catch-it-lying) in 103,800 runs compared with the real sandbox and 224 proofs attacked** |

<sub>Bittensor testnet, subnet 692 · 2026 Bittensor Global Hackathon, Track 1 · MIT. Every count is reproducible from this repo: <code>scripts/prove_jobs.py</code>, <code>scripts/attack_lab.py</code>, <a href="docs/escrow-deployments.md">escrow jobs</a>, <code>scripts/prover_audit.py</code>. All escrow roles so far were operated by Quench.</sub>

</div>

---

## What you get

Send one self-contained C function and a few example inputs. Quench returns:

1. **Safe Rust.** `#![no_std]`, compiled under `-F unsafe_code`, so `unsafe` cannot be re-allowed.
2. **A proof, as far as one can be found.** For every input of up to N bytes the Rust does exactly what the C does. The file replays in milliseconds and needs no trust in us.
3. **Paid adversarial search for the rest.** Breakers were paid to find one input where the two disagree. A translation pays its author only if it survives that window and a final audit.
4. **A certificate anyone can re-run.** `quench check-cert` rebuilds the C, recompiles the Rust, replays every hidden case and kill, and checks the settlement against the chain.

| Path | Output | Evidence it does what the C did |
|---|---|---|
| c2rust | Rust that keeps C's raw pointers in `unsafe` | Matched the C on 120/120 hidden tests on four tasks, but keeps `unsafe`, so our gate refuses all four ([c2rust.md](docs/c2rust.md)) |
| One-shot LLM | Safe-looking Rust | Usually right, but Claude Haiku 5.5's first answers were wrong 3 times in 96 and nothing says which. Tests alone cannot tell either: our staged backdoor passed a live round's 120 hidden tests 91 of 91 times ([one-shot.md](docs/one-shot.md)) |
| **Quench** | Safe Rust | A proof for short inputs, a paid break window and an audit for long ones, and a replayable certificate |

Up to its length a proof is a proof. Beyond it, survival is evidence and nothing more. Quench says which is which in every report.

## Break it or prove it

Good models are rarely wrong, so a breaker who checks honestly usually finds nothing. If only breaks paid, nobody would have a reason to
check good work. So Quench pays for both outcomes: **break** a translation and take its price, or **prove** it, one input length after
another.

```
$ python -m quench check-proof docs/proofs/redis_crc16/job.c docs/proofs/redis_crc16/job.rs docs/proofs/redis_crc16/proof.qp.z
valid: the Rust matches the C on every input of up to 36 bytes, at every output capacity
```

- **Anyone can check it.** Press [Check every step](https://quenchai.duckdns.org/playground), then try to cheat: change one bit of the proof, or use it for the faulty Rust.
- **Every fact has one price and is paid once.** Planting a bug to report it yourself earns no more than translating correctly, hiding one you found earns less, and what nobody earns is burned.
- **It does not replace breakers.** Proofs cover short inputs, 5 to 64 bytes on the six paid functions. The one real mistake an honest miner has made needed a longer input, and breakers caught it.

How it works, what it does not say and how we try to catch it lying: [docs/proofs.md](docs/proofs.md).

## Try it in 60 seconds

| | What happens | Needs |
|---|---|---|
| **[Studio](https://quenchai.duckdns.org/studio)** | Pick one of four archived musl jobs, replay 400 cases, download the Rust, a Markdown review and the original certificate. Also hosts the [break-even calculator](https://quenchai.duckdns.org/studio#economics) and a [public pilot request](https://quenchai.duckdns.org/studio#pilot). | A browser |
| **[Playground](https://quenchai.duckdns.org/playground)** | Press **Check every step** to replay a proof on your own device. Press **Run all three** to send the same bytes through the C, an honest Rust rewrite and a deliberately faulty one. | A browser |
| **[Replay a live round](#replay-a-public-round)** | `python -m quench replay` fetches the latest anchored round, checks it against the testnet EVM and re-judges it locally. | [Quick start](#quick-start) |
| **[Run a role](https://quenchai.duckdns.org/operators)** | Six steps for a translator, breaker or validator, from a wallet-free rehearsal to verified participation. | A checkout |

## How a job settles

New testnet jobs use the [v4 escrow](docs/v4-migration.md) on the Bittensor EVM. Every arrow below is a contract call,
and every validator vote is rebuilt from the voter's own copy of the inputs before it is signed.

```mermaid
flowchart TD
  P["Customer posts the C hash<br/>and a 0.03 test TAO fee"] --> T["Translator commits to a hash,<br/>bonds 0.01, then discloses the Rust"]
  T --> V{"Two validators rebuild<br/>the module and vote"}
  V -->|accepted| W["Break window<br/>breakers fuzz Rust against C"]
  W -->|"an input where they disagree"| K["Kill, two votes<br/>bond paid to the breaker"]
  W -->|"window closes"| A{"Pre-payout audit<br/>symbolic + seeded fuzz"}
  A -->|"bug found"| X["Bond burned"]
  A -->|survives| C["Coverage vote: breakers<br/>that caught the planted control"]
  C --> S["Close: 70% translator · 20% breakers<br/>· 10% staked to the subnet"]
```

If no module survives, the customer gets the whole fee back. Without a coverage quorum, the 20% returns to the customer too.

## Where the fee goes

```mermaid
pie showData
  title A surviving v4 job's fee, in percent
  "Surviving translators" : 70
  "Coverage breakers" : 20
  "Staked to subnet 692" : 10
```

Under the escrow rules, 10% of the fee is staked to subnet 692 through the 0x805 precompile ([example close](https://evm-testscan.dev.opentensor.ai/tx/0xa1a2ab5baa11dc5733551344d7e8d546d4d1cd996b826792818af4d07df3d959)).
When do fees alone cover the operators? The [break-even calculator](https://quenchai.duckdns.org/studio#economics) and [fee-market model](docs/fee-market.md) give these monthly floors:

| At a $5 fee, 25 translators and 25 breakers | Jobs per month to cover costs |
|---|---:|
| Translators | 51 |
| Pooled across both roles | 79 |
| Breakers | 178 |

<sub>Proposals, not results. Assumes $7.09 a month of hosting per operator (the live subnet's Hetzner CX23), $0.0033 of search and $0.0005 of translation per job, all translations correct, successful staking and coverage quorum. Gas, labour and validator costs are excluded. A three-round simulation at 178 jobs still loses $2.33 per breaker per month on average. See <a href="docs/ECONOMICS.md">ECONOMICS</a> and <a href="docs/fee-market.md">fee-market</a>.</sub>

## Run a role

The **[Operators portal](https://quenchai.duckdns.org/operators)** walks each role through six steps: understand the role,
prerequisites, configure, local rehearsal, join testnet, verify participation. The first four need no wallet.

| Role | Does | Earns | At risk |
|---|---|---|---|
| Translator | Writes the safe Rust | 70% of a surviving job's fee | 0.01 test TAO bond per job |
| Breaker | Finds an input where Rust and C disagree | The bond on a kill, or a share of 20% coverage | Gas only |
| Validator | Rebuilds each decision and signs one ballot | Subnet emissions, nothing from the fee | Gas only |

A validator no longer has to share a host with the coordinator. [`scripts/v4_operator.py`](docs/external-v4.md) gives a separate
voter a wallet-free preflight, a check-in that agrees the plan before anyone is funded, and an opt-in signer that keeps the key,
inputs and journal on the voter's machine. Only proposals and signed transactions cross a private shared folder, and the
coordinator verifies each signed envelope before relaying it. This is rehearsed on a local chain with separate processes;
**no outside operator has voted on testnet yet.** Details: [`docs/external-v4.md`](docs/external-v4.md) · [`docs/operators.md`](docs/operators.md).

## Why Bittensor

- **Verification is adversarial, so it needs a market.** A test suite checks what its author thought of. Quench pays strangers to break or prove each translation, and pays its author only after the break window ([mechanism](docs/MECHANISM.md)).
- **The work has no ceiling.** Proving the next length always takes a better prover or more compute, checking it takes milliseconds, and what nobody can prove yet is burned. That is a commodity validators can price without an opinion.
- **Yuma consensus pays the emission rounds.** Translators and breakers on subnet 692 have been paid by Yuma since epoch 8616298 (translator 58.6%, breaker 41.4% of miner emission).
- **The Bittensor EVM holds the money.** Fees, bonds, quorum-attested kills with on-chain witnesses and the 10% subnet stake all settle in `QuenchEscrow` on chain 945.
- **Deterministic judging lets every validator agree.** C and Rust run as import-free, fuel-metered WASM with a pinned rustc and clang. CI requires Linux to reproduce the committed macOS scores byte for byte.

## Status

| Proven on testnet | Not proven yet |
|---|---|
| Subnet 692 running since epoch 8616298 with Yuma payouts | An outside operator in any role |
| 12 individual jobs and two [DNS batches](docs/jobs/dns_batch_v51.md) settled | A customer-selected function or paid demand |
| Two validator accounts voting with quorum 2 | Independent ownership of those validators (both are Quench's) |
| Paid proofs and one price per fact ([scoring version 2](docs/MECHANISM.md#what-changed-in-scoring-version-2)) since round 8739630, December 25, 2026 | |
| Kills with witnesses on chain, 10% subnet staking | An advantage over a centralised fuzzing baseline ([competition.md](docs/competition.md)) |
| | Mainnet registration, or any production scale |

Rehearsed locally, not on testnet: the separate-voter protocol, with separate signer processes and directories on one machine and a disposable Anvil chain, and [jobs that run themselves](docs/desk.md) from post to payout, with every role in its own process.

Full component list: [what is real and what isn't yet](#what-is-real-and-what-isnt-yet).

---

## The problem

Memory-unsafe C still runs parsers, codecs and firmware, and neither common migration path gives you safe Rust with evidence that it does what the C did:

- **c2rust** produces `unsafe` Rust that keeps C's raw pointers.
- **One-shot LLM rewrites** come with no evidence. They are usually right: on three musl functions, all 10 one-shot translations we got, from four models, matched the C on every test and survived our breakers ([`docs/one-shot.md`](docs/one-shot.md)). But Claude Haiku 5.5's first answers were wrong 3 times in 96 on our task families, nothing says which answer is the wrong one, and a planted backdoor passes the same tests: our staged one passed a live round's 120 hidden tests 91 times out of 91 (and was broken in the window every time).

Nobody is paid to find the inputs where a translation goes wrong.

## How Quench works

| Role | Submits | Paid for |
|---|---|---|
| Translator | `#![no_std]` safe Rust, compiled under `-F unsafe_code` | surviving a break window |
| Breaker | an input where Rust and C behave differently, or a proof that there is none up to some length | the first valid break, and each length proven first |
| Validator | — | deterministic checks, then weights |

Every verdict is decided by code, never by an LLM judge:

<details>
<summary><b>All the verdicts</b></summary>

| Verdict | Meaning |
|---|---|
| `UNSAFE_RUST_REJECTED` | rustc refused `unsafe` (`-F unsafe_code` cannot be re-allowed) |
| `COMPILE_FAILED` | not valid Rust |
| `C_UB_OUT_OF_DOMAIN` | C trapped outside the comparison domain, including UBSan traps |
| `C_FUEL_EXHAUSTED` | C ran out of fuel. The case is inconclusive and carries no breaker penalty. |
| `SEMANTIC_DIVERGENCE_CAUGHT` | C and Rust disagree on a valid input: the translation is broken |
| `NO_DIVERGENCE` | they agree on this input |
| `REVEAL_MISMATCH` | revealed Rust doesn't hash to the translator's own commitment (copying someone else's commitment fails here) |
| `WITNESS_NOT_REVEALED` | a kill claim with no input to replay |
| `INSUFFICIENT_VALIDATOR_CONSENSUS` | escrow: fewer than `quorum` permitted validators attested to an accept or kill |
| `PROOF_REJECTED` | a proof that is missing, damaged, about other programs or shorter than claimed |
| `FORBIDDEN_CONSTRUCT` | the source could read the judge's files or environment at compile time (`include!`, `env!`, `#[path]`, unapproved C headers or `#embed`), so it is refused before the compiler runs |

</details>

`python scripts/attack_lab.py` runs each attack live and prints its refusal (23/23; also part of the test suite). Copying last round's answer into a new round fails in all 230 seed pairs across the 23 families; before the generated stage, 6 pairs passed because their parameter change wasn't exercised by the hidden tests ([`docs/copying.md`](docs/copying.md)).

<details>
<summary><b>Determinism, the task interface and the 20 staged families</b></summary>

C and Rust both run as WASM with no imports, in a fresh fuel-metered wasmtime store per input. Every validator gets the same result: CI replays 8 scored rounds on Linux and requires the same SHA-256 per round as the committed macOS run (`docs/determinism.txt`). rustc is pinned (`rust-toolchain.toml`): with an unpinned compiler, one of the 8 rounds differed because the breaker, whose dictionary comes from the compiled WASM, found a different witness set. clang is pinned too: C is compiled by the clang 22 inside the `ziglang` wheel (`ziglang==0.17.1` in `pyproject.toml`), the same build on macOS and Linux, so every validator gets byte-identical C WASM and the same fuel counts.

All tasks share one interface: `target(input, out) -> rc`. An `rc` of 0 or more means `out[..rc]` is the output. Each round draws fresh constants for the family and wraps it in an output stage generated from the round's seed (`quench/gen.py`), and that seed comes from a validator secret committed a round earlier and revealed only after the round. Translators receive the C and nothing else. Rebuilding the reference from this repo doesn't pay: the attack lab submits it with the exact constants and with a guessed seed, and both fail the hidden tests. A miner that parses the stage's grammar and emits Rust for it is writing a C-to-Rust translator for that subset, which is the work the subnet pays for.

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
| `ini` | whole program: config parser; names checked through signed `char`, last value wins but keeps first position, `\` continues only before `\n` |
| `csv_norm` | whole program: RFC 4180 normaliser; only CRLF ends a record, the field limit errors at the separator that would start one too many |
| `json_min` | whole program: validator + minifier; `\u` surrogate pairs re-encoded as UTF-8, each surrogate error at its own position, depth limit |
| `utf8_conv` | whole program: UTF-8 to six encodings; overlongs, surrogates and truncation each with their own code and position; replacement consumes only the valid prefix |
| `inflate` | whole program: DEFLATE stored + fixed-Huffman; Huffman codes MSB-first but extra bits LSB-first; overlapping back-references |
| `glob_match` | whole program: fnmatch with classes; range ends compared as signed `char`, step budget, leading-dot rule |
| `forth` | whole program: Forth interpreter; floored or truncated division by round, logical `rshift` vs arithmetic `2/`, calls bound at compile time |
| `b64tool` | whole program: base64 encoder/decoder; blanks tested through signed `char` (so bytes >= 0x80 are skipped), padding only after 2 or 3 symbols, wrap counts `=` |
| `hexdump` | whole program: xxd-style dump; little-endian groups pad partial groups on the left, squeezing compares with squeezed lines, padding only with the text column |
| `tar_list` | whole program: ustar/v7 lister; checksum may be the signed-`char` sum, link and directory entries own no data blocks, 100-byte names have no NUL |
| `url_norm` | whole program: RFC 3986 normaliser; escapes decoded before dot-segment removal, host lowered without lowering kept escapes, port compared as a number |

Every family passes `python scripts/check_family.py <name>`: the reference matches C on 400 inputs and under fuzzing, the per-family naive translation is caught, and generated inputs hit no C undefined behaviour.

</details>

## Incentives (summary)

- **One price.** A translation's price is fixed when it enters: a share of its round times its [quality](docs/quality.md). Its translator gets it after W = 20 unbroken rounds, or the first breaker who breaks it gets exactly the same. So hiding a bug you found loses at every discovery rate, and planting one to report it yourself gains nothing (`scripts/withholding.py`).
- **Paid proofs.** Ten input lengths from 1 to 64 bytes each pay once, to the first valid proof that reaches them. Lengths nobody reaches are burned.
- **Pre-payout audit.** In the round a survivor would pay, the validator searches it itself with the prover, the symbolic tier and a seeded fuzz, on count budgets so every replay agrees. A kill pays nobody and is recorded for `quench verify` to replay. 368/368 held-out backdoors broken, 0/23 correct references flagged ([`docs/audit-heldout.md`](docs/audit-heldout.md)).
- **Canaries.** Each round the validator plants a fresh wrong translation under an opaque id, half of them backdoors. A round counts toward the window only if a breaker found it, so knocking breakers offline cannot run out the clock. It shows that breakers were awake. Proofs show that they looked.
- **Escrow jobs** settle in test TAO through `QuenchEscrow`. Twelve individual test escrow jobs have settled alongside the two DNS batches, including [one scripted run](docs/escrow-run.md) and eleven with live miners. In the seven v2 and v3 live trials the honest Rust survived, the lookup miner returned nothing and a breaker killed the staged backdoor in the first pass. Four used [v3 with quorum 2](docs/escrow-deployments.md). Both validators have the same owner. Each survivor recovered its bond and received 0.027 τ of the 0.03 τ fee. The breaker received the killed bond and 0.003 τ was staked into the subnet in each of those four jobs.
- **Measured:** a strong model's honest mistakes are rare (Claude Haiku 5.5: 1/40 first answers wrong, 0/40 after repair on the original families; 2/28 and 0/28 on the 7 new whole programs, [`docs/difficulty-whole-programs.md`](docs/difficulty-whole-programs.md); 0/16 and 0/16 on the next 4, [`docs/difficulty-whole-programs-2.md`](docs/difficulty-whole-programs-2.md); 0/12 and 0/12 on the 3 upstream musl and SipHash functions, [`docs/difficulty-real-world.md`](docs/difficulty-real-world.md)), so breakers mainly defend against planted backdoors. On the backdoor shape the dictionary breaker was built for, plain fuzzing finds 0/18 and dictionary fuzzing 18/18 in 10 s. On held-out shapes, plain and dictionary fuzzing miss guards that pin distant bytes or an exact length; a source-level symbolic tier (Z3, following loops) solves those, usually in under a second. Over three held-out sets on 20 families, each wrapped in its generated stage, it catches 320/320 planted backdoors, against 231/320 for plain fuzzing and 254/320 with the dictionary. A trigger behind a real cryptographic hash would still escape every tier, which is the open end of the arms race breakers are paid to win ([`docs/breaker-tiers.md`](docs/breaker-tiers.md)).

Details, attacks and residual risks: [`docs/MECHANISM.md`](docs/MECHANISM.md). Evidence: [`docs/difficulty.md`](docs/difficulty.md), [`docs/backdoor-race.md`](docs/backdoor-race.md), [`docs/backdoor-heldout.md`](docs/backdoor-heldout.md), [`docs/escrow-run.md`](docs/escrow-run.md).

## Use it

[Install, translate a named function and onboard a miner or validator](docs/operators.md).
See the [fixed benchmark and all results](docs/benchmark-v1.md) and
[v4 testnet settlement and cost scenarios](docs/fee-market.md).

**Bring a function of your own project.** One command takes it out, with the helpers, types and tables it needs from other files, and
builds a job that compares everything a caller could see. It has done this for cJSON's complete parser ([guide and limits](docs/extract.md),
[example](examples/cjson)).

```bash
python -m quench extract src/packet.c parse_header -o job     # job/job.c and job/examples.txt
python -m quench prove yours.c yours.rs --fn name     # how far it can be proven, or an input that breaks it
python -m quench translate examples/base64_decode.c   # LLM translation + local break attempt + proof
python -m quench verify                               # re-check the validator's round log
```

Go-to-market pitch: [`docs/PITCH.md`](docs/PITCH.md). Next to c2rust: its output matches the C on our hidden tests but is `unsafe`, so the gate refuses it ([`docs/c2rust.md`](docs/c2rust.md)). Economics and unit costs: [`docs/ECONOMICS.md`](docs/ECONOMICS.md).

## Quick start

Requires Python 3.11 to 3.14 and rustup (the pinned rustc 1.95.0 and its wasm32 target install from `rust-toolchain.toml`). The C compiler comes with the Python dependencies.

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
cargo build --release --offline --manifest-path prover/Cargo.toml   # the prover and proof checker, no dependencies
.venv/bin/python -m pytest -q                    # also runs the attack lab and the two-validator check
.venv/bin/python scripts/attack_lab.py           # every refusal, live
.venv/bin/python scripts/determinism.py 8        # two validator processes, byte-identical scores
.venv/bin/python scripts/withholding.py          # does hiding or planting a bug ever pay? (design comparison)
.venv/bin/python scripts/prover_audit.py         # try to catch the prover lying
.venv/bin/python scripts/audit_heldout.py        # the pre-payout audit on the held-out backdoors
.venv/bin/python scripts/copying.py              # does last round's answer pass a new round?
.venv/bin/python -m quench verify                # audit the round log and its on-chain anchors
(cd contracts && forge test)
```

CI runs the Solidity and Python suites on every push. Foundry (including Anvil) enables
the two-process escrow test. Node runs the Playground WebAssembly checks. Use
`python scripts/build_playground.py` to rebuild its fixed fixtures. The browser runs
precompiled modules in a time-limited worker. Use the [CLI](#certificates) for a full
source rebuild, audit and testnet checks.

## Verify it yourself

Every claim above has a command. After the [quick start](#quick-start):

```sh
python -m quench check-proof docs/proofs/dns_parse/job.c docs/proofs/dns_parse/job.rs docs/proofs/dns_parse/proof.qp.z
python -m quench replay                                        # latest anchored emission round, re-judged
python -m quench check-cert docs/jobs/redis_multi_v4.json --anchor   # a two-breaker v4 settlement
python -m quench check-cert docs/jobs/dns_multi_v4.json --anchor
python scripts/attack_lab.py                                   # 23 attacks on the judge and the pay rules
python -m pytest -q tests/test_v4_mailbox.py -rs               # separate-voter rehearsal (needs Foundry)
```

Omit `--anchor` to replay offline. The [v4 operator guide](docs/v4-migration.md) covers planning a job, gas ceilings and resuming on the original contract.

## Testnet trials

<details>
<summary><b>Migrated libraries: musl DNS and picohttpparser, and what settlement costs</b></summary>

### Run the migrated DNS library

[Download the Rust crate](dashboard/quench-dns.zip) or [inspect its source](migrations/quench-dns/).
Three archived musl jobs now work together in a DNS packet reader. The native Rust
modules matched the C return codes and output bytes on all 3,600 checks across 3,197 distinct cases.
The package includes a runnable example, C inputs, three original testnet certificates and both batch certificates. Quench operated all participants and added the public API locally.

```sh
cargo run --offline --locked --manifest-path migrations/quench-dns/Cargo.toml --example inspect
```

### A complete library in Rust

[Download the crate](dashboard/quench-http.zip) or [read the evidence and limits](migrations/quench-http/README.md).
All five public functions of picohttpparser, the HTTP parser from the H2O server, now run as safe Rust.
Upstream's own unmodified test suite passes on it, and 200,000 native calls matched the C.
Claude wrote this one in an interactive session. It was checked with Quench's local tools and was not a subnet job.

The live subnet has translated one function from the same library. [Its chunked decoder](docs/jobs/picohttpparser_chunked_v4_run3.md) settled on testnet
on December 23, 2026, after two breakers and the audit found no mismatch. Quench ran every role.

### V5.1 reduced settlement gas by 85.3% in a repeat testnet run

[Compare both batches](docs/jobs/dns_batch_v51.md) · [Review the staking measurements](docs/v51-staking.md)

Across the same three DNS functions, V5.1 used 1,112,791 gas including the separate staking
call and three withdrawals. V5 used 7,582,619. The operator added 0.0018 test TAO to the
0.0003 fee reserve to reach a 0.0021 stake. Settlement still cost 3.71 times the small
test fee. The comparison excludes deployments and wallet funding. Quench ran every role.

```sh
python -m quench check-cert docs/jobs/dns_batch_v51.json --anchor
```

### Original V5 DNS settlement

[Batch 0](docs/jobs/dns_batch_v5.md) bonded three existing Rust sources on chain 945.
Two validators rechecked each function and two breakers submitted six signed replies.
All three withdrawals succeeded. The nine escrow transactions used 7,582,619 gas.
Per function, that was 55.2% more than the single V4 DNS reference job. The staking
debit was zero. V4 remains the default for new jobs.

```sh
python -m quench check-cert docs/jobs/dns_batch_v5.json --anchor
```

### One honest example

**[V4 job 0](docs/jobs/redis_crc16_v4.md), Redis 7.2.4 CRC16.** The paid Rust survived 400 checks and the audit. A breaker
caught the job's deliberately wrong byte-order control in 10 signed rounds, proving it searched, and withdrew 20% of the
0.03 test TAO fee. Quench operated both validators and every miner; Redis did not commission it. Replay it:

```sh
python -m quench check-cert docs/jobs/redis_crc16_v4.json --anchor
```

[Local v5 settlement benchmark](docs/settlement-gas.md) · Five functions
settled at 87% less gas per function than separate local v4 jobs. One
function saved 36.6%. The [testnet DNS trial](docs/jobs/dns_batch_v5.md) did not reproduce those savings.

</details>

<details>
<summary><b>Redis CRC16: v4 job 0 and the earlier v3 job 3</b></summary>

**V4 paid a breaker 0.006 test TAO without a fault in the paid translation.**
In [v4 job 0](docs/jobs/redis_crc16_v4.md), the breaker spotted a separate
byte-order control in 10 signed rounds. The paid Rust survived 400 checks and
the audit. The breaker withdrew 20% of the 0.03 fee. Quench operated both
validator accounts. [Replay the evidence](docs/jobs/redis_crc16_v4.json)
with `python -m quench check-cert docs/jobs/redis_crc16_v4.json --anchor`.

[Plan a v4 job or rehearse a multi-miner settlement](docs/v4-migration.md#try-the-first-phase).
The planner is read-only and the rehearsal runs on local Anvil.

**Earlier v3 trial.** [Job 3](docs/jobs/redis_crc16.md) on the quorum-2 v3 escrow used the public Redis 7.2.4
CRC16 function. Both Rust submissions passed 400 checks. A breaker caught the deliberately
incorrect submission in round one. [The surviving Rust](docs/jobs/redis_crc16.rs) completed
19 rounds and the audit. The [certificate](docs/jobs/redis_crc16.json) verified against
12 receipts, including six votes and two withdrawals. Quench operated both validators.
Redis did not commission this trial.

```sh
python -m quench check-cert docs/jobs/redis_crc16.json --anchor
```

After [setup](#quick-start), omit `--anchor` for offline replay. The trial used the
deployed protocol at `cb166479dbbc`. See [deployment status](#what-is-real-and-what-isnt-yet)
for the subsequent miner and validator upgrade.

The first upgraded validator A round was [8657735](https://evm-testscan.dev.opentensor.ai/tx/0x52f2c779cf7cf6d281c6269ce2f2d080aba5cfeda5302d911e560fb0dcb3c480).
Run `python -m quench replay --block 8657735` to check the anchor, task selection,
three translation verdicts and both recorded mismatches.

</details>

<details>
<summary><b>V4 multi-breaker settlements</b></summary>

[Two funded trials](docs/jobs/v4-migration.md) settled through the general
v4 driver. Each paid two breakers 0.003 test TAO apiece, with the paid Rust
surviving. Both validator processes and all miners belonged to Quench.
The [operator guide](docs/v4-migration.md) covers wallet requirements, gas
ceilings, and how to resume jobs on their original contract.

```sh
quench check-cert docs/jobs/redis_multi_v4.json --anchor
quench check-cert docs/jobs/dns_multi_v4.json --anchor
```

</details>

<details>
<summary><b>Studio, economics and pilot intake</b></summary>

[Open Migration Studio](https://quenchai.duckdns.org/studio) and choose one of four archived
musl trials. Replay 400 cases in the browser and download the surviving Rust,
a Markdown report and the original job certificate. No upload or wallet required.
The archive contains Quench-operated v3 trials. New testnet jobs use v4.

[Model break-even](https://quenchai.duckdns.org/studio#economics) ·
[Draft a public pilot request](https://quenchai.duckdns.org/studio#pilot) ·
[Acquisition plan](docs/ACQUISITION.md) · [Case study template](docs/TRIAL.md)

</details>

## Experiments and their limits

| Question | Result |
|---|---|
| [What does a second translator add?](docs/allocation.md) | With a shared inference budget, Qwen solved 3 of 20 tasks after repairs. DeepSeek added one. Sequential fallback reached the same 4 as parallel submission with 51 vs 65 requests. A centralized pair tied the miner pair. |
| [Do more breakers find more faults?](docs/competition.md) | All four configurations rediscovered all 67 recorded faults at least once at each budget. This local comparison found no detection advantage for the competing team. |
| [Can validators decide separately?](docs/independent-validation.md) | Two processes on a local chain independently accepted valid translations, refused a false witness and reproduced a kill. The historical testnet jobs used a single operator. |
| [Can breakers earn without kills?](docs/fee-market.md) | V4 paid 20% to a quorum-approved canary winner on testnet. The simple model breaks even at 178 jobs per month. At that volume the three-round simulation with 90% quorum loses $2.33 per breaker per month on average. V4 is the default for new jobs. |

## Upstream coverage

Nine upstream targets have run on testnet. The rotating families include musl's `dn_expand` and
`inet_pton` and the SipHash reference. Escrow jobs covered four more musl targets,
[fnmatch](docs/jobs/fnmatch.md), [dn_comp](docs/jobs/dn_comp-q2.md),
[dns_parse](docs/jobs/dns_parse.md) and [ns_parse](docs/jobs/ns_parse.md), plus [Redis CRC16](docs/jobs/redis_crc16.md)
and picohttpparser's [chunked decoder](docs/jobs/picohttpparser_chunked_v4_run3.md).
The repeated jobs test different escrow deployments. Each target uses a byte-buffer harness.

## Replay a public round

After the quick start, run one command from the repo with the virtual environment active.

```bash
python -m quench replay
```

No wallet, model key or local log is needed. The command fetches the latest anchored round
from the [read-only dashboard](https://quenchai.duckdns.org), checks the exact record bytes against
the testnet EVM and the pinned validator A sender, then compiles locally. It checks the prior
seed commitment for modern rounds, rebuilds the C, repeats the translation verdicts and
replays recorded breaker and audit kills. A mismatch or missing anchor exits nonzero.

Use `python -m quench replay --block 8622779` for the film's musl `dn_expand` round.
For a round between anchors, the bundle includes the records through the next anchor.
A newer round may still be awaiting that anchor. The server supplies the round selection and
the logged block hashes. Replay checks the signed history and the recorded outcomes.
It cannot establish freshness, observe omitted submissions, or verify Yuma payouts.
For a local log, `python -m quench verify` also walks the full history.

## Certificates

<details>
<summary><b>Round certificates, escrow job records and the GitHub Action</b></summary>

Some testnet records predate publication and contain the original commit IDs. The
[commit map](docs/commit-map.tsv) pairs each original ID with its public equivalent.
Search the first column for the recorded ID or prefix. Both revisions have the same
source tree. The original certificates and on-chain digests are unchanged.

An emission-round certificate follows one translation from acceptance to recorded maturity.

```bash
python -m quench certify 8618516:1 -o cert.json     # from the round log
python -m quench check-cert cert.json --anchor      # re-derive the C, re-run the hidden tests, walk the records, read the anchor
```

The bundle holds every round record from the one that accepted the translation to the first anchored record at or after the one that paid it. Each record carries the previous record's digest, so the one anchor transaction on the Bittensor EVM commits the whole run. The checker confirms:
- the accepted Rust is this Rust;
- the C follows from the public family code and the validator's revealed seed secret;
- the Rust passes the safe-Rust gate and the 120 hidden tests;
- the translation stayed open to breakers in every round, was never broken, and reached payout in the log.

It also states how many rounds breakers actually answered. A real one from the live subnet: [`docs/certificates/8618516-1.json`](docs/certificates/8618516-1.json) ([check output](docs/certificates/8618516-1.check.txt)).

**Escrow job records** use a separate check. For example, run
`python -m quench check-cert docs/jobs/ns_parse.json --anchor` with Foundry's `cast` on PATH.
Offline, the checker hashes the Rust, replays recorded kill witnesses and re-runs the
gate, 400 cases and deterministic audit for survivors. With `--anchor`, it also checks
the closed job, windows, quorum, all bond hashes and final states, and transaction receipts
for validator votes, on-chain witnesses, closure and v3 withdrawals against credits.
The examples, salt hash and number of breaker passes come from the record.
Withdrawals can combine credits across jobs. The check does not attribute an entire
withdrawal to this job or verify an independent operator behind each validator.

For CI pipelines, [`action.yml`](action.yml) wraps `python -m quench check-cert` as a composite GitHub Action (supporting both round certificates and escrow job records, with the `--anchor` RPC check off by default and opt-in via `anchor: true`); [`.github/workflows/verify-cert.yml`](.github/workflows/verify-cert.yml) runs it on committed certificates on every push.

</details>

## Live dashboard

**[Open the live dashboard](https://quenchai.duckdns.org)** · [Try the Playground](https://quenchai.duckdns.org/playground)

The dashboard is public and read-only. [Caddy](deploy/Caddyfile) serves HTTPS and forwards requests to the dashboard on port 8090.

![Quench dashboard](docs/dashboard.png)

`python neurons/dashboard.py --port 8080` serves a read-only view of the validator's round log:
- the break window, with every pending translation tempering toward payout;
- every round as judged: the submitted Rust, the canary the validator planted (as a diff against the accepted translation) and the exact witness bytes that broke it;
- weights, the hash-chained record with its EVM anchors, and how often each family has been drawn.

It reads the same files `python -m quench verify` checks, and it writes nothing.

## On-chain evidence (Bittensor testnet)

<details>
<summary><b>Addresses, contracts and transactions</b></summary>

| What | Where |
|---|---|
| Subnet | NetUID 692 on testnet: `btcli subnets show --netuid 692 --network test` |
| Validator (UID 0) | `5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ` |
| Translator miner (UID 1) | `5ERRFJzw1s8YkwhKrLXEEff54G8THUREMEvCjJWTBc9oz3RM` |
| Breaker miner (UID 2) | `5D7gKpsoN756Hnku5i2aJMDNCP33fivLNPDiLdDXRfXzmzbn` |
| Weights (commit-reveal) | `btcli query weights --netuid 692 --network test` |
| First Yuma payout | epoch 8616298: translator 58.6%, breaker 41.4% of miner emission |
| Round-log anchor (record digest as calldata) | [0xd5fedafc39…](https://evm-testscan.dev.opentensor.ai/tx/0xd5fedafc3950bf894b997d1466cc201de724873a1120c7f3f41720fb15c1c993); validator A anchors every sixth round (about six hours at hourly slots). Each anchor covers earlier linked records, and `python -m quench verify` reads them back |
| Escrow contract v4, quorum 2 (default) | [`0x6b053b56…Ce01`](https://evm-testscan.dev.opentensor.ai/address/0x6b053b56c96517d084aD501354D75C7b25d5Ce01) |
| Escrow contract v3, quorum 2 (legacy) | [`0x3bFfFeC4…18Bd`](https://evm-testscan.dev.opentensor.ai/address/0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd) |
| Redis CRC16, quorum-2 job 3 | [Settlement](https://evm-testscan.dev.opentensor.ai/tx/0xcb5b54c8741a22abae0b75d8c0971fd004705d1cb1c72036ff7245ab0c6777e1) · [All 12 transactions](docs/jobs/redis_crc16.md) |
| Escrow contract v3, quorum 1 (job 0 on that contract) | [`0x62501B48…6522`](https://evm-testscan.dev.opentensor.ai/address/0x62501B4843fA9Add2D9a3D96182CD10304B86522) |
| Escrow contract v2 (jobs 0–2) | [`0x1Fde4C1F…77DA`](https://evm-testscan.dev.opentensor.ai/address/0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA) |
| Escrow kill with the witness on chain | [0x636a5fe96d…](https://evm-testscan.dev.opentensor.ai/tx/0x636a5fe96ddb68b00cb667d7b39fae013399a49d1f34d473cfca0bb02c9007db) |
| Escrow close: fee split, 10% staked via 0x805 | [0xa1a2ab5baa…](https://evm-testscan.dev.opentensor.ai/tx/0xa1a2ab5baa11dc5733551344d7e8d546d4d1cd996b826792818af4d07df3d959) |

Full escrow run: [`docs/escrow-run.md`](docs/escrow-run.md).

</details>

## What is real and what isn't yet

<details>
<summary><b>Component-by-component status</b></summary>

| Component | Status |
|---|---|
| C reference to WASM with the full UBSan set plus `local-bounds` in trap mode (no ASan on WASM: out-of-bounds pointer arithmetic into another object is not caught) | real |
| Safe-Rust gate (`-F unsafe_code`) and validator shim | real |
| Witness check: fuel-metered, import-free, deterministic | real |
| 23 task families with per-round parameters: 12 whole programs (interpreters, parsers, decoders, an archive lister, a URL normaliser) and 3 real-world functions vendored verbatim from musl libc (`dn_expand`, `inet_pton`) and the SipHash reference, with their licences ([`quench/tasks/third_party`](quench/tasks/third_party/SOURCES.md)) | real |
| Testnet subnet NetUID 692: owner, a translator miner and a breaker miner registered; started | real |
| Validator and miner neurons on testnet (signed HTTP, commit-reveal of translations, weights via commit-reveal) | real, running |
| Miner incentives paid by Yuma consensus (epoch 8616298: translator 58.6%, breaker 41.4%) | real |
| Translator miner: LLM (any OpenAI-compatible API) + compile/fuzz repair loop | real |
| Prover and proof checker ([`prover/`](prover), no external crates): breakers' paid proofs, the audit's first tier, the CLI and the browser check ([`docs/proofs.md`](docs/proofs.md)) | real; paid proofs live on testnet since round 8739630 |
| Breaker miner: loop-following symbolic executor (Z3; 368/368 held-out backdoors over all 23 staged families on the current executor, 320/320 over the first 20, [`docs/breaker-tiers.md`](docs/breaker-tiers.md)), then differential fuzzing with family seeds and a constant dictionary. Run apart on 241 live targets, neither catches all: symbolic 152/152 backdoors and 9/89 mutants, fuzzing 89/89 mutants and 119/152 backdoors ([`docs/breaker-split.md`](docs/breaker-split.md)) | real |
| [QuenchEscrow v3](docs/escrow-deployments.md) | Deployed on chain 945. Four quorum-2 jobs settled with live miners and two validator accounts under one owner. |
| Request-bound responses, UID participation checks, pre-assignment WASM deduplication and separate C fuel verdicts | Deployed to six miners and both validators on testnet 692 in [ae2bcd8](https://github.com/fexx301/quench/commit/ae2bcd8f9a032930439907ad7d0e3868b4f001a7). All six miners returned request-bound replies. |
| [Named function CLI, bounded C library support and operator guides](docs/operators.md) | Installed and checked on the testnet host. The compiler accepts the documented standard headers. |
| [V4 escrow](docs/fee-market.md) | Local Foundry and Anvil tests passed. The [read-only testnet check](docs/fee-market.md#testnet-eligibility) passed for translator UID 1, breaker UID 2 and voters 0 and 3. V4 deployed alongside v3 at block 8657981 and settled [job 0](docs/jobs/redis_crc16_v4.md), [jobs 1 and 2](docs/jobs/v4-migration.md) and [job 5](docs/jobs/picohttpparser_chunked_v4_run3.md). Jobs 3 and 4 expired and were refunded. |
| [`quench extract`](docs/extract.md): one function of a C project, with what it needs from other files, as a job. Parts of the C library come from [`quench/libc.c`](quench/libc.c), tested against the system's own | real, tested locally. No customer has used it yet |
| [Escrow jobs that run themselves](docs/desk.md) on V5.1: every role watches the chain and does its own next step | Local Anvil rehearsals and tests passed. Not run on testnet yet |
| [Independent validator workflow](docs/independent-validation.md) | Separate signers verified two live jobs under one owner. An outside operator and customer-supplied job remain outstanding. |
| `QuenchEscrow` v2 at `0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA` (`contracts/src/QuenchEscrowV2.sol`) | real; Job 0 ([`docs/escrow-run.md`](docs/escrow-run.md)) used a scripted driver; Jobs 1 (`fnmatch`) and 2 (`dn_comp`) ran live miner traffic end to end |
| Validator A anchors every sixth round on the Bittensor EVM. `quench replay` checks a public round and `quench verify` reads local anchors back | real |
| Live dashboard (`neurons/dashboard.py`) over the round log | real |
| Compiling untrusted code: source screen for host file/env access, empty environment, time limit, only error lines published | real |
| OS sandbox around the compiler (Linux `bubblewrap`: read-only filesystem, no network, key directories masked; plus `RLIMIT_CPU`/`RLIMIT_FSIZE`/`RLIMIT_AS`) | real on the live server since Dec 13, 2026 (Hetzner, Ubuntu 26.04: `deploy/setup.sh` checks that bubblewrap works for the service user under AppArmor, and no fallback warning has appeared). Linux only: on macOS, compiles run with the rlimits and an empty environment, and a warning is printed |
| Native coverage-guided WASM differential fuzzer with comparison logging (`engine/`, no external crates), used by breakers in wall-clock mode | real: 27–40× the Python fuzzer on one thread, 1.5–1.7 million executions/s on 14 cores ([`scripts/bench_fuzz.py`](scripts/bench_fuzz.py), crc32, json_min and inflate, Dec 13 2026); the audit keeps the deterministic Python fuzzer |

</details>

## Prior work and independent origin

**No Quench code existed before the hackathon opened on November 27, 2026.** The first commit is dated December 8. Some of the C it translates is third-party open source, such as functions from musl, Redis and SipHash, and is credited where it is used.

Quench was designed independently. After choosing the idea, we ran a prior-art search and found [Probus](https://github.com/aryarakshit/Probus), an entry in the Bittensor Global Subnet Hackathon (Sep 2026) built on a similar core: translator and breaker miners checking C against safe Rust. We share no code with it. Since the core idea overlaps, here is how the two differ:

| | Probus (per its README; repo unchanged since Sep 12, 2026, rechecked Dec 8) | Quench |
|---|---|---|
| Bittensor layer | mocked in-process, not registered on testnet | testnet subnet NetUID 692; miners paid by Yuma consensus since epoch 8616298 |
| Breaker reward | 50% of the broken translator's score | emission rounds: exactly what the translator loses, plus pay for proven lengths. Escrow jobs: the translator's bond, in an on-chain escrow |
| Verification | native binaries, stdout compared | import-free WASM, fuel-metered, deterministic; UBSan traps rule out undefined-behaviour inputs |
| Tasks | 8 whole C programs (stdin/stdout) | 23 families (12 whole programs, 3 taken verbatim from musl libc and SipHash), all re-parameterised every round (buffer in, buffer out) |
| Hiding a found bug | pays in every case simulated (`scripts/withholding.py`, row Probus) | loses at every discovery rate, even for a bug the audit misses (row One price) |
| Audit trail | Merkle-chained ledger, offline verify | hash-chained round log; `quench verify` also re-judges logged rounds from scratch |
| Economics | none | `QuenchEscrow` on the Bittensor EVM: bonds, quorum-attested kills with on-chain witnesses, 10% of each fee staked to the subnet via 0x805 |

We credit Probus for reaching this design space first.

## License

MIT
