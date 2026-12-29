# Bring your own C

One command turns a function of a C project into a job: a single C file that compiles alone, and example inputs.

```bash
python -m quench extract cJSON/cJSON.c utf16_literal_to_utf8 --example '\ud83d\ude00' -o job
```

```
utf16_literal_to_utf8 with 1 function it calls
  input_pointer            input
  input_end                end pointer
  output_pointer           cursor
  result                   unsigned char
  not compared             new memory behind output_pointer after its first zero byte
25 examples; 1,000 tests made from them gave 682 different answers
wrote job/job.c and job/examples.txt
```

If your program runs on a 64-bit machine, add [`--bits 64`](#what-is-compared-and-what-is-not).

Check Rust that you already have against it, with no wallet, key or model:

```bash
python -m quench check job/job.c yours.rs --examples job/examples.txt
```

To have a language model write the Rust, use `quench translate job/job.c --examples job/examples.txt`, which needs [a key](operators.md). To have the subnet's miners compete for
it instead, [post it as a job](desk.md).

## What it does

1. **Collects the code.** clang parses the file. The function, and every type, table and helper it uses, is copied out in order, from other
   files of the project too. If two files define the same name, it stops instead of guessing.
2. **Fixes the C library.** Calls like `strlen`, `strtol`, `snprintf`, `malloc` or `qsort` go to [`quench/libc.c`](../quench/libc.c), which is
   copied into the job, so everyone sees the same rules. A test compares it with the system's own library on over 6 million random
   inputs, including decimals that lie exactly halfway between two doubles.
3. **Builds a harness** from the parameter types. It fills the arguments from the input bytes, calls the function once, and writes down
   what a caller could see afterwards.
4. **Tests the job before it writes it.** The job must compile alone, be defined on simple inputs, and tell them apart. A second copy of
   it puts junk around every object, on the stack and in fresh memory. If any of 1,000 answers differ, the C reads memory that is not its
   own, and no fair comparison is possible.

| In the C | In the harness |
|---|---|
| `const char *s`, `uint8_t *p`, `void *` | a buffer of 1,024 bytes, filled with up to 128 |
| `size_t len`, `int n`, `count` after a buffer | the length of that buffer |
| `const char *end`, `limit` after a buffer | a pointer to its end |
| `const char **p` | a cursor into the text. Its final position is compared |
| `struct s *`, `struct s` | a struct with every member filled, and most of the time the structs it links to |
| `int *`, `double *` | an array of up to 16 values. One value if its name says length |
| an allocator or comparison callback | a working one |

## What is compared, and what is not

**Compared:** the result, every buffer and struct that may change, everything they link to (each object once, so trees and lists with
loops are fine), global variables of that file, and `errno`. An argument that the function promises not to change is checked to be
unchanged.

**Named in the output when it applies:** callbacks and links to unknown types, which stay empty; variables in other files and static
variables inside functions; memory of unknown length behind raw byte pointers, which is read up to its first zero; and anything printed.

**32 or 64 bits:** the C computes as on a 32-bit machine, such as the chip in a hardware wallet, where `long`, `size_t` and pointers have 32 bits. If your program runs on a 64-bit
one, add `--bits 64`. The command says which it was. This matters more often than it sounds: we compared the 152 functions of the [unseen benchmark](unseen-v1) with programs built for a
real 64-bit machine, in 400 runs each (`python scripts/unseen_native.py extract`).

| | Jobs that behave exactly like the 64-bit program |
|---|---:|
| as it is, 32 bits | 126 of 146 |
| with `--bits 64` | **144 of 145** |

The one that is left looks at the address of its data. What `--bits 64` does not change is the size of a pointer inside a struct, and the output names it if the code asks for that. Allocators passed as
callbacks must take `size_t`.

**Not covered at all:** a sequence of calls. The harness makes one call from the program's initial state. To test a sequence, such as
init, update and final, write a small C function that makes those calls and extract that one.

## How much real C this covers

Measured on December 25, 2026 on the 29 open-source projects of the [unseen benchmark](unseen-v1), at the commits in
[`extract-survey.tsv`](extract-survey.tsv): every function of library code with at least two branches and 60 to 4,000 syntax nodes.

**1,883 of 9,336 functions become jobs (20.2%).** Before this, our rules for picking test functions accepted at most 255 of them (2.7%).

<details>
<summary><b>By project</b></summary>

| Project | Functions | Old rules | Now |
|---|---:|---:|---:|
| nginx/nginx | 1,986 | 17 | 154 (8%) |
| curl/curl | 1,570 | 29 | 313 (20%) |
| libtom/libtomcrypt | 845 | 73 | 421 (50%) |
| libevent/libevent | 755 | 3 | 28 (4%) |
| libuv/libuv | 666 | 3 | 16 (2%) |
| lua/lua | 475 | 5 | 52 (11%) |
| c-ares/c-ares | 466 | 20 | 177 (38%) |
| Mbed-TLS/mbedtls | 408 | 2 | 9 (2%) |
| lwip-tcpip/lwip | 393 | 7 | 68 (17%) |
| kkos/oniguruma | 381 | 10 | 163 (43%) |
| jedisct1/libsodium | 178 | 24 | 63 (35%) |
| libexpat/libexpat | 144 | 12 | 29 (20%) |
| attractivechaos/klib | 132 | 3 | 31 (23%) |
| yaml/libyaml | 130 | 1 | 43 (33%) |
| commonmark/cmark | 121 | 5 | 56 (46%) |
| akheron/jansson | 107 | 6 | 34 (32%) |
| madler/zlib | 100 | 6 | 44 (44%) |
| richgel999/miniz | 90 | 7 | 26 (29%) |
| DaveGamble/cJSON | 64 | 7 | 52 (81%) |
| nothings/stb | 61 | 2 | 7 (11%) |
| nanopb/nanopb | 59 | 0 | 27 (46%) |
| libinjection/libinjection | 51 | 4 | 28 (55%) |
| lloyd/yajl | 46 | 4 | 15 (33%) |
| codeplea/tinyexpr | 32 | 0 | 5 (16%) |
| Cyan4973/xxHash | 31 | 1 | 6 (19%) |
| atomicobject/heatshrink | 25 | 0 | 6 (24%) |
| JuliaStrings/utf8proc | 11 | 4 | 5 (45%) |
| nodejs/http-parser | 7 | 0 | 4 (57%) |
| benhoyt/inih | 2 | 0 | 1 (50%) |

</details>

| Not a job because | Functions |
|---|---:|
| uses something outside the project | 4,585 |
| does not compile alone | 1,215 |
| undefined on most simple inputs | 537 |
| looks outside its arguments | 327 |
| too few distinct answers | 223 |
| spread over files that clash | 196 |
| needs a type we cannot build | 194 |
| takes a callback | 88 |
| variable arguments | 36 |
| nothing it does is visible to a caller | 30 |
| more than ten parameters | 19 |
| it writes to an argument that it declares const | 3 |

- Some of these refusals are right. A function that needs the network, the clock or another process cannot be judged by comparing bytes.
- Projects such as nginx, libuv and curl configure themselves for an operating system. They were parsed as they are in Git, without
  running their build, so parts of them do not compile here. Submodules were not fetched either, which costs mbedtls most of its code.
- Being a job means that it can be judged fairly. It says nothing about how hard the translation is, and the automatic examples are weak for
  functions with a strict input format. Pass a few real inputs with `--example`, one text for each input of the function.

Repeat it with `python scripts/extract_survey.py CHECKOUTS`.

### Code that guards money

The same count on December 26, 2026 for eight open-source projects that hold keys or sign for cryptocurrencies:

| Project | Commit | Functions | Jobs |
|---|---|---:|---:|
| trezor/trezor-firmware, `crypto/` only | `f4aa818f` | 205 | 106 (52%) |
| Zondax/ledger-zxlib | `2e5ff9c` | 76 | 26 (34%) |
| bitcoin-core/secp256k1 | `813a75e` | 46 | 12 (26%) |
| LedgerHQ/app-bitcoin-new | `4a81b95b` | 278 | 61 (22%) |
| ElementsProject/libwally-core | `d0399b79` | 448 | 98 (22%) |
| Zondax/ledger-polkadot | `ec357ecd` | 85 | 6 (7%) |
| LedgerHQ/app-ethereum | `692cf0f7` | 324 | 16 (5%) |
| Blockstream/Jade | `6c415a5d` | 1,063 | 51 (5%) |
| **Together** | | **2,525** | **376 (15%)** |

Wallets as a whole do not fit better than other C. Their **cryptography** does, because it is made of small functions over bytes. The programs around
it call a vendor's kit that is not in the repository: 1,254 functions were refused for using something outside the project.

## A worked example

[`examples/cjson`](../examples/cjson) holds two jobs taken out of cJSON this way, with safe Rust for both: its complete parser, which found
no difference in 5,000 hidden tests and 60 seconds of fuzzing, and its `\u` escape decoder, which is proven for every input of up to
32 bytes.

[`examples/trezor`](../examples/trezor) holds five functions of a hardware wallet. One reads Bitcoin addresses. The others are the steps of BLAKE2b, SHA-256 and
Keccak and an encoder for signatures, and our Rust for those four is proven for every input there is.
