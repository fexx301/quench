# Five functions of a hardware wallet, in safe Rust

[Trezor](https://github.com/trezor/trezor-firmware) makes open-source hardware wallets. The five functions are from its C library `crypto/`, at commit
`f4aa818f`, under permissive licences ([LICENSE](LICENSE)). The Rust was written for this example by Claude, not by a miner, and no job was posted for it.
Trezor has nothing to do with this page.

**Four of them are proven for every possible input.** They always take the same number of bytes, so nothing lies beyond the proven length.

| | What it does | Input | Found in | Proof |
|---|---|---|---:|---:|
| [`blake2b/`](blake2b) | The step of BLAKE2b, the hash that Bittensor and other Substrate chains use for blocks, storage and the checksum in every address | always 224 bytes | 3 s | 27 KB |
| [`sha256/`](sha256) | The step of SHA-256, the hash that secures Bitcoin | always 96 bytes | 20 s | 1.0 MB |
| [`keccak/`](keccak) | The core of SHA-3 and of Ethereum's Keccak-256 | always 200 bytes | 2 min | 0.7 MB |
| [`signature/`](signature) | Turns a signature into the form that a Bitcoin transaction carries | always 64 bytes | 3 min | 7.8 MB |
| [`address/`](address) | Reads a Bitcoin address and says who gets the money | any two texts | | **No useful proof.** The prover stops at 14 bytes of job input, and no address that short is valid. No difference in 145,445 valid and 149,084 invalid addresses |

Check a proof [in your browser](https://quenchai.duckdns.org/playground#wallet), or all of them on your machine in a few seconds:

```bash
cd examples/trezor
for f in blake2b sha256 keccak signature; do python -m quench check-proof $f/job.c $f/job.rs $f/proof.qp.z; done
```

```
valid: the Rust matches the C on every input of up to 224 bytes, at every output capacity (4,779 steps checked in 106 ms)
valid: the Rust matches the C on every input of up to 96 bytes, at every output capacity (47,306 steps checked in 100 ms)
valid: the Rust matches the C on every input of up to 200 bytes, at every output capacity (191,178 steps checked in 79 ms)
valid: the Rust matches the C on every input of up to 64 bytes, at every output capacity (92,935 steps checked in 62 ms)
```

Like every proof here, they rely on our [proof checker](../../docs/proofs.md) and on the compilers. They are about one step of each hash. The code that cuts a
message into blocks around it is not part of them.

**The hashes were also checked from outside.** With either program inside, SHA3-256, SHA-256 and BLAKE2b give the same hashes as Python's own library, for hundreds of
random messages each. The BLAKE2b one also makes the checksum in the address of our own subnet's key.

**What makes a hash hard to prove** is not its size. The two compilers add the same numbers in different orders, and comparing two orders bit by bit is hopeless. A
sum does not depend on the order, though, so the prover [recognises equal sums](../../prover/src/sums.rs) once their parts are equal. Before that, SHA-256 was out of
reach. For the signature encoder it helped to write the Rust loop for loop like the C. A shorter version with one bulk copy was right too, and the prover ran out of
time on it.

**The address decoder** is tested with the 31 official address vectors of BIP 173 and BIP 350, which Trezor's own tests use, and with fresh addresses that have a
right checksum. Small changes to an example never produce one. The tests catch each of five planted slips, such as accepting the older checksum for a newer address.
The firmware of the Trezor One calls it, and the signature encoder, [for Bitcoin
transactions](https://github.com/trezor/trezor-firmware/blob/f4aa818f63a7794d5c7afa952057fef800b4d5bd/legacy/firmware/transaction.c).

Make the address job yourself, with trezor-firmware checked out next to this repository:

```bash
python -m quench extract ../trezor-firmware/crypto/segwit_addr.c segwit_addr_decode --example bc bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4 -o job
python -m quench check job/job.c examples/trezor/address/job.rs --examples examples/trezor/address/examples.txt
```
