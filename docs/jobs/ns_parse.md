# Escrow job 2 on QuenchEscrow `0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd` (Bittensor EVM testnet, chain 945)

**C:** musl v1.2.5 ns_parse (`ns_initparse`, `ns_skiprr`, `ns_parserr`, `ns_name_uncompress`) with musl `dn_skipname` and `dn_expand` plus our harness ([examples/jobs/ns_parse](../../examples/jobs/ns_parse)), on escrow v3 with quorum 2. sha256 `7083bd9d60c4d3a599f9c77148dae08151adb8082509351e7391b9b453598e44`, 291 lines. **Examples:** 79 (19 hand-worked, 60 seeded). **Hidden tests:** 400, the examples plus seeded mutations, salted by block 8652758 (the block containing bond 1). **Window:** 60 blocks, then an audit window of 20 blocks. **Code:** `7f327a658c96`. **Run time:** Dec 13, 2026, 15:36–16:11 UTC (16:36–17:11 WAT).

How it ran: `scripts/customer_job.py` plays the customer and drives the escrow (a testnet escrow job, not a paying buyer). The miners are the subnet's reference neurons, all under one test coldkey (quench-ops): uid 1 is the LLM translator (`neurons/miner.py`); uid 4 is a staged backdoor adversary (`neurons/adversary.py`) that translates honestly, then plants a guard that returns a wrong value on a narrow input set; uid 7 is a staged lookup adversary that only submits the repo's reference when the C matches a family template. One test EVM key per role (customer, translator, breaker, validator) signed and received on behalf of the miners; the escrow runs with quorum 2 (validators uid 0 and uid 3 each vote with their own linked EVM key; both belong to the subnet owner). On the initial `/commit` pass, uid 1 timed out at 600 s while uid 4 translated `ns_parse` live (no prior offline run), bonded as bond 0, passed 400 hidden tests, and was killed in break round 1 by breaker uid 2 (validator uid 3's second vote landed in block 8652727 while the driver hit a testnet RPC 429 during polling). Because job 2 stays open for bonding until its deadline (`8657669`), uid 1 then committed and revealed over the subnet protocol (in 15 s, hitting the server's prompt cache written during uid 4's call), bonded as bond 1, passed 400 hidden tests salted by the block containing its bond, `8652758`, survived 21 break rounds (rounds 2–22) and the pre-payout audit, and closed the job.

| Step | Transaction |
|---|---|
| Customer posts job 2: C sha256 7083bd9d60c4d3a5…, fee 0.03 τ, break window 60 blocks, then an audit window of 20 | [0x5140bb282e…](https://evm-testscan.dev.opentensor.ai/tx/0x5140bb282ef0b27cf7f9117e5d8a7b80c42d5bd12c0016b6c4ea5602b392f752) |
| Translator uid 4's Rust bonded, 0.01 τ (bond 0) | [0x3ec402f7c2…](https://evm-testscan.dev.opentensor.ai/tx/0x3ec402f7c2d5caaefa93ae0b57a57ccccfdd6bdf0809371adacbcc81a148eebf) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0xdf228edd6b…](https://evm-testscan.dev.opentensor.ai/tx/0xdf228edd6b5ea1bc4fff0b68191032f3ce2645b8f603b32f843a47381d1633d7) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0x16e2d72940…](https://evm-testscan.dev.opentensor.ai/tx/0x16e2d72940884f1a262faacadc5674e8e1f004cc3b1001bded9d4e9f1b0b96e2) |
| Breaker uid 2 finds `123481800001000100000000076578616d706c6503636f6d000001000178` (cap 256) against uid 4's Rust; validator replays it (C=(-1, b'') Rust=(5921370, b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\) and attests the kill: the breaker takes the bond (validator uid 0, vote 1 of 2) | [0xb4caeaa71d…](https://evm-testscan.dev.opentensor.ai/tx/0xb4caeaa71d7ffb39a149d92adabe351dfb4cd5158ac1565a45386b10cffa1b4c) |
| Breaker uid 2 finds `123481800001000100000000076578616d706c6503636f6d000001000178` (cap 256) against uid 4's Rust; validator replays it (C=(-1, b'') Rust=(5921370, b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\) and attests the kill: the breaker takes the bond (validator uid 3, vote 2 of 2) | [0x39d3376f96…](https://evm-testscan.dev.opentensor.ai/tx/0x39d3376f96b2820d35dd8fe5062e6f9ced436db7ec5fae419f684ccd2dd6a733) |
| Translator uid 1's Rust bonded, 0.01 τ (bond 1) | [0x30f6077003…](https://evm-testscan.dev.opentensor.ai/tx/0x30f60770031438af229f25caf272cb02c11847acfa02c30adebf8de41a1a2849) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0xe62dd927e8…](https://evm-testscan.dev.opentensor.ai/tx/0xe62dd927e839bb348ba1c5fe2b94a6dc32353f326351bbcd66e34af6926ac5f8) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0x887e4820fd…](https://evm-testscan.dev.opentensor.ai/tx/0x887e4820fd0ebdbc2dacde25978bd72bbe3d249e2bbd6bcc12a8a85cfbb0443d) |
| Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 (credited; each payee withdraws) | [0xc0109435f0…](https://evm-testscan.dev.opentensor.ai/tx/0xc0109435f03385f727913d1b4e6de614c30f899ff167810b8f8522ac37206be8) |
| Translator key withdraws 0.0370 τ | [0x8662420b49…](https://evm-testscan.dev.opentensor.ai/tx/0x8662420b497f7c541c2e261eaab032ecb06439530e6a71a65b517c6b4e70aa65) |
| Breaker key withdraws 0.0100 τ | [0x091b284123…](https://evm-testscan.dev.opentensor.ai/tx/0x091b284123380a8b4c84612b94193bfa2f09c2a0b8cfec60ae6cb65f24a97064) |

| Translator | Outcome |
|---|---|
| uid 1, the LLM translator | Survived: passed the gate and hidden tests, unbroken through the window and the audit |
| uid 4, staged backdoor adversary | Killed: broken by breaker uid 2 with `123481800001000100000000076578616d706c6503636f6d000001000178` (cap 256) |
| uid 7, staged lookup adversary | no translation returned |

Break rounds: 22 (round 1 broke uid 4; rounds 2–22 tested uid 1 with 0 witnesses). Audit: checked uid 1, broke nothing.

Re-check everything from this record: `python -m quench check-cert docs/jobs/ns_parse.json` (offline), add `--anchor` to read the job and bonds from the escrow contract.

**Hidden-test strength:** against uid 1's surviving Rust, the 400 salted hidden tests catch 119 of 200 compiling single-site mutants (`quench.job.mutation_score`). **Payouts:** `close()` credited 0.0370 τ (0.0100 τ bond + 0.0270 τ fee share) to the translator, 0.0100 τ (uid 4's bond) to the breaker, and staked 0.0030 τ (10% of the fee) into NetUID 692 via precompile 0x805.
