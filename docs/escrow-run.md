# Escrow run: job 0 on QuenchEscrow `0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA` (Bittensor EVM testnet, chain 945)

Scripted driver: A is the reference translation, B the same code with a generated backdoor. The judging and every chain call are real; the escrow runs with quorum 1 because NetUID 692 has one validator.

Task: `leb128` seed 12. C hash `0xd2f1fc85007e1dcd…`. Window 40 blocks.

| Step | Transaction |
|---|---|
| Customer posts job 0 (leb128, fee 0.03 τ, window 40 blocks) | [0x79c2ac6dc9…](https://evm-testscan.dev.opentensor.ai/tx/0x79c2ac6dc91147d7627a15f68616237c2202ac66defbc478c9b8c6cb8aba9a61) |
| Translator bonds translation A (correct), 0.01 τ | [0x6f2625b0d6…](https://evm-testscan.dev.opentensor.ai/tx/0x6f2625b0d6986b0ba6292a9db71043a6d85ad38dd130ec61e54a1fd063775c92) |
| Translator bonds translation B (planted backdoor), 0.01 τ | [0x25c4ec6596…](https://evm-testscan.dev.opentensor.ai/tx/0x25c4ec6596990943845a9e46e285b9748ab703fdd121f04d54f3bce3267f3371) |
| Validator (UID 0): translation A passes rustc -F unsafe_code and 120 hidden tests; accept opens its window | [0xb56e91f7a1…](https://evm-testscan.dev.opentensor.ai/tx/0xb56e91f7a1690194921ec3592db9ffd3cb756995184f5e964cfe7ea88411ce6f) |
| Validator (UID 0): translation B passes rustc -F unsafe_code and 120 hidden tests; accept opens its window | [0x21be927027…](https://evm-testscan.dev.opentensor.ai/tx/0x21be9270271f0b6f82196133d603f987ccf76209ac0177c10fdcf0c3ab0c37d2) |
| Breaker finds witness `80818283847a45a988` (cap 300) against B; validator replays it (C=(-1, b'') Rust=(0, b'')) and attests the kill | [0x636a5fe96d…](https://evm-testscan.dev.opentensor.ai/tx/0x636a5fe96ddb68b00cb667d7b39fae013399a49d1f34d473cfca0bb02c9007db) |
| Window closes; anyone closes the job: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 | [0xa1a2ab5baa…](https://evm-testscan.dev.opentensor.ai/tx/0xa1a2ab5baa11dc5733551344d7e8d546d4d1cd996b826792818af4d07df3d959) |

| Account | Change (τ, includes gas) |
|---|---|
| customer | -0.032794 |
| translator | +0.014733 |
| breaker | +0.010000 |

**Checked on chain.**
- The `Killed` event carries the breaker `0xc1d3…B717`, cap 300 and the witness bytes `80818283847a45a988`, so anyone can replay the kill against the C hash.
- The `Closed` event shows 1 survivor, a fee share of 0.027 τ and 0.003 τ staked through the staking precompile (0x805).
- The escrow balance after close is 0: the fee (0.03) and both bonds (0.02) went out as 0.01 bond plus 0.027 share to the translator, 0.01 to the breaker and 0.003 staked.

## History: v1 contract (`0x333A3DadA5cEFcB1F29dBe3ab30A7BBB2D17e5f4`)

v1 took a single validator's word for a kill (a hash only, with no witness on chain) and paid the fee to whichever survivor was settled first. A review flagged both problems, and v2 fixes them with quorum votes, the witness on chain and an even fee split at close. v1 still ran the same flow: job 1 killed a backdoored bond ([0xf2ea650f…](https://evm-testscan.dev.opentensor.ai/tx/0xf2ea650f4e73ee4710ee8e58660e0957e92918c506cc90033ac67adb3f067d38)) and paid the survivor 0.037 τ with 0.003 τ staked ([0x3da9362f…](https://evm-testscan.dev.opentensor.ai/tx/0x3da9362fd286b6c41533dff59f7b6d9dbaf212a0bf66f1b15033c6d01424009b)). Job 0 showed the late-kill refusal: an attestation sent after the window had closed reverted with `WindowClosed` ([0x5be7b11b…](https://evm-testscan.dev.opentensor.ai/tx/0x5be7b11bd90c4bee560dc590998328cfdbaa2824c01434c4274dc067898a239c)).
