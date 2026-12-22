# Quench HTTP

A safe Rust migration of the **complete** [picohttpparser](https://github.com/h2o/picohttpparser) library, the HTTP/1.x parser used by the H2O server. It has no dependencies, does not allocate and builds with `no_std`.

Pinned upstream revision `dd573d8fa9264c646a400e96ce9f07dea6f156e4`. Upstream is offered under the MIT or Perl license and is used here under MIT. The upstream authors are not involved in this work and have not endorsed it.

## Who did what

Claude Opus 5.6 wrote the Rust in an interactive Claude Code session. **No Quench miner translated it, no testnet job was posted and nobody was paid.** Quench's local tools checked it. The job files under `examples/jobs/picohttpparser` are not posted anywhere.

## API mapping

| C | Safe Rust | Notes |
|---|---|---|
| `phr_parse_request` | `Request::parse` | |
| `phr_parse_response` | `Response::parse` | |
| `phr_parse_headers` | `parse_headers` | |
| `phr_decode_chunked` | `ChunkedDecoder::decode` | Decodes in place and streams, as in C |
| `phr_decode_chunked_is_in_data` | `ChunkedDecoder::is_in_data` | |

That is every function in `picohttpparser.h`. Return codes -2 and -1 become `Error::Partial` and `Error::Invalid`. The `capi/` crate exposes the original C functions, so a C program can link `libphr.a` in place of `picohttpparser.o`. All `unsafe` code is in that one file.

## Differences from C

- A `last_len` more than three bytes past the input makes C read out of bounds. Rust returns `Partial`.
- After an error, C may leave a half-written header just past `num_headers`. Rust leaves that slot alone.
- A corrupt decoder state panics where C calls `assert`. Safe Rust callers cannot create one.
- C can use SSE4.2 on x86. Rust relies on the compiler to vectorise portable code.

## Run it

```sh
cargo test --locked --offline
cargo run --locked --offline --example loopback
```

The example runs a client and server on loopback. The client sends a chunked request seven bytes at a time, and the server uses all four parsers to answer it.

To run upstream's own, unmodified test suite against the Rust, with a C compiler installed

```sh
cargo build --release --locked --offline -p quench-http-capi
cd upstream
cc -fsanitize=address,undefined -o ../target/upstream-suite test.c picotest/picotest.c ../target/release/libphr.a
../target/upstream-suite
```

## Evidence

In a full Quench checkout, `python scripts/http_migration.py --bench` repeats all of these. December 22, 2026, on an Apple M4 Pro.

| Check | Result |
|---|---|
| Upstream `test.c`, unmodified, with address and undefined-behaviour sanitizers in the C test program | 297 of 297 assertions pass, output identical to the C build |
| Quench sandbox, C with undefined-behaviour traps | 4,000 of 4,000 cases match, 3,976 distinct |
| Native 64-bit C ABI, every output field and the decoder state | 200,000 of 200,000 calls match |
| Coverage-guided fuzzing | No difference in 30 seconds on 2 threads |
| Test strength | 400 cases catch 127 of 152 single-site mutants. Some of the rest only change comments or are equivalent |

Example inputs come from upstream's tests, plus a few that mutation testing showed were missing. The mutation seed is a public label, so these cases were not hidden from the translator. Passing them is evidence and not a proof of equivalence.

### Speed

| | C | Rust |
|---|---:|---:|
| Upstream `bench.c`, native, median ns per request (range of 6 runs) | 237 (232 to 288) | 196 (190 to 274) |
| Sandbox fuel, 1,109 request cases | 775,344 | 734,488 |
| Sandbox fuel, 992 response cases | 244,976 | 201,438 |
| Sandbox fuel, 187 header cases | 142,816 | 133,306 |
| Sandbox fuel, 1,712 chunked cases | 14,058,569 | 7,685,565 |

`bench.c` parses one large browser request. Both builds go through the C ABI at `-O3` or `opt-level = 3`. This is arm64, where C uses its scalar path. **C built with SSE4.2 on x86 was not measured and may well be faster.** Fuel counts WebAssembly instructions, including the test entry point beyond a fixed idle cost. The C there carries its undefined-behaviour checks, so fuel is not a speed comparison.

## Cost

Model API charges were $0, because the work ran inside an interactive subscription. That does not measure what a paid miner would spend.

See LICENSE and PICOHTTPPARSER-COPYRIGHT for attribution, and `provenance.json` for file digests.
