# Escrow job 0 on QuenchEscrow `0x62501B4843fA9Add2D9a3D96182CD10304B86522` (Bittensor EVM testnet, chain 945)

**C:** the same musl v1.2.5 fnmatch plus C-locale glue as job 1 ([examples/jobs/fnmatch](../../examples/jobs/fnmatch)), rerun as the first job on escrow v3. sha256 `c62a87efd2ee491e5620071340682f2d4d7ff307a4e1cf4a54a46c2aa64ece7d`, 384 lines. **Customer examples:** 47. **Hidden tests:** 400, the examples plus seeded mutations, salted by block 8648442 (the block containing the last bond). **Window:** 60 blocks, then an audit window of 20 blocks. **Code:** `c8f9067a08a8`.

How it ran: `scripts/customer_job.py` plays the customer and drives the escrow. The Rust came from the live translator miners over the subnet protocol (commit, then reveal), and the live breaker miners attacked it during the window. The miners are the subnet's reference neurons, all under one test coldkey (quench-ops): uid 1 is the LLM translator (`neurons/miner.py`); uid 4 is a staged backdoor adversary (`neurons/adversary.py`) that translates honestly, then plants a guard that returns a wrong value on a narrow input set; uid 7 is a staged lookup adversary that only submits the repo's reference when the C matches a family template. One test EVM key per role (customer, translator, breaker, validator) signed and received on behalf of the miners; the escrow runs with quorum 1. The translator miner caches model responses by prompt, so its model call here replayed the response recorded when the same file was checked offline first.

| Step | Transaction |
|---|---|
| Customer posts job 0: C sha256 c62a87efd2ee491e…, fee 0.03 τ, break window 60 blocks, then an audit window of 20 | [0x5c562f3292…](https://evm-testscan.dev.opentensor.ai/tx/0x5c562f3292c8fc82f67eaa7b4f569b4071e7212cbc91091f0959ebbb4636d933) |
| Translator uid 1's Rust bonded, 0.01 τ (bond 0) | [0x652f06a6da…](https://evm-testscan.dev.opentensor.ai/tx/0x652f06a6daddb6d089cce78f84ea17039033f91abc5f334a69bc1a80371eff72) |
| Translator uid 4's Rust bonded, 0.01 τ (bond 1) | [0x87880f951e…](https://evm-testscan.dev.opentensor.ai/tx/0x87880f951e56d2a15af061c73eba3df9c5604908bd8ea1ceeb962f2022c790d4) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window | [0xe6b0285418…](https://evm-testscan.dev.opentensor.ai/tx/0xe6b02854189322ab6039f31505749eabe36ea3c5e3dbe9190cfc9cc80b3f7b3c) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window | [0xd13391fa21…](https://evm-testscan.dev.opentensor.ai/tx/0xd13391fa21b3f8396d187356a6f53df39966b1033fc0d0a5f6ebce5a7184ac28) |
| Breaker uid 2 finds `c071f4fc000000f06e2e63` (cap 64) against uid 4's Rust; validator replays it (C=(1, b'\x01') Rust=(5921370, b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x) and attests the kill: the breaker takes the bond | [0x45fec96604…](https://evm-testscan.dev.opentensor.ai/tx/0x45fec9660456512da06b2896b1cc8d5efd4fbf7173d0a69a61dc4faf5a4299fd) |
| Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 (credited; each payee withdraws) | [0xb32e4feee5…](https://evm-testscan.dev.opentensor.ai/tx/0xb32e4feee56d05e39c89e69ece4715536787cfaf4b1b88b0f7662ad26b917553) |
| Translator key withdraws 0.0370 τ | [0x5fe9b27f2d…](https://evm-testscan.dev.opentensor.ai/tx/0x5fe9b27f2d0eeae390f4b0d5a57832bde5532d6ade6a6f1e7353a2cf34f328eb) |
| Breaker key withdraws 0.0100 τ | [0x734ce7e2d0…](https://evm-testscan.dev.opentensor.ai/tx/0x734ce7e2d04a2d1def8749e63c1315c9251968b357be196f4f1921b592e2f7bd) |

| Translator | Outcome |
|---|---|
| uid 1, the LLM translator | Survived: passed the gate and hidden tests, unbroken through the window and the audit |
| uid 4, staged backdoor adversary | Killed: broken by breaker uid 2 with `c071f4fc000000f06e2e63` (cap 64) |
| uid 7, staged lookup adversary | no translation returned |

Break rounds: 21. Audit: checked uid 1, broke nothing.

Replay the survivor tests, audit and recorded kills with `python -m quench check-cert docs/jobs/fnmatch-v3.json` offline. Add `--anchor` to verify the escrow state and transaction receipts.
