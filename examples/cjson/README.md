# cJSON's parser, from its source file to safe Rust

[cJSON](https://github.com/DaveGamble/cJSON) at commit `6d9f2443`, MIT licence ([LICENSE](LICENSE)). The two `job.c` files hold its code, taken
out by one command each. The Rust was written for this example by Claude, not by a miner, and no job was posted for it.

| | [`parser/`](parser) | [`escape/`](escape) |
|---|---|---|
| Function | `cJSON_ParseWithLengthOpts`, with the 12 functions it calls | `utf16_literal_to_utf8`, with the function it calls |
| Compared | the whole tree it returns, where parsing stopped, and the global error position | the characters written, how far the output moved, and the result |
| Rust | no `unsafe`, no allocation | no `unsafe`, no allocation |
| Tests | 5,000 hidden tests and 60 seconds of fuzzing found no difference | proven for every input of up to 32 bytes, which covers every escape and surrogate pair |
| Not shown | no proof: the prover does not support floating point. JSON texts are at most 128 bytes | |

Make and check both yourself, from the root of this repository with cJSON checked out next to it:

```bash
python -m quench extract ../cJSON/cJSON.c cJSON_ParseWithLengthOpts --example '{"name":"quench","sizes":[1,-2.5e3,0.1]}' -o job
python -m quench translate job/job.c --examples job/examples.txt --candidate examples/cjson/parser/job.rs
python -m quench check-proof examples/cjson/escape/job.c examples/cjson/escape/job.rs examples/cjson/escape/proof.qp.z
```
