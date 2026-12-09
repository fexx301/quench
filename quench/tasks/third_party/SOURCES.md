# Third-party C used as task material

These files are copied unmodified from their upstream projects, with each project's licence beside them.
They are test material for the subnet's task families, not code written for this entry. Each family module
pins the file's sha256 and derives the task C from it mechanically (`quench/tasks/vendored.py`).

| File | Upstream | Version | sha256 | Licence |
|---|---|---|---|---|
| `musl/dn_expand.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/dn_expand.c | tag v1.2.5 | `65f33dceff184f13aa3f9a6d5617d1ef5c33ae144c8b0940c9a4265a51bac463` | MIT (`musl/COPYRIGHT`) |
| `musl/inet_pton.c` | https://git.musl-libc.org/cgit/musl/tree/src/network/inet_pton.c | tag v1.2.5 | `32a7094a7dc9eea10d067f5fcafbcf2651b86c459ff89cd3cd3f7b7f16e58bbe` | MIT (`musl/COPYRIGHT`) |
| `siphash/siphash.c` | https://github.com/veorq/SipHash/blob/32d067603b93b47828700880649198e0bfbbcffa/siphash.c | commit 32d0676 | `94b6c1f3a24072a8a5afc4fea7fb9e95c5fc2e99657b6b712d991029ffdaa88c` | CC0, MIT or Apache-2.0 with LLVM exception (`siphash/LICENSE_*`) |
