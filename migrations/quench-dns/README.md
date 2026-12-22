# Quench DNS

Read a DNS response from a file, extract its answer bytes or compress a list of names. This Rust crate combines surviving submissions from three Bittensor testnet jobs based on musl v1.2.5. It has no third-party Rust dependencies and uses `no_std` with `alloc`.

## Run the example

From this directory, with the project's Rust 1.95 toolchain, run

```sh
cargo test --locked --offline
cargo run --locked --offline --example inspect
```

The example builds a small DNS response in memory and prints

```text
DNS id 0x1234 · 1 questions · 1 answers
"example.com" · type 1 · TTL 3600 s · 93.184.216.34
Answer payload · 4 bytes at offset 41
```

To inspect an existing binary DNS message, append `-- packet.bin` to the second command. Supply a single message without network headers or the TCP length prefix. No network request, wallet or model is needed.

## Use the crate

Point a Cargo dependency at the unpacked directory with `quench-dns = { path = "../quench-dns" }`.

```rust
use quench_dns::{parse, compress_names};

let mut wire = compress_names(12, &["example.com"]).unwrap();
wire[5] = 1; // one question
wire.extend_from_slice(&[0, 1, 0, 1]); // A, IN
let message = parse(&wire).unwrap();
assert_eq!(message.records[0].name, b"example.com");
```

The packet and the serialized result each have a 4,096-byte limit. The expanded form can exceed this limit even for a short packet. Compression accepts up to eight names and a zero-filled prefix of 0–15 bytes. The full parser preserves names as bytes and retains raw record data. Resolve any embedded compression offsets against the original message. The compact answer parser exposes the low byte of each record type and treats a nonzero response code as no answers.

## What the evidence covers

| musl source and job | Public interface | Native cases matched | C fuel | Rust fuel |
|---|---|---:|---:|---:|
| dn_comp.c, job 0 | `compress_names` | 400 | 3,967,286 | 3,253,056 |
| dns_parse.c, job 1 | `answers` | 400 | 396,082 | 276,301 |
| ns_parse.c, dn_expand.c and dn_skipname.c, job 2 | `parse` | 400 | 830,502 | 738,554 |

The C harnesses exercise name compression, callback parsing, name expansion, section traversal and network byte-order helpers. The three translated modules preserve the submitted source except for moving the crate-level `#![no_std]` attribute to lib.rs. The typed API, CLI and wrapper tests were added locally. They were not submitted to the historical jobs.

The native regression test compares each translated module's return code and observable output bytes with the corresponding C compiled to WebAssembly. The 1,200 cases come from Quench examples and seeded mutations. They are not musl's own test suite. The fuel columns measure the archived WebAssembly targets under the pinned Quench toolchain. Rust consumed 17.8% less aggregate fuel on these cases. Fuel is a VM execution metric, not a native speed measurement.

Quench ran all participants on testnet subnet 692, using v3 escrow on chain 945. The jobs were self-initiated. Neither musl endorsement nor a customer payment is implied. The test corpus does not prove equivalence. Treat this as a review candidate before adopting it in production.

## V5 batch replay

The same three translations were submitted together to QuenchEscrow V5 on Bittensor testnet on December 21, 2026. The new bond block seeded a second set of 400 cases per module in `tests/v5.tsv`. The two sets contain 2,400 executions and 2,200 distinct combinations of function, input and output capacity. The fuel table above covers the original set only.

In a full Quench checkout, `python -m quench check-cert docs/jobs/dns_batch_v5.json` recomputes the batch roots, compiler checks, audit, coverage evidence and payouts. Add `--anchor` to check the public transactions. The native crate tests work offline without Python. The downloadable ZIP includes the V5 certificate and deployment metadata alongside the original v3 records.

## V5.1 comparison

The V5.1 testnet batch uses the same three C and Rust sources. A separate bond block seeded another 1,200 checks in `tests/v51.tsv`. Across all three test sets, the crate passes 3,600 checks covering 3,197 distinct combinations of function, input and output capacity. Some examples are intentionally repeated.

In a Quench checkout, run `python -m quench check-cert docs/jobs/dns_batch_v51.json --anchor` to verify the new contract, both validator ballots, signed breaker exchanges, separate staking transaction and the three withdrawals. For offline verification omit `--anchor`. The ZIP includes both batches and the three earlier individual certificates.

## Reproduce provenance

`provenance.json` identifies the certificates, C jobs and SHA-256 digests. The ZIP includes the three certificates and C inputs at the listed paths. In a full Quench checkout run the following from its root.

```sh
python scripts/dns_migration.py
python scripts/dns_migration.py --bundle .cache/quench-dns.zip
```

The first command checks the archived certificates offline, rebuilds the C oracles and surviving Rust, and checks that generated sources and fixtures match. To check receipts as well, use `python -m quench check-cert docs/jobs/ns_parse.json --anchor` and repeat for the other two certificates. Anchored replay requires network access. Regenerate tracked files only with an intentional `--write`.

See LICENSE and MUSL-COPYRIGHT for attribution.
