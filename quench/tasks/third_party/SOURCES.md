# Third-party C used as task material

These files are copied unmodified from their upstream projects, with each project's licence beside them.
They are test material for the subnet's task families, not code written for this entry. Each family module
pins the file's sha256 and derives the task C from it mechanically (`quench/tasks/vendored.py`).

| File | Upstream | Version | sha256 | Licence |
|---|---|---|---|---|
| `musl/dn_expand.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/dn_expand.c | tag v1.2.5 | `65f33dceff184f13aa3f9a6d5617d1ef5c33ae144c8b0940c9a4265a51bac463` | MIT (`musl/COPYRIGHT`) |
| `musl/inet_pton.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/inet_pton.c | tag v1.2.5 | `32a7094a7dc9eea10d067f5fcafbcf2651b86c459ff89cd3cd3f7b7f16e58bbe` | MIT (`musl/COPYRIGHT`) |
| `siphash/siphash.c` | https://github.com/veorq/SipHash/blob/32d067603b93b47828700880649198e0bfbbcffa/siphash.c | commit 32d0676 | `94b6c1f3a24072a8a5afc4fea7fb9e95c5fc2e99657b6b712d991029ffdaa88c` | CC0, MIT or Apache-2.0 with LLVM exception (`siphash/LICENSE_*`) |
| `musl/fnmatch.c` | https://git.musl-libc.org/cgit/musl/tree/src/regex/fnmatch.c | tag v1.2.5 | `b6b0d4f973210b3c825100a3dd684a3147a588e7e61835919096b432334761fe` | MIT (`musl/COPYRIGHT`) |
| `musl/fnmatch.h` | https://git.musl-libc.org/cgit/musl/tree/include/fnmatch.h | tag v1.2.5 | `31f19cc2974807ef2c516816a8188e4fbd99e35b85df9514c13276594bc30107` | MIT (`musl/COPYRIGHT`) |
| `musl/dn_comp.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/dn_comp.c | tag v1.2.5 | `a3e0cb70d9963eca64c39881ca8cf2b31bda56f524cca984c52495329f237965` | MIT (`musl/COPYRIGHT`) |
| `musl/dns_parse.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/dns_parse.c | tag v1.2.5 | `96f686c4f906d1a69d660797c35d1f2e80089c417c15ed655b0401ec33c10c31` | MIT (`musl/COPYRIGHT`) |
| `musl/ns_parse.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/ns_parse.c | tag v1.2.5 | `1902806ee66d1a096102f9c44031d3c976e8c2c2022f02b6396c65e3c9752f01` | MIT (`musl/COPYRIGHT`) |
| `musl/dn_skipname.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/dn_skipname.c | tag v1.2.5 | `76080e686cf1ffb7a2247bcf3f85457bf51c9a31ad9a5673e9f5c128db477a1a` | MIT (`musl/COPYRIGHT`) |

`musl/fnmatch.*` are used by an escrow job, not a family: `examples/jobs/fnmatch/job.c` is musl's fnmatch plus our C-locale glue (musl's C-locale `mbtowc`, ASCII case mapping and character classes, `strnlen`, the entry point), built by `examples/jobs/fnmatch/make.py`. The glue is part of the specification a translation must match.

`musl/dn_comp.c`, `musl/dns_parse.c`, `musl/ns_parse.c` and `musl/dn_skipname.c` were fetched from GitHub mirrors at the v1.2.5 tag commit `0784374d561435f7c787a555aeab8ede699ed298` (`kraj/musl` and `ifduyue/musl` agree on the tag and on every file). The mirror's copies of `dn_expand.c`, `inet_pton.c` and `fnmatch.c`, pinned earlier from git.musl-libc.org, match byte for byte. `dn_comp.c` backs `examples/jobs/dn_comp` (plus our glue: `strnlen`, `memcpy`, `memcmp` and the entry point); `dns_parse.c` backs `examples/jobs/dns_parse` (plus our callback and entry point); `ns_parse.c`, `dn_skipname.c` and `dn_expand.c` back `examples/jobs/ns_parse` (plus minimal `arpa/nameser.h` definitions and the entry point).
