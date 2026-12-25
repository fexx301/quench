# Running Quench from a checkout

Use Linux or macOS, Python 3.11 or later, and rustup. Run from the repository root.
The checkout supplies the pinned Rust toolchain, native engine sources and sample inputs.
Use an editable install so those paths remain available.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
rustup show
cargo build --manifest-path engine/Cargo.toml --release --locked --offline
cargo build --manifest-path prover/Cargo.toml --release --locked --offline
quench translate examples/add.c --fn add --candidate examples/add.rs --break-seconds 1
quench check-cert docs/jobs/dns_parse.json
```

The last two commands work offline. Expect an accepted gate and a successful certificate check.
The local comparison is bounded. A pass cannot establish equivalence on all inputs. `quench prove` can, up to a length ([proofs.md](proofs.md)).

## Translate a function

For a new translation, configure an OpenAI-compatible endpoint using
`QUENCH_LLM_BASE`, `QUENCH_LLM_MODEL` and, if required, `QUENCH_LLM_KEY`.
The default endpoint is OpenRouter. Generation can send the entire C file and
compiler feedback to the provider and incur charges. Use only approved inputs.
Set `QUENCH_LLM_REPLAY=1` to require cached responses. See the [inference guide](inference.md) for shared spending limits and model trials.

```sh
quench translate examples/add.c --fn add -o /tmp/add.rs
```

A translator miner uses the model first and falls back to fixed rules when the budget is spent or the
provider fails. `--strategy rules` never calls a model and needs no key. `--strategy llm` turns the
fallback off. Rules cover a subset of C and their output usually earns a lower [quality score](quality.md).

The Rust result implements Quench's byte-buffer interface. The C file must be
self-contained. Use a simple named definition with one of these signatures.

* One to eight integer arguments of up to 32 bits. Supply exactly four little-endian
  bytes per argument. C converts each word to its declared type. The result occupies
  four little-endian bytes. Short output buffers and wrong input lengths return −1.
* A const byte pointer and unsigned length. The same four-byte result convention applies.
* A const byte pointer, unsigned length, output byte pointer and unsigned capacity
  returning int32_t or int. This uses the existing target convention directly.

Omitting `--fn` expects the original `target` interface. Macro-generated functions,
structs, varargs and general C project builds are outside the adapter.
Standalone angle-bracket includes support stdint.h, stdbool.h, stddef.h, limits.h,
and string.h. Quench supplies memcpy, memmove, memset, memcmp and strnlen for
string.h. A count above 4096 traps. Object bounds still matter for smaller counts.

## Join as a miner

Use a registered testnet hotkey on subnet 692. Keep wallet files local.
Start a breaker without publishing an endpoint or calling a model.

```sh
python neurons/miner.py --role breaker --wallet MY_WALLET --hotkey MY_MINER \
  --network test --netuid 692 --port 8091 --workers 2 --no-serve
```

The server listens on all interfaces even with `--no-serve`. Restrict ingress during
rehearsal. For translation, choose `--role translator` and configure the provider above.
Use separate UIDs for the two roles. To join a coordinated live run, remove
`--no-serve` and set `--ip` to the address reachable by validators. Publishing updates
the chain. Check the advertised port, role, and incoming requests from permitted validators.

## Join as a validator

Use an active permitted validator hotkey and a new private log directory.
Coordinate the protocol upgrade first. The new nonce envelope and response signature
require matching miner and validator versions. Old clients and servers cannot mix.
A single rehearsal contacts miners and may cause them to use their providers.

```sh
python neurons/validator.py --wallet MY_WALLET --hotkey MY_VALIDATOR --network test \
  --netuid 692 --rounds 1 --no-anchor --no-weights --log-dir rounds-rehearsal
quench verify rounds-rehearsal --rejudge 1 --anchors 0
```

Check the round for responses, counted windows and replayable results. A missing
canary pauses window progress. Keep the next round's secret private. Coordinate
weight submissions and anchoring separately. For escrow voting follow the
[independent operator guide](independent-validation.md). The legacy --mailbox targets v3. Use [external v4 voting](external-v4.md) for new jobs. See the [v4 customer guide](v4-migration.md) for the default path.

## Evidence for an external trial

Obtain permission to publish the function, examples and translation. Record the
source revision, hashes, test plan, operator identities and ownership disclosures
before the job. Agree on job and spending limits. Have the independent operator
recompute the result from their own copy and retain their vote receipts. Publish the
complete certificate, including unsuccessful outcomes, with the code revision.
A third party can run `quench check-cert FILE --anchor` with Foundry and RPC access
for a supported v3 or v4 job. Distinct UIDs alone cannot demonstrate independent ownership.

For a public-source rehearsal, use the [Redis CRC16 job](../examples/jobs/redis_crc16/README.md).
