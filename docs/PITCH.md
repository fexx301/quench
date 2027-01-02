# Quench: go-to-market pitch

**AI can rewrite your C code in Rust. Quench pays miners to catch it when it's wrong, and to prove it when it's right.**

Between December 23, 2026 and January 2, 2027, six translations by our AI miner passed all 120 hidden tests and were still wrong. Each time another miner found an input
that shows it, and the translator earned nothing for that answer. The last one was caught by [a miner from outside](MECHANISM.md#the-first-miners-from-outside), after three other breakers had missed it.
A team that trusted the tests would have shipped the bugs, and more tests would hardly have helped: of 2,000 more for each, [not one noticed four of the six](../README.md#it-has-already-caught-six).
Judge the last of those rounds again yourself with `python -m quench replay --block 8794074`.

You don't have to take our word for good Rust either. [Open the playground](https://quenchai.duckdns.org/playground#wallet) and press **Check every
step**: your own device replays the proof that our Rust for the hash function Bittensor runs on is right for every possible input.

## The problem

The functions that cause memory-safety CVEs are the ones that parse and decode untrusted bytes:
length-prefixed formats, decompressors, URL and config parsers. US agencies have pushed a move to
memory-safe languages since 2022 (NSA, then CISA, then the White House ONCD), and DARPA's TRACTOR
program funds automated C-to-Rust translation. How large the problem is, from primary sources (read December 13, 2026):

- **Microsoft:** "~70% of the vulnerabilities Microsoft assigns a CVE each year continue to be memory safety issues" ([MSRC, July 16, 2019](https://www.microsoft.com/en-us/msrc/blog/2019/07/a-proactive-approach-to-more-secure-code)).
- **Chromium:** "Around 70% of our high severity security bugs are memory unsafety problems", over 912 high or critical bugs since 2015 ([chromium.org](https://www.chromium.org/Home/chromium-security/memory-safety/)).
- **Android:** memory-safety issues "accounted for 76% of Android vulnerabilities in 2019, and are currently 24% in 2024" as development shifted to memory-safe languages ([Google Security Blog, September 25, 2024](https://security.googleblog.com/2024/09/eliminating-memory-safety-vulnerabilities-Android.html)). Google's point is that most of that drop came from writing *new* code in safe languages; old code gets safer with age. Quench is for the old C that teams still decide to move: the untrusted-input parsers below.
- **CISA:** manufacturers "should publish a memory safety roadmap by the end of 2025" for existing products ([Product Security Bad Practices v2.0, January 17, 2025](https://www.cisa.gov/resources-tools/resources/product-security-bad-practices); non-binding guidance).
- **DARPA:** TRACTOR "aims to automate the translation of legacy C code to Rust" ([darpa.mil](https://www.darpa.mil/research/programs/translating-all-c-to-rust)).

Automated translation paths today leave a gap between safety and evidence:

- **Transpilers** (c2rust) preserve the C's behaviour by keeping its `unsafe`: on four of our tasks, c2rust's output matched the C on 120/120 hidden tests, and our safe-Rust gate refused all four ([c2rust.md](c2rust.md)).
- **One-shot LLMs** produce safe-looking Rust with no evidence attached ([one-shot.md](one-shot.md)); someone still has to review or test every line, and review is the bottleneck.
- **Published Rust** is no safer bet. We checked 19 packages from crates.io against C code for the same job, and [eight go wrong on some input](ports.md), one of them with 689 million
  downloads. One maintainer [released a fix](https://github.com/snakehand/heatshrink/issues/7) two days after our report.

## The product

Send a self-contained C function and examples. Quench returns safe Rust and evidence of
how it performed under testing and adversarial search. A single input that produces different
results on defined C behaviour can disqualify a translation. Where a [proof](proofs.md) is attached, no such input exists up to its
length. Beyond that length, survival is evidence and not proof.

**What a buyer keeps** is a file. Their own security team can replay it in milliseconds, without trusting Quench, its miners or the
model that wrote the code. All [six functions paid for on testnet](proofs/README.md) have one. The files cover every input of up to 3 to 36 bytes, depending on the function.

| | Emission rounds | Test escrow jobs |
|---|---|---|
| What runs | One of 23 rotating task families | Supplied C, a byte-buffer harness and examples |
| Tests | 120 family-specific cases seeded after commits | 400 cases including supplied examples and seeded mutations |
| Break window | 20 counted rounds per validator, about 20 hours when every canary is found | The two migration trials used 24 or 30 break blocks and 30 audit blocks. The number of breaker passes varies. |
| Evidence | Hash-linked records. Validator A anchors every sixth round, about every six hours. | Bond hashes and decisions on the EVM, recorded counterexamples, settlement and withdrawals |
| Try it | `python -m quench replay` fetches and rejudges a public round without a wallet | `python -m quench check-cert docs/jobs/ns_parse.json --anchor` replays the evidence and reads the escrow and receipts |

[The film's round certificate](certificates/8622779-1.json) follows the honest `dn_expand` translation
through payout. [CI](../.github/workflows/verify-cert.yml) checks both record types offline.
The [verification guide](REFERENCE.md#certificates) explains what the optional chain checks cover.

## How the options compare

| Approach | Memory-safe output | Behavioural evidence included | Scope and trade-offs |
|---|---|---|---|
| **c2rust-style transpilers** | No: output is `unsafe` and unidiomatic ("merely the first step in a longer migration process", [c2rust README](https://github.com/immunant/c2rust)). On 4 of our tasks, C2Rust 0.22.1 was refused 4/4 by `-F unsafe_code` ([c2rust.md](c2rust.md)). | Preserves C semantics ("test suites should continue to pass", [c2rust README](https://github.com/immunant/c2rust)); matched C on 120/120 hidden tests and 5 s fuzzing on all 4 tasks when `unsafe` was allowed ([c2rust.md](c2rust.md)). | Handles whole multi-file C projects via `compile_commands.json`, but leaves the `unsafe`-to-safe refactoring work to engineers or another tool. |
| **One-shot LLM rewrites** | Usually compiles as safe Rust under `-F unsafe_code`. | None attached. On three upstream musl functions (`fnmatch`, `dn_comp`, `inet_pton`), 10 of 10 replies from four models matched the C on all unit and hidden tests and survived our breakers and audit; 8 of 18 calls returned no reply under the token/time cap ([one-shot.md](one-shot.md)). Across 96 first answers from Claude Haiku 5.5 on our task families, 3 of 96 were wrong, and a planted backdoor passed 120 hidden tests 91/91 times. Right and wrong answers look the same until checked. | Fast and cheap (~$0.0005/call on Haiku 5.5); works on arbitrary snippets, but leaves verification and review on the buyer. |
| **Manual rewrite** | Yes: idiomatic safe Rust (e.g. ISRG Prossimo's `ntpd-rs`, `sudo-rs`, `zlib-rs`, [memorysafety.org](https://www.memorysafety.org/)). | Whatever test suite, fuzzing and third-party audit the team builds and funds separately. | Handles multi-file architecture, concurrency, FFI and performance tuning, at high engineering cost and regression risk ([Google Security Blog](https://security.googleblog.com/2024/09/eliminating-memory-safety-vulnerabilities-Android.html); [DARPA TRACTOR](https://www.darpa.mil/research/programs/translating-all-c-to-rust)). |
| **Quench** | Yes: `#![no_std]` safe Rust compiled under `-F unsafe_code`. | A [proof](proofs.md) for every input up to a stated length, checkable in a browser. Replayable certificate (`python -m quench check-cert`, or in CI via [`action.yml`](../action.yml)): 400 cases including supplied examples, an open break window where outsiders take the translator's bond for any C-defined counterexample, a deterministic pre-payout audit and an on-chain anchor/escrow record. | **Quench's cuts:** takes single self-contained `bytes in → bytes out` functions (with explicit glue for any libc helpers); multi-file C extraction and libc shims are **roadmap stage 5**. Proofs cover short inputs, and shorter ones for interpreters and checksums. Beyond them, survival is bounded adversarial evidence from the window's breakers. |

## How the live subnet handled staged attacks

NetUID 692 on testnet runs honest miners next to **staged cheaters**, all under one test owner key and
labelled on the [dashboard](REFERENCE.md#live-dashboard). After 160 rounds of validator A (Dec 13, 2026):

| Miner | What it does | Result | Earned |
|---|---|---|---|
| Honest translator | LLM with a compile-and-fuzz repair loop | 147 of 147 accepted, 117 paid | 57% of all round scores |
| Backdoor planter | translates honestly, then hides a trigger that returns a wrong answer | passed the hidden tests 91 of 91 times, broken inside the window 91 of 91 | **0** |
| Lookup cheat | reads the family and every constant back out of the C, submits the public reference | rejected 89 of 89 (every task ends in a stage generated from a secret seed) | **0** |
| Lazy breaker | never searches | no kills, no canaries | **0** |

Copying an earlier round's answer fails in 230 of 230 seed pairs. Live numbers are on the dashboard.

## Who buys first

**Teams with a few small C functions that must not be wrong.** Three groups, in the order we would call them:

1. **Whoever ships code that guards keys or money.** Their cryptography is made of small functions over bytes, which is what we handle best: we can take
   [106 of the 205 functions](extract.md#code-that-guards-money) in the crypto library of Trezor's hardware wallets. Our Rust for four of them, the steps
   of the hash functions that Bittensor, Bitcoin and Ethereum are built on and an encoder for signatures, is [proven for every possible input](../examples/trezor). The
   searches took between three seconds and three minutes. Specialist firms
   prove such code too, as projects done by experts. These teams also hold cryptocurrency already, so paying on a chain is not new to them. The rest of a
   wallet fits less well: across eight wallet projects it is 376 of 2,525 functions, 15%, because their apps call a vendor's kit.
2. **Rust consultancies** that are paid to migrate a C program, and have to defend the result in a review ([plan](ACQUISITION.md)).
3. **Makers of firmware and network software** whose parsers read bytes from strangers: DNS, HTTP, URLs, config files.

We have asked none of the first group yet, and nobody but us has bought anything. Trezor is an example, not a customer.

**What they can buy today** is small on purpose: [a signed check](service.md) of Rust that they already have, priced at $0.10 and paid in testnet credit for now. It needs no trust in our miners, and
whoever tries it sees a proof or a counterexample in half a minute. The next step up is a [job](desk.md) with bonds and a bounty for breaking the result.

**Wedge:** run Quench over well-known open-source C decoders and publish the certificates and the
kills. Nine pieces of upstream code have already run on the live subnet (musl's `fnmatch`, `dn_comp`,
`dns_parse`, `ns_parse` with `dn_skipname`, `dn_expand` and `inet_pton`, plus the SipHash reference, [Redis CRC16](jobs/redis_crc16.md) and picohttpparser's [chunked decoder](jobs/picohttpparser_chunked_v4_run3.md)).
The next ones (`inet_aton.c`, `inet_ntop.c`, `ether.c`, `strverscmp.c`) are named in
[ECONOMICS.md](ECONOMICS.md#go-to-market). A public kill of plausible-looking translated code is the clearest demo. From there, a CLI (`python -m quench translate file.c`) and a GitHub Action ([`action.yml`](../action.yml), running in [`.github/workflows/verify-cert.yml`](../.github/workflows/verify-cert.yml)) so migrating teams can verify certificates as a CI step.

## Settlement costs

[Two testnet batches](jobs/dns_batch_v51.md) used the same three DNS submissions. Moving staking out of the close reduced settlement gas by 85.3% in the second run, including the extra transaction. The operator contributed 0.0018 test TAO to the stake and settlement gas still cost 3.71 times the test fee. This is evidence of lower execution cost on one workload. Demand and profitability remain open questions.

## How it makes money

Twelve individual jobs, two [DNS batches](jobs/dns_batch_v51.md) and one [job with nobody in charge](desk.md#the-first-one-on-testnet) settled across [six testnet deployments](escrow-deployments.md).
Eleven individual jobs involved live miners. The last three V4 trials ([jobs 1 and 2](jobs/v4-migration.md), [job 5](jobs/picohttpparser_chunked_v4_run3.md)) paid two breakers each for checking a translation that survived. One operator controlled both
validator accounts and the participating miners.

- Translators bond their submissions. A confirmed mismatch pays the bond to the breaker.
- In [v4 job 0](jobs/redis_crc16_v4.md), 70% of the test fee went to the surviving
  translator, 20% to the breaker for verified coverage and 10% to subnet staking.
- The [monthly simulations](fee-market.md) show how job volume and voting reliability
  affect the chance of covering operating costs.

Measured costs per translation: an LLM attempt costs about $0.0005, judging takes under 0.3 s, and
the v4 trial used 0.01480808 test TAO in job gas ([accounting](jobs/redis_crc16_v4.md#accounting)). A verdict is two
deterministic WebAssembly runs, not a model's opinion, so adding validators adds re-checks, not
disagreements.

### Proposed pricing tiers (untested with buyers)

Each tier corresponds to a column in [ECONOMICS.md](ECONOMICS.md#when-fees-can-replace-emissions)
($5, $20 and $50) and to the variable cost estimate in [throughput.md](throughput.md) ($0.0005 per
LLM attempt + $0.0033 per 20 break rounds at 3 breakers × 10 s/round and an assumed $0.02/vCPU-hr,
excluding escrow gas).

| Tier | Proposed fee | Break window | Min translator bond | Estimated variable cost (before gas) | Jobs/month to cover 50 miners' servers | Fit |
|---|---|---|---|---|---|---|
| **Standard** | **$5** / function | 20 break rounds (600 CPU-s) | 1× fee ($5 in TAO) | ~$0.004 | 79 | Small self-contained helpers and codecs |
| **Parser** | **$20** / function | 60 break rounds (1,800 CPU-s) | 1× fee ($20 in TAO) | ~$0.011 | 20 | Untrusted-input parsers and decoders (e.g. `fnmatch`, `dn_comp`, `dns_parse`, `ns_parse`) |
| **High-assurance** | **$50** / function | 180 break rounds (5,400 CPU-s) | 2× fee ($100 in TAO) | ~$0.031 | 8 | Security-critical parsers, or re-opens when new breaker tools land |

These are proposed search budgets. The test contract measures windows in blocks. The current test bond is 0.01 τ on a 0.03 τ fee.

The tiers assume successful staking of 10% of each fee. In the 20-round simulation with a bond equal to the fee, hiding a bug loses money when the outside discovery probability is at least 5% per round
([MECHANISM.md](MECHANISM.md#why-w--20-the-hiding-simulation)). Customers without TAO would pay
through a hosted front end that takes card payment and posts the TAO escrow on their behalf
(**planned, not built**).

## Why Bittensor

**Why not one company on its own servers?** It could run the same tests, and for a single job it may be cheaper. Two things would be missing:

- **Somebody who gains when the answer is wrong.** A company that translates, tests and signs has every reason to stop looking. Here, whoever finds
  the mistake takes the author's pay, and has no other way to earn it.
- **Tools the company does not have.** Our prover stops at 4 bytes on 20 of the 23 live task families. A stranger with a better one can register
  today, take the rewards that ours leaves open, and keep the method private. A company would have to find and hire that person first.

That is the design. The first two [miners from outside](MECHANISM.md#the-first-miners-from-outside) joined on January 1 and 2, 2027, in swaps. One of them caught a mistake that nobody had planted and that three breakers had missed. That is one find, with our own software:
a start, and not a result yet.

Quench aims to attract independent breakers by paying for counterexamples, and for proofs that there are none. The current testnet exercises both with one operator. On the live targets, no one
method is enough: run alone, the symbolic tier catches every backdoor (152/152) but only 9 of 89 mutants,
and the fuzzer catches every mutant but misses 33 backdoors ([breaker-split.md](breaker-split.md)).

In a [translation replay](allocation.md) across 20 task families, Qwen alone solved three after repairs. DeepSeek solved one additional family. A sequential fallback reached all four with fewer requests than parallel submission. A centralized coordinator could obtain the same candidates. The case for open entry depends on attracting strategies the coordinator would otherwise have missed.

A [fixed-budget comparison](competition.md) tested one hybrid breaker, two replicas,
two specialists and a three-way competition. All four detected 201 of 201 known-fault
trials at 1.5 worker-seconds. The question for outside operators is whether new methods
find additional mismatches on unseen inputs. Bittensor makes it possible to pay the first
successful method without deciding in advance which search strategy should win.

- Open registration, so anyone can join as a translator or a breaker.
- Yuma consensus over deterministic verdicts, so validators agree byte for byte (CI replays rounds on
  Linux and macOS and requires identical hashes).
- Emissions that pay for checking good work before customers arrive. Good models are rarely wrong, so a market that pays only for
  bugs leaves nobody to check. Quench pays for each input length proven first, and there is always a harder one.
- Pay that is hard to game by owning more miners. Every fact has one price and is paid once, [what translations have in common is paid
  once](copying.md#near-copies-in-the-same-round), and what nobody earns is burned. A separate model call for each miner still gets past that.
- dTAO, so the fee buyback ties customer revenue to the subnet.

The [separate validator process](independent-validation.md) verifies bonded code and
witnesses against chain data before voting. Two processes passed a local EVM rehearsal.
Two outside operators have [run our breaker](MECHANISM.md#the-first-miners-from-outside) in the emission rounds so far, in swaps, and none has run a paid job. Three outside teams have [attacked the pay rule](MECHANISM.md#checked-from-outside). What they found led to scoring versions 5 and 6. The [fee experiment](fee-market.md) also
shows why volume matters. With 50 miners, $5 jobs and perfect translations, the proposed
20% coverage share needs 178 jobs a month for the average breaker to cover server costs
without emissions. The pricing table gives only the aggregate server floor.

## Mainnet roadmap

Target dates are plans; the status column is what exists today.

| Stage | Target | What ships | Status |
|---|---|---|---|
| 1. Testnet | done | Live subnet with staged adversaries, certificates, anchored round log, escrow, seed commitments | live on NetUID 692 since Dec 8, 2026, on a hosted server since Dec 13 |
| 2. Pre-mainnet hardening | Dec 2026 | OS sandbox around the compiler on a Linux host, a public dashboard, an escrow quorum of 2 or more validators, more upstream C | sandbox and public dashboard live since Dec 13; eight individual quorum-2 jobs and two DNS batches settled with two validators under one owner. Nine upstream targets have run. Done when an outside validator re-judges the round log and agrees |
| 3. Mainnet registration | Q1 2027 | Register the subnet (current mainnet registration cost: **192.40 τ**, dynamic — exact `192.399998289 τ`, queried via `btcli subnets create-cost --network finney` on Dec 13, 2026 at 13:44 UTC / 14:44 WAT; funded by an incubation program or validator/launch partner, not self-funded). Emissions run the rotating task families so translators and breakers compete from day one | done when outside breakers find canaries every round |
| 4. First paid jobs | Q2 2027 | Open-source parser certificates published. Escrow on EVM mainnet. Design-partner pilots with teams migrating decoders | done when a first customer fee closes on chain with a buyback |
| 5. Scale | H2 2027 | Function extraction from multi-file C, libc shims, longer windows sold as higher-assurance tiers | a multi-file library certified function by function, plus a breaker share of fees ([ECONOMICS.md](ECONOMICS.md#when-fees-can-replace-emissions)) |

**The ask:** incubation or a validator partner (Bitstarter is one example) to take Quench from stage 2 to stage 4: independent outside validators for quorum > 1, mainnet subnet registration funding, and initial parser migration pilots.
