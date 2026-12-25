# Proofs for the paid testnet jobs

Written by `python scripts/prove_jobs.py`. Do not edit by hand. What a proof does and does not say is in
[../proofs.md](../proofs.md).

| Job | Proven for every input up to | Steps in the proof | Time to check | Longest reached | Stretches proven | Too hard | Not tried |
|---|---|---|---|---|---:|---:|---:|
| [`redis_crc16`](redis_crc16/) | 36 bytes | 4,344 | 21 ms | 64 bytes | 288 | 0 | 0 |
| [`dn_comp-q2`](dn_comp-q2/) | 3 bytes | 11,373 | 7 ms | 5 bytes | 102 | 88 | 1,762 |
| [`ns_parse`](ns_parse/) | 16 bytes | 9,577 | 13 ms | 16 bytes | 309 | 78 | 1,313 |
| [`dns_parse`](dns_parse/) | 26 bytes | 13,698 | 18 ms | 32 bytes | 1,123 | 10 | 0 |
| [`fnmatch-v3`](fnmatch-v3/) | 5 bytes | 14,280 | 23 ms | 6 bytes | 90 | 26 | 0 |
| [`picohttpparser_chunked_v4_run3`](picohttpparser_chunked_v4_run3/) | 7 bytes | 15,969 | 26 ms | 8 bytes | 1,373 | 65 | 294 |

- **Every input up to N bytes** means every value of every byte, every length from 0 to N and every output capacity.
- **Longest reached** can be larger than what is stored here, because the file for it was over 1.5 MB.
- **Stretches** cover longer inputs. Take one of the job's own examples, let 4 neighbouring bytes be anything at all, keep the
  rest, and prove that the Rust still matches the C. Too hard means not settled in 5 seconds. None was found wrong.

Check one yourself. It compiles both sides on your machine and searches for nothing:

```
cargo build --release --offline --manifest-path prover/Cargo.toml
python -m quench check-proof docs/proofs/dns_parse/job.c docs/proofs/dns_parse/job.rs docs/proofs/dns_parse/proof.qp.z
```
