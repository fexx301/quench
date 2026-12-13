# Quench: go-to-market pitch

**Safe Rust from legacy C, with a certificate that it does what the C did and a standing bounty on proving it wrong.**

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

But teams still face two bad options:

- **Transpilers** (c2rust) keep the C's behaviour by keeping its `unsafe`. On four of our tasks, c2rust's output matched the C on 120/120 hidden tests, and our safe-Rust gate refused all four ([c2rust.md](c2rust.md)).
- **An LLM** gives safe-looking Rust with no evidence that it behaves like the C. Someone still has to
  review every line, and review is the bottleneck.

## The product

Send one C function. Get back Rust that compiles with `unsafe` forbidden, plus a certificate that anyone
can re-check without trusting us (`python -m quench check-cert`). The certificate says:

1. The Rust matched the C on 120 hidden tests, seeded by a block that didn't exist when the translation
   was committed.
2. It then sat in a **break window** for 20 rounds. Any breaker who found one input where Rust and C
   disagree would have taken the translator's pay, and none did.
3. Every round of that history is hash-chained, and the chain is anchored on the Bittensor EVM about
   once an hour, so each anchor covers every earlier round.

[A real certificate from the live subnet](certificates/8618516-1.json) passes all 11 checks.

## Why the guarantee holds: the live subnet, attacked on purpose

NetUID 692 on testnet runs honest miners next to **staged cheaters**, all under one test owner key and
labelled on the [dashboard](../README.md#live-dashboard). After 71 rounds (Dec 9, 2026):

| Miner | What it does | Result | Earned |
|---|---|---|---|
| Honest translator | LLM with a compile-and-fuzz repair loop | 60 of 60 accepted, 32 paid | 54% of all round scores |
| Backdoor planter | translates honestly, then hides a trigger that returns a wrong answer | passed the hidden tests 5 of 5 times, broken inside the window 5 of 5 | **0** |
| Lookup cheat | reads the family and every constant back out of the C, submits the public reference | rejected 5 of 5 (every task ends in a stage generated from a secret seed) | **0** |
| Lazy breaker | never searches | no kills, no canaries | **0** |

Copying an earlier round's answer fails in 230 of 230 seed pairs. Live numbers are on the dashboard.

## Who buys first

Teams moving parsers and decoders out of C: embedded and firmware vendors, networking stacks, and
open-source maintainers under memory-safety pressure. These functions fit Quench's entry point
(`bytes in → bytes out`). Every task family on the subnet is one, from LEB128 and TLV to INI, CSV,
JSON, UTF-8, DEFLATE, a tar lister and a Forth interpreter. Three families are upstream code taken verbatim: musl libc's DNS name decoder (`dn_expand`) and address parser (`inet_pton`), and the SipHash reference.

**Wedge:** run Quench over well-known open-source C decoders and publish the certificates and the
kills. A public kill of plausible-looking translated code is the clearest demo. From there, a CLI
(`python -m quench translate file.c`) and a CI step for teams already migrating.

## How it makes money

A customer posts the C and a fee to `QuenchEscrow` on the Bittensor EVM. This was tested end to end on
Dec 8 ([run](escrow-run.md)), and each step below is a contract call:

- Translators post a **bond** with their translation. A breaker's kill pays the bond to the breaker.
- Translations that survive the window split the **fee**.
- **10% of every paid fee is staked into the subnet** (precompile 0x805). Customer volume buys the
  subnet's own token, so the subnet earns from customers as well as from emissions.

Measured costs per translation: an LLM attempt costs about $0.0005, judging takes under 0.3 s, and
escrow gas for a whole job is about 0.0005 τ ([ECONOMICS.md](ECONOMICS.md)). A verdict is two
deterministic WebAssembly runs, not a model's opinion, so adding validators adds re-checks, not
disagreements.

**Pricing (proposal):** per function, scaled by C size and window length. A longer window buys more
attack time and a stronger certificate. The minimum bond scales with the fee, so a translator always
has more at stake than a breaker needs to justify searching.

## Why Bittensor

The guarantee comes from outsiders who are paid to break the code. That needs an open market of
independent breakers, which a single company's test suite can't supply. Bittensor provides:

- Open registration, so anyone can join as a translator or a breaker.
- Yuma consensus over deterministic verdicts, so validators agree byte for byte (CI replays rounds on
  Linux and macOS and requires identical hashes).
- Emissions that keep breakers searching before customers arrive. A canary hidden in every round
  pays breakers for proving they're awake.
- dTAO, so the fee buyback ties customer revenue to the subnet.

## Mainnet roadmap

| Stage | What ships | Done when |
|---|---|---|
| 1. Testnet (now) | Live subnet with staged adversaries, certificates, anchored round log, escrow, seed commitments | already live on NetUID 692 |
| 2. Pre-mainnet hardening | OS sandbox around the compiler on a Linux host, an escrow quorum of 2 or more validators, more upstream C families (three run today), a public dashboard | an outside validator re-judges the round log and agrees |
| 3. Mainnet registration | Register the subnet. Emissions run the rotating task families so translators and breakers compete from day one | outside breakers find canaries every round |
| 4. First paid jobs | Open-source parser certificates published. Escrow on EVM mainnet. Design-partner pilots with teams migrating decoders | first customer fee closes on chain with a buyback |
| 5. Scale | Function extraction from multi-file C, libc shims, longer windows sold as higher-assurance tiers | a multi-file library certified function by function |

**The ask:** incubation (Bitstarter) to take Quench from stage 2 to stage 4.
