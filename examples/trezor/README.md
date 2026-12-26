# Three functions of a hardware wallet, in safe Rust

[Trezor](https://github.com/trezor/trezor-firmware) makes open-source hardware wallets. The three functions are from its C library `crypto/`, at commit
`f4aa818f`, under permissive licences ([LICENSE](LICENSE)). The Rust was written for this example by Claude, not by a miner, and no job was posted for it.
Trezor has nothing to do with this page.

| | [`keccak/`](keccak) | [`signature/`](signature) | [`address/`](address) |
|---|---|---|---|
| Function | `sha3_permutation`, the core of SHA-3 and of Ethereum's Keccak-256 | `ecdsa_sig_to_der`, which turns a signature into the form that a Bitcoin transaction carries | `segwit_addr_decode`, which reads a Bitcoin address and says who gets the money |
| Input | always 200 bytes | always 64 bytes | any two texts |
| Result | **Proven for every possible input** | **Proven for every possible signature** | No difference in 145,445 valid and 149,084 invalid addresses |
| Left out | no input at all | no input at all | **no useful proof.** The prover stops at 14 bytes of job input, and no address that short is valid |

Check the first proof [in your browser](https://quenchai.duckdns.org/playground#wallet), or both on your machine in about a second each:

```bash
cd examples/trezor
python -m quench check-proof keccak/job.c keccak/job.rs keccak/proof.qp.z
python -m quench check-proof signature/job.c signature/job.rs signature/proof.qp.z
```

```
valid: the Rust matches the C on every input of up to 200 bytes, at every output capacity (191,178 steps checked in 79 ms)
valid: the Rust matches the C on every input of up to 64 bytes, at every output capacity (92,935 steps checked in 62 ms)
```

Finding them took two and three minutes on a laptop, with `quench prove` and `--bytes 200` or `--bytes 64`. Like every proof here, they rely on our
[proof checker](../../docs/proofs.md) and on the compilers.

**What made the difference** is that these inputs have a fixed size, so there is nothing beyond the proven length. Much of a wallet is like that: keys, hashes,
signatures. We tried two more. The step of SHA-256 is out of reach for now, because the two programs add the same numbers in another order, and that is hard to
prove bit by bit. And a shorter version of the signature encoder, with one bulk copy, was right too, but the prover ran out of time on it. The one here goes loop
for loop like the C.

**The hash** was also checked from outside: with either program inside, SHA3-256 gives the same 300 hashes as Python's own library.

**The address decoder** is tested with the 31 official address vectors of BIP 173 and BIP 350, which Trezor's own tests use, and with fresh addresses that have a
right checksum. Small changes to an example never produce one. The tests catch each of five planted slips, such as accepting the older checksum for a newer address.
The firmware of the Trezor One calls it, and the signature encoder, [for Bitcoin
transactions](https://github.com/trezor/trezor-firmware/blob/f4aa818f63a7794d5c7afa952057fef800b4d5bd/legacy/firmware/transaction.c).

Make the address job yourself, with trezor-firmware checked out next to this repository:

```bash
python -m quench extract ../trezor-firmware/crypto/segwit_addr.c segwit_addr_decode --example bc bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4 -o job
python -m quench check job/job.c examples/trezor/address/job.rs --examples examples/trezor/address/examples.txt
```
