# Two functions of a hardware wallet, in safe Rust

[Trezor](https://github.com/trezor/trezor-firmware) makes open-source hardware wallets. Both functions are from its C library `crypto/`, at commit
`f4aa818f`, MIT licence ([LICENSE](LICENSE)), and the firmware of the Trezor One
[calls both](https://github.com/trezor/trezor-firmware/blob/f4aa818f63a7794d5c7afa952057fef800b4d5bd/legacy/firmware/transaction.c) for Bitcoin transactions.
The Rust was written for this example by Claude, not by a miner, and no job was posted for it. Trezor has nothing to do with this page.

| | [`signature/`](signature) | [`address/`](address) |
|---|---|---|
| Function | `ecdsa_sig_to_der` turns a signature into the form that a Bitcoin transaction carries | `segwit_addr_decode`, with the 4 functions it calls, reads a Bitcoin address and says who gets the money |
| Input | always 64 bytes | any two texts |
| Result | **Proven for every possible signature** | No difference in 145,445 valid and 149,084 invalid addresses |
| Left out | no input at all. Like every proof here, it relies on our [proof checker](../../docs/proofs.md) and the compilers | **no useful proof.** The prover stops at 14 bytes of job input, and no address that short is valid |

Check the proof [in your browser](https://quenchai.duckdns.org/playground#wallet), or on your machine in about a second:

```bash
python -m quench check-proof examples/trezor/signature/job.c examples/trezor/signature/job.rs examples/trezor/signature/proof.qp.z
```

```
valid: the Rust matches the C on every input of up to 64 bytes, at every output capacity (92,935 steps checked in 62 ms)
```

Finding it took under three minutes on a laptop, with `quench prove` and `--bytes 64`.

**What made the difference** is that a signature has a fixed size, so there is nothing beyond the proven length. Much of a wallet is like that: keys,
hashes, signatures. It also helped to write the Rust loop for loop like the C. A shorter version with one bulk copy was right too, and the prover ran
out of time on it.

**The address decoder** is tested with the 31 official address vectors of BIP 173 and BIP 350, which Trezor's own tests use, and with fresh addresses
that have a right checksum. Small changes to an example never produce one. The tests catch each of five planted slips, such as accepting the older checksum
for a newer address.

Make the second job yourself, with trezor-firmware checked out next to this repository:

```bash
python -m quench extract ../trezor-firmware/crypto/segwit_addr.c segwit_addr_decode --example bc bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4 -o job
python -m quench check job/job.c examples/trezor/address/job.rs --examples examples/trezor/address/examples.txt
```
