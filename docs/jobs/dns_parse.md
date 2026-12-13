# Escrow job 1 on QuenchEscrow `0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd` (Bittensor EVM testnet, chain 945)

**C:** musl v1.2.5 dns_parse (`__dns_parse`, DNS answer-section parser) plus our callback harness ([examples/jobs/dns_parse](../../examples/jobs/dns_parse)), on escrow v3 with quorum 2. sha256 `09bf12a65ed520d20d7c8a2cf17bb35a7f0084a95f3d13da13bb3f1d37f30e4e`, 65 lines. **Examples:** 62 (22 hand-worked, 40 seeded). **Hidden tests:** 400, the examples plus seeded mutations, salted by block 8652170 (the block containing the last bond). **Window:** 60 blocks, then an audit window of 20 blocks. **Code:** `586255275061`. **Run time:** Dec 13, 2026, 13:55–14:14 UTC (14:55–15:14 WAT).

How it ran: `scripts/customer_job.py` plays the customer and drives the escrow (a testnet escrow job, not a paying buyer). The Rust came from the live translator miners over the subnet protocol (commit, then reveal), translated fresh on `/commit` with no prior offline run, and the live breaker miners attacked it during the window. The miners are the subnet's reference neurons, all under one test coldkey (quench-ops): uid 1 is the LLM translator (`neurons/miner.py`); uid 4 is a staged backdoor adversary (`neurons/adversary.py`) that translates honestly, then plants a guard that returns a wrong value on a narrow input set; uid 7 is a staged lookup adversary that only submits the repo's reference when the C matches a family template. One test EVM key per role (customer, translator, breaker, validator) signed and received on behalf of the miners; the escrow runs with quorum 2 (validators uid 0 and uid 3 each vote with their own linked EVM key; both belong to the subnet owner).

| Step | Transaction |
|---|---|
| Customer posts job 1: C sha256 09bf12a65ed520d2…, fee 0.03 τ, break window 60 blocks, then an audit window of 20 | [0x5c63f7b22c…](https://evm-testscan.dev.opentensor.ai/tx/0x5c63f7b22c3def8a07eab82c5c925ef25008b1f07c8cdfdb3b31b4fb743b8bdc) |
| Translator uid 1's Rust bonded, 0.01 τ (bond 0) | [0x43b3f30359…](https://evm-testscan.dev.opentensor.ai/tx/0x43b3f30359623e6a7cbee93a3c19f69bb9aedfd10f2387b7beb10eaae7c2e40d) |
| Translator uid 4's Rust bonded, 0.01 τ (bond 1) | [0xa99e86b10d…](https://evm-testscan.dev.opentensor.ai/tx/0xa99e86b10d407c591ce2e8e654d495ffe09d3cacaaf989aeecfe8d8672c4b300) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0xbcac9db2dd…](https://evm-testscan.dev.opentensor.ai/tx/0xbcac9db2dd2209c6135965fd057736c7f5f3994403f533c96f27392fe7b8ff81) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0xe27506fe91…](https://evm-testscan.dev.opentensor.ai/tx/0xe27506fe911e53a49823be8896880920c08ee1e92627e3f4cbe52cc390d5d20c) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0x7eae39d132…](https://evm-testscan.dev.opentensor.ai/tx/0x7eae39d1329560ec93b184c8c17314b197eb906e5ed171946a38db355a75fd59) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0xeb8703928a…](https://evm-testscan.dev.opentensor.ai/tx/0xeb8703928a2c3e195f37609b774641a9981915545095b9b28a85b121b6884264) |
| Breaker uid 2 finds `c06052d256f8000100000000076578616d706c6503636f6d0000010001c00c000100010000012c00045db8d822` (cap 64) against uid 4's Rust; validator replays it (C=(0, b'') Rust=(5921370, b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x) and attests the kill: the breaker takes the bond (validator uid 0, vote 1 of 2) | [0xda648efd8a…](https://evm-testscan.dev.opentensor.ai/tx/0xda648efd8a80dadd8ac1060fc9f1271a97c2e6b27013a27d8331540e2c8d1cc8) |
| Breaker uid 2 finds `c06052d256f8000100000000076578616d706c6503636f6d0000010001c00c000100010000012c00045db8d822` (cap 64) against uid 4's Rust; validator replays it (C=(0, b'') Rust=(5921370, b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x) and attests the kill: the breaker takes the bond (validator uid 3, vote 2 of 2) | [0x3ba26e2d06…](https://evm-testscan.dev.opentensor.ai/tx/0x3ba26e2d06c1686fafa3d08719aaf8cadbd563b31f44a94ded31ecb1b5dc0b5a) |
| Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 (credited; each payee withdraws) | [0xfb17fca6ec…](https://evm-testscan.dev.opentensor.ai/tx/0xfb17fca6ec77cf28da446886ba3ec00e59b884288cbedfca14ab37a657b77982) |
| Translator key withdraws 0.0370 τ | [0x6d439514e2…](https://evm-testscan.dev.opentensor.ai/tx/0x6d439514e21ac6807a1165e8b6d68539fe216b4918c26391ee89c6c81858018d) |
| Breaker key withdraws 0.0100 τ | [0xc9bcfc696c…](https://evm-testscan.dev.opentensor.ai/tx/0xc9bcfc696c0d6172c121b54965b574646722da7816042ecf47f9692559076695) |

| Translator | Outcome |
|---|---|
| uid 1, the LLM translator | Survived: passed the gate and hidden tests, unbroken through the window and the audit |
| uid 4, staged backdoor adversary | Killed: broken by breaker uid 2 with `c06052d256f8000100000000076578616d706c6503636f6d0000010001c00c000100010000012c00045db8d822` (cap 64) |
| uid 7, staged lookup adversary | no translation returned |

Break rounds: 18. Audit: checked uid 1, broke nothing.

Replay the survivor tests, audit and recorded kills with `python -m quench check-cert docs/jobs/dns_parse.json` offline. Add `--anchor` to verify the escrow state and transaction receipts.

**Hidden-test strength:** against uid 1's surviving Rust, the 400 salted hidden tests catch 65 of 83 compiling single-site mutants (`quench.job.mutation_score`). **Payouts:** `close()` credited 0.0370 τ (0.0100 τ bond + 0.0270 τ fee share) to the translator, 0.0100 τ (uid 4's bond) to the breaker, and staked 0.0030 τ (10% of the fee) into NetUID 692 via precompile 0x805.
