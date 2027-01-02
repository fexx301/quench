# Break it or prove it

Tests and fuzzing can only show that nobody has found a bug yet. Quench miners can now also show that there is none, for every
input up to a length, and get paid for it. The result is a file. Anyone can check it in milliseconds, without trusting the
miner, the validator or us.

```
$ python -m quench check-proof docs/proofs/dns_parse/job.c docs/proofs/dns_parse/job.rs docs/proofs/dns_parse/proof.qp.z
valid: the Rust matches the C on every input of up to 26 bytes, at every output capacity
```

Those are more than 10^62 inputs. Nobody will ever test them all. That is one of the easier programs, though: on most of the subnet's live
tasks the included prover stops at [1 to 4 bytes](#why-a-market-needs-this). When a function always takes the same number of bytes, a proof can
leave nothing out: [these four](../examples/trezor) cover every input of the hash functions that Bittensor, Bitcoin and Ethereum are built on, one step each, and every signature that Trezor's wallet can encode. [Check one in your browser](https://quenchai.duckdns.org/playground),
or read the [proofs for all six functions the testnet has paid for](proofs/README.md).

## Why a market needs this

Breakers are paid for finding wrong translations. But good models are rarely wrong, so an honest breaker mostly searches, finds
nothing and earns nothing. The better the translators get, the less reason anyone has to check them. This is known as the
verifier's dilemma, and most systems answer it with planted faults, as Quench does with its canaries. A planted fault shows that
somebody is awake. It does not show that anybody looked at the real work.

A proof does. It cannot be written without covering every input it names. So Quench pays for both outcomes: **break it**, and take
the translation's price, or **prove it**, one length at a time.

| Proven length pays | 1 | 2 | 4 | 8 | 12 | 16 | 24 | 32 | 48 | 64 bytes |
|---|---|---|---|---|---|---|---|---|---|---|

Each length is worth the same and is paid once per translation, to the first valid proof that reaches it. Proofs count from a translation's second round on, so everybody has at least an hour to find one. The longer ones are open
for almost every program, which is the point: there is always a harder one, and better provers win it. Lengths nobody reaches are
burned, not shared out. This is what the included prover does with 20 seconds a length on one laptop core, on the 23 task families as
they are served live. It is the bar another miner has to beat (`python scripts/proof_ladder.py`):

| Proven to | Families |
|---:|---|
| 64 bytes | `tar_list` |
| 8 bytes | `b64tool`, `inet_pton` |
| 4 bytes | `wire_frame`, `leb128`, `lz77`, `tlv`, `fmt`, `glob_match`, `forth`, `hexdump`, `url_norm`, `dn_expand` |
| 2 bytes | `crc32`, `ini`, `csv_norm`, `json_min`, `utf8_conv`, `inflate`, `siphash` |
| 1 bytes | `rle`, `vm`, `calc` |

Climbing also finds bugs. At each length the prover either finishes the proof or meets the input that breaks the translation.

## What a proof says

For these two exact programs, on **every input of up to N bytes** and at **every output capacity** the interface allows (0 to 4096):
whenever the C is defined, the Rust finishes, returns the same value and writes the same bytes.

And what it does not say:

- **Nothing about longer inputs.** A bug that needs 40 bytes to trigger is out of reach of a proof for 16. Breakers search there,
  and the job pages also carry proofs around real, longer examples.
- **Nothing about floating point.** The prover does not support it and refuses programs that use it. Tests and attacks still cover them.
- **Nothing where the C is undefined.** There the C traps under UBSan, and no translation could be right or wrong.
- **It is about the compiled WebAssembly** that Quench judges with pinned compilers, not about a native build made elsewhere.

## How it works

1. **One run for all inputs.** The prover executes both compiled programs with unknown input bits. Every value becomes a small
   circuit instead of a number, and paths that meet are merged, so the work follows the length of the code and not the number of
   inputs.
2. **One question.** Is there an input on which the C is defined and the Rust traps, returns something else or writes a different
   byte? The prover rebuilds the circuit from the inputs up. Wherever it can prove that a new wire equals an earlier one, it keeps
   only the earlier one, so the two programs grow together until little is left to ask. Sums get a rule of their own, because two compilers
   rarely add in the same order: once their parts are equal, [so are they](../prover/src/sums.rs). If the answer is yes, it is a real input.
3. **A file that needs no trust.** Each step in a proof lists the earlier steps that force it. The checker does the same rebuilding
   from the two programs and accepts a merge only if the steps force it. It never searches or guesses. It also does not believe the
   prover about which memory addresses or loop counts can occur: any case left out would itself be an answer to the question.

The [crate](../prover) is about 4,000 lines of Rust with no dependencies. What must be right for a proof to mean anything is more than the
150 lines that replay its steps: it is also the 2,200 or so that read the two programs and turn them into circuits, which the checker shares
with the prover. A mistake there could fool both, so [we try hard to find one](#have-we-tried-to-catch-it-lying). The same code runs on validators, on miners and, as
177 KB of WebAssembly, in the browser. Proofs made before December 26, 2026, without the rule for sums, are still accepted.

None of the ingredients is new. Symbolic execution, SAT sweeping and replayable proofs come from decades of hardware and compiler
verification, and [VERT](https://arxiv.org/abs/2404.18852) used model checking on Rust written by language models.
[Conjectures](https://subnetalpha.ai/subnet/conjectures/) already pays Bittensor miners for proofs in mathematics. What we have not
found elsewhere is a market that pays for proofs that a translation of real code is right, next to one that pays for breaking it.

## Have we tried to catch it lying?

A wrong proof would be worse than none, so the prover is attacked too. `python scripts/prover_audit.py` does this, on all 23 task
families as they are served live and on all six paid jobs. With `--rounds` it does the same to the translations miners submitted.

| Runs of December 26 and 29, 2026 | Families and paid jobs | Translations from live rounds | Random sums |
|---|---:|---:|---:|
| Programs | 29 | 214 | 1,500 |
| Runs in the circuit and in the real sandbox | 17,400 | 115,200 | |
| **Runs that differed** | **0** | **0** | |
| Wrong versions broken, each with an input that reproduces | 599 | 247 | 391 |
| Proofs that then faced every input of up to 2 bytes | 290 | 278 | |
| Proofs of longer inputs that then faced random attack | 81 | 0 | 905 |
| Undecided in 5 or 6 seconds, so nothing was claimed | 39 | 98 | 204 |
| **False claims** | **0** | **0** | **0** |

- **Every input tried.** There are only 65,793 inputs of up to 2 bytes. After a claimed proof at that length, the real sandbox runs
  every one of them.
- **Random sums.** The rule that two sums are equal in whatever order they were added is the newest part of the checker, so it has an
  attack of its own (`--sums`). It writes random calculations twice, the Rust in another order and half of the time with something small
  wrong in it, and compares every pair on 2,000 inputs.
- **Damaged and borrowed proofs.** Changing one bit, cutting the end, claiming a longer length or offering a proof for another
  program is refused. The [attack lab](../scripts/attack_lab.py) runs these through the validator's own code.
- **Two systems.** All 46 programs in the families compile to the same code on macOS and Linux, so a proof made on one holds on the
  other. CI repeats this with whole scored rounds.
- **A standing alarm.** If a breaker ever submits an input inside a length that was proven, the kill counts and the validator logs an
  alarm, because the prover must be wrong. It has never fired in our tests.

## Limits we know of

- **Interpreters and dense arithmetic are hard.** The table above is the honest state: most live tasks stop between 2 and 8 bytes in
  20 seconds. Upstream functions without the round's extra arithmetic get much further, 64 bytes for Redis's checksum.
- **It has missed real bugs.** [Six translations](../README.md#it-has-already-caught-six) by our honest miner passed 120 hidden tests and were wrong, and
  breakers caught them. The prover shows that the first four are right for every input of up to 4 bytes, and the other two for up to 2. The bugs need longer ones, where it runs out of time. Proofs
  and breakers cover different ground, and Quench pays for both.
- **Mechanical translations are much harder to prove.** Output from our rules translator emulates C's memory. On one live task its
  proof for a single byte takes 17 seconds, where the ordinary Rust is proven for 8 bytes in about one. Plain code is also provable
  code.

## Use it on your own code

```sh
cargo build --release --offline --manifest-path prover/Cargo.toml
python -m quench prove yours.c yours.rs --fn your_function --seconds 60 -o yours.qp
python -m quench check-proof yours.c yours.rs yours.qp --fn your_function
```

The second line prints either how far the proof reaches or an input that breaks the translation. No wallet, model or network is
needed.

Keep the proof next to the code and let CI check it. If a later edit changes what the Rust does on any covered input, the proof no
longer holds and the build fails:

```yaml
- uses: fexx301/quench@main
  with: { c: legacy/crc16.c, rust: src/crc16.rs, fn: crc16, proof: src/crc16.qp }
```
