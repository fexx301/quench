# Published Rust packages against C

On December 30, 2026 we gave Quench's attacker and prover 19 Rust packages from crates.io. Other people wrote them, and each does a job for which there is
public C code: the program that it was ported from, or the reference for the same algorithm or format. We asked one question. Do both give the same answers?

**Eight of the 19 don't, on some input.** They crash, give a wrong answer, or break a rule of their format. In 46 tests, nine found a difference. For the other
37 we found none, and **7 functions are proven** right for every possible input.

**One is fixed already.** Two days after our report, the maintainer of `heatshrink` [fixed both faults](https://github.com/snakehand/heatshrink/issues/7) and released 0.3.0, with a test for each.
Our own tests find no difference in it any more.

This ran on one laptop, with the tools that our miners use. It did not go through the subnet.

## What went wrong

| Package and downloads | What happens | For example | Who reported it |
|---|---|---|---|
| `half` 2.7.1, 689 million | Turning an `f64` into an `f16` in software rounds down numbers that lie just above the middle between two results | 2049.0001 gives 2048, right is 2050 | Somebody else, in July 2026. [Still open](https://github.com/VoidStarKat/half-rs/issues/151) |
| `qoi` 0.4.1, 95 million | Packed pictures can hold two index chunks in a row for the same slot. [The format](https://github.com/phoboslab/qoi/blob/master/qoi.h) says that "a valid encoder must not" do that. The C decoder still read all 3,000 pictures that we tried | Five pixels in two colors: A B A A B | [Us](https://github.com/aldanor/qoi-rust/issues/29) |
| `hashers` 1.0.1, 11.9 million | `lookup3` gives another hash than [the original](http://burtleburtle.net/bob/c/lookup3.c) when the length is a multiple of 12 | `hello world!` | [Us](https://github.com/tmmcguire/hashers/issues/6) |
| `punycode` 0.4.1, 5.4 million | `decode` accepts names that [RFC 3492](https://www.rfc-editor.org/rfc/rfc3492.txt) rejects, so two different names give the same text | `-fiqs8s` and `fiqs8s` | [Us](https://github.com/mcarton/rust-punycode/issues/7) |
| `smaz` 0.1.0, 35,000 | Damaged data crashes the program, although `decompress` can return an error | The single byte `fe` | Somebody else, in October 2026. [Still open](https://github.com/silentsokolov/rust-smaz/pull/1) |
| `porter-stemmer` 0.1.2, 22,000 | 80 of the 23,531 words in [Porter's own list](https://tartarus.org/martin/PorterStemmer/voc.txt) get another stem than in his algorithm. The author had left a note about some of them | "fly" gives "fli", "agreement" gives "agreem" | [Us](https://github.com/samgiles/porter-stemmer/issues/3) |
| `xxtea` 0.2.0, 14,000 | `decrypt` crashes the program when the key is wrong or the data is damaged. The C returns nothing in that case | Any text, with one bit changed | Nobody can: the project is archived |
| `heatshrink` 0.2.0, 9,000 | 1. With a lookahead of more than 8 bits, unpacking loses data. 2. An output buffer of exactly the right size is refused | 300 equal letters come back as one | [Us](https://github.com/snakehand/heatshrink/issues/7). Fixed in 0.3.0, on January 1, 2027 |

The attacker found four of these by itself, without an example that shows them, within 10 seconds each: `half`, `qoi`, `punycode` and `smaz`. The others already
showed up on ordinary examples, such as Porter's word list. All numbers of downloads are from December 30, 2026.

## Where we found no difference

| Package | Compared with the C | Proven for every input |
|---|---|---|
| `audio-codec-algorithms` 0.8.1 | A-law and µ-law, both ways, with [the C of the ITU](https://github.com/openitu/STL) | All four |
| `half` 2.7.1 | `f32` to `f16`, `f16` to `f32`, `f16` to `f64`, with [NumPy's C](https://github.com/numpy/numpy) | All three |
| `siphasher` 1.0.6 | SipHash-2-4 and SipHash-1-3, 64 and 128 bits | |
| `murmur3` 0.6.1, `murmurhash3` 0.0.5 | Three and two kinds of MurmurHash3 | |
| `metrohash` 1.0.7 | 64 and 128 bits, written in two parts | |
| `cobs` 0.5.1, `z85` 3.0.7 | Encoding and decoding | |
| `lzf` 1.0.0 | Unpacking any data, and packing and unpacking | |
| `levenshtein` 1.0.5 | The distance of two texts | |
| `oorandom` 11.1.5 | The first four numbers after a seed | |
| `jumphash` 0.1.10 | The bucket for a key, with the function printed in the paper | |

Every test, its result and the input that shows a difference are in [ports.json](ports.json).

## What this does not show

- **Not how many packages on crates.io are wrong.** We looked for small packages whose job has public C code, and downloaded 22. Three we left out: `wyhash` follows
  an older version of its algorithm than the C we had, the original of `cityhash-rs` is C++ that we would have had to rewrite, and for `fletcher` we found no C.
- **Not that the others are right.** Where nothing is proven, "no difference" means 20 seconds of attack.
- **Not that every difference hurts somebody.** For `qoi` and `hashers` it only matters to those who need the exact format or the original hash.
- **Nothing about special instructions.** Everything ran as WebAssembly, a 32-bit machine without them. `half` can use an instruction of the processor instead, and
  that [has a rounding problem of its own](https://github.com/VoidStarKat/half-rs/issues/116).
- **Hardly a word from the authors.** Two of the eight were reported by others, and five by us on December 30, 2026. One author has answered so far, with the fix.

## Do it yourself

```bash
python scripts/ports.py half qoi     # two packages, about a minute
python scripts/ports.py              # all of them, about eight minutes
python scripts/ports.py --fixed      # the versions released after our reports
```

[The script](../scripts/ports.py) downloads every package and every C file in one fixed version, and stops if a checksum differs. The packages are compiled as they were
published. The C only gets what it needs to compile without a C library. No code of a package runs outside the sandbox: [stand-ins of ours](../scripts/stand_ins) take
the place of what a package depends on, and nothing of it runs while compiling.
