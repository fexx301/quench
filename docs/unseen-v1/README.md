# Unseen functions, version 1

A test set for comparing translators, chosen before any of them ran on it.

## Order of events

1. `quench/rules.py`, the selection code and the full pool of eligible functions were locked together. `lock.json` holds their SHA-256 digests and names a Bittensor testnet block that did not exist yet.
2. That block's hash drew the 48 functions in `selection.json`.
3. No translator had run on any pool function at that point. `scripts/unseen.py` never imports one.

The Git history shows this order. It is our own record until the commits are public, so it is not independent proof.

## Where the pool comes from

30 permissively licensed C projects, pinned by commit, that were not used to develop the rules translator. musl, Redis, the SipHash reference and picohttpparser are excluded, as are copies of functions the translator was developed on, matched by name (SipHash, inet_pton, fnmatch, CRC16 and the DNS parsers). The translator's last fixes used functions from musl only.

`python scripts/unseen.py pool CHECKOUTS` rebuilds `pool.jsonl` byte for byte. A function is eligible when

- it is library code, not in a test, example, tool or platform directory
- its parameters are integers, byte pointers or pointers to one integer, and it returns an integer or writes through a pointer
- everything it calls is in the same file or is one of 22 small C library functions we supply
- it has at least two branches and 60 to 4,000 syntax tree nodes
- it compiles alone in the Quench sandbox, runs on at least three quarters of 24 generated inputs, and gives at least 20 different answers on 1,000 test inputs
- its answers do not change when the memory around its buffers is filled with junk

Missing build-time headers are treated as empty. The harness and inputs are built from the parameter types alone. `pool-counts.json` counts every rejection.

152 functions from 24 projects qualified, out of 18,732 seen. The interface rule removed most of them. **This is a sample of small, self-contained functions, not of C in general.**

## The draw

Functions are sorted by `sha256(block hash | C digest)`. We take them in order, 16 from each third by size, at most six per project, and skip one that contains or is contained in a function already taken.

## How results will be judged

Fixed now, before any run.

- Every translator gets the same C, and nothing about the tests.
- A function counts as solved if the Rust passes the safe Rust gate, 400 hidden tests seeded by the draw block and the function name, the standard audit, and 10 seconds of coverage fuzzing.
- A case where the C changes its answer under the junk-memory check is discarded for every translator.
- We report solved functions, functions only one translator solved, provider cost including failures, sandbox fuel relative to C, and results for each third. Ties are reported as ties.
- `quench/rules.py` stays at the locked digest. A later version is a separate entry.
- Paid runs need a budget approved in advance.

## Known limits

- C that overruns its own local array can go unnoticed in the sandbox. A correct translation may then panic and be marked wrong. We found one such function in musl. A native AddressSanitizer check would catch these but was not run.
- Models have probably seen these projects in training. The functions are unseen by our tools, not by the models.
- Macros are already expanded, so the C is less readable than the original.

Each function keeps its project's licence, in `licenses/`.
