# Escrow job 1 on QuenchEscrow `0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA` (Bittensor EVM testnet, chain 945)

**C:** musl v1.2.5 fnmatch plus our C-locale glue ([examples/jobs/fnmatch](../../examples/jobs/fnmatch)). sha256 `c62a87efd2ee491e5620071340682f2d4d7ff307a4e1cf4a54a46c2aa64ece7d`, 384 lines. **Customer examples:** 47. **Hidden tests:** 400, the examples plus seeded mutations, salted by block 8625556 (the block containing the last bond). **Window:** 60 blocks. **Code:** `c5dc7596d216`.

How it ran: `scripts/customer_job.py` plays the customer and drives the escrow. The Rust came from the live translator miners over the subnet protocol (commit, then reveal), and the live breaker miners attacked it during the window. The miners are the subnet's reference neurons, all under one test coldkey (quench-ops): uid 1 is the LLM translator (`neurons/miner.py`); uid 4 is a staged backdoor adversary (`neurons/adversary.py`) that translates honestly, then plants a guard that returns a wrong value on a narrow input set; uid 7 is a staged lookup adversary that only submits the repo's reference when the C matches a family template. One test EVM key per role (customer, translator, breaker, validator) signed and received on behalf of the miners; the escrow runs with quorum 1. The translator miner caches model responses by prompt, so its model call here replayed the response recorded when the same file was checked offline first.

| Step | Transaction |
|---|---|
| Customer posts job 1: C sha256 c62a87efd2ee491e…, fee 0.03 τ, window 60 blocks | [0x71e0226f64…](https://evm-testscan.dev.opentensor.ai/tx/0x71e0226f644c246e72a1ae6b5fb8df6fed30069140f809eebce444cb7bdbf831) |
| Translator uid 1's Rust bonded, 0.01 τ (bond 0) | [0x1e25188897…](https://evm-testscan.dev.opentensor.ai/tx/0x1e25188897c8106c8b5495160f388d1e734f43acdcd7cdf8c571fa0b4b53539e) |
| Translator uid 4's Rust bonded, 0.01 τ (bond 1) | [0xfc240c276b…](https://evm-testscan.dev.opentensor.ai/tx/0xfc240c276b6461015b9a95f6cb92287956315baed816bce8062f878ccb495cac) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window | [0x104db886fa…](https://evm-testscan.dev.opentensor.ai/tx/0x104db886fa72ec5e1760460cfc856fb396bd439a8a37f2d188c36efd6d484ba9) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window | [0x9f7fa36d2a…](https://evm-testscan.dev.opentensor.ai/tx/0x9f7fa36d2a642f4dffe83d2ba1eeed0ff97d600e0d6ea392552a3c533ab8e0db) |
| Breaker uid 2 finds `6f687311ac3761696e2e63` (cap 64) against uid 4's Rust; validator replays it (C returns -2, the input has no 0 separator; the Rust returns 5921370, the value its planted guard returns) and attests the kill: the breaker takes the bond | [0x10a038a9fd…](https://evm-testscan.dev.opentensor.ai/tx/0x10a038a9fdeb00aff6e0fe6027d8272252eb5a963a8c0cf9526bb06e2bd9e208) |
| Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 | [0x870cfc85ba…](https://evm-testscan.dev.opentensor.ai/tx/0x870cfc85bab591d9151be09a4a4b9e2735aed4b40b41a65b378a82ef2bb00dbc) |

| Translator | Outcome |
|---|---|
| uid 1, the LLM translator | Survived: passed the gate and hidden tests, unbroken through the window and the audit |
| uid 4, staged backdoor adversary | Killed: broken by breaker uid 2 with `6f687311ac3761696e2e63` (cap 64) |
| uid 7, staged lookup adversary | no translation returned |

Break rounds: 18. Audit: checked uid 1, broke nothing.

Replay the survivor tests, audit and recorded kills with `python -m quench check-cert docs/jobs/fnmatch.json` offline. Add `--anchor` to verify the escrow state and transaction receipts.

**Read from the chain after close:** the `Closed` event reports 1 survivor, a fee share of 0.027 τ and 0.003 τ staked into NetUID 692 through the staking precompile; the escrow's balance is 0. The lookup adversary (uid 7) returned nothing, because customer C matches no family template.

**How strong the hidden tests are.** A customer's C has no structure-aware generator, so its hidden tests are generic. Before the job, the same translation was checked offline (`scripts/customer_job.py check`): it passes all 400 tests under two different salts, and the tests catch 110 of 200 single-site mutants of it (104/200 at 120 tests). Of the 96 mutants that 120 tests miss, 13 fall to 3 s of example-seeded fuzzing; the rest resisted, and some are equivalent to the original. Breakers and the audit are what find deeper bugs, as they did here with the backdoor.
