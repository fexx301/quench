# Escrow job 0 on QuenchEscrow `0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd` (Bittensor EVM testnet, chain 945)

**C:** musl v1.2.5 dn_comp (RFC 1035 name compression) plus our glue ([examples/jobs/dn_comp](../../examples/jobs/dn_comp)), on escrow v3 with quorum 2. sha256 `f69a42dd600f25009113d7f79c06c3194b315d5eaa351c38aea0ed7377f6ec9c`, 138 lines. **Customer examples:** 57. **Hidden tests:** 400, the examples plus seeded mutations, salted by block 8650393 (the block containing the last bond). **Window:** 60 blocks, then an audit window of 20 blocks. **Code:** `effb0bbb7235`.

How it ran: `scripts/customer_job.py` plays the customer and drives the escrow. The Rust came from the live translator miners over the subnet protocol (commit, then reveal), and the live breaker miners attacked it during the window. The miners are the subnet's reference neurons, all under one test coldkey (quench-ops): uid 1 is the LLM translator (`neurons/miner.py`); uid 4 is a staged backdoor adversary (`neurons/adversary.py`) that translates honestly, then plants a guard that returns a wrong value on a narrow input set; uid 7 is a staged lookup adversary that only submits the repo's reference when the C matches a family template. One test EVM key per role (customer, translator, breaker, validator) signed and received on behalf of the miners; the escrow runs with quorum 2 (validators uid 0 and uid 3 each vote with their own linked EVM key; both belong to the subnet owner). The translator miner caches model responses by prompt, so its model call here replayed the response recorded when the same file was checked offline first.

| Step | Transaction |
|---|---|
| Customer posts job 0: C sha256 f69a42dd600f2500…, fee 0.03 τ, break window 60 blocks, then an audit window of 20 | [0xb70e05884f…](https://evm-testscan.dev.opentensor.ai/tx/0xb70e05884f810cc5d3540ae69ee786ae6d7ad2c900d971c1a631b8cc5dc30c4b) |
| Translator uid 1's Rust bonded, 0.01 τ (bond 0) | [0xa26905c82a…](https://evm-testscan.dev.opentensor.ai/tx/0xa26905c82a118e26de0b2340b07e210b65894f76b66786aad9ec9373abe3eac1) |
| Translator uid 4's Rust bonded, 0.01 τ (bond 1) | [0x9080f09536…](https://evm-testscan.dev.opentensor.ai/tx/0x9080f09536bc0612714ee9e76404b73c3c0027daf456cfba5104c28c3318d087) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0x087852d282…](https://evm-testscan.dev.opentensor.ai/tx/0x087852d2826a455fb70dde83fb8ed10aebf2505cbdbfd841325ea8abbe001b13) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0x3a9fef9be5…](https://evm-testscan.dev.opentensor.ai/tx/0x3a9fef9be579f5b4a809b50db43cdf2b115be0612ff031c3d3e36f7b72b95bc3) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0x3e8fe0b7bd…](https://evm-testscan.dev.opentensor.ai/tx/0x3e8fe0b7bd9ef248f54c8e1c4104a92e075e071d69f323051a0db1ec9ea7b361) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0xbc3286ee9e…](https://evm-testscan.dev.opentensor.ai/tx/0xbc3286ee9e62ac9eb32c2ed559ae15cd60f771cee451a89a0a4846ac34003759) |
| Breaker uid 2 finds `c071f4fc000000f02e636f6d00` (cap 64) against uid 4's Rust; validator replays it (C=(14, b'\x03q\xf4\xfc\x00\x00\x00\x01\xf0\x03com\x00') Rust=(5921370,) and attests the kill: the breaker takes the bond (validator uid 0, vote 1 of 2) | [0x70cd16b22b…](https://evm-testscan.dev.opentensor.ai/tx/0x70cd16b22b1decd19021d0dbcf7c098f8dcfe8fdb7ae893ff148a40ef084f05a) |
| Breaker uid 2 finds `c071f4fc000000f02e636f6d00` (cap 64) against uid 4's Rust; validator replays it (C=(14, b'\x03q\xf4\xfc\x00\x00\x00\x01\xf0\x03com\x00') Rust=(5921370,) and attests the kill: the breaker takes the bond (validator uid 3, vote 2 of 2) | [0x1643c95b7f…](https://evm-testscan.dev.opentensor.ai/tx/0x1643c95b7fefbd36d0dfb231dec7e6fd21c6b742e6a8e94fa846fc281a3bcd2f) |
| Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 (credited; each payee withdraws) | [0x0791729bf5…](https://evm-testscan.dev.opentensor.ai/tx/0x0791729bf5df30737d08ad667ec32eccb8b2a2a10ab6f50fbe3633bbcde41de3) |
| Translator key withdraws 0.0370 τ | [0xd4cd468a61…](https://evm-testscan.dev.opentensor.ai/tx/0xd4cd468a61793f1dd989688361863e0cc0aaa4ff07deca65518e5dd81faee71b) |
| Breaker key withdraws 0.0100 τ | [0xeca8b8f9d9…](https://evm-testscan.dev.opentensor.ai/tx/0xeca8b8f9d909c36c28e08a0cfaa13ff69ca246d852beb9764c80480182d24041) |

| Translator | Outcome |
|---|---|
| uid 1, the LLM translator | Survived: passed the gate and hidden tests, unbroken through the window and the audit |
| uid 4, staged backdoor adversary | Killed: broken by breaker uid 2 with `c071f4fc000000f02e636f6d00` (cap 64) |
| uid 7, staged lookup adversary | no translation returned |

Break rounds: 19. Audit: checked uid 1, broke nothing.

Replay the survivor tests, audit and recorded kills with `python -m quench check-cert docs/jobs/dn_comp-q2.json` offline. Add `--anchor` to verify the escrow state and transaction receipts.
