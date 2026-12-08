# Escrow run: job 1 on QuenchEscrow `0x333A3DadA5cEFcB1F29dBe3ab30A7BBB2D17e5f4` (Bittensor EVM testnet, chain 945)

Task: `leb128` seed 11. C hash `0x1a96549615fe7392…`. Window 40 blocks.

| Step | Transaction |
|---|---|
| Customer posts job 1 (leb128, fee 0.03 τ, window 40 blocks) | [0x024eb0210d…](https://evm-testscan.dev.opentensor.ai/tx/0x024eb0210d9f8a809aed11b8946d68e66253861730f575c0f3461ef5df5ec119) |
| Translator bonds translation A (correct), 0.01 τ | [0xebab746859…](https://evm-testscan.dev.opentensor.ai/tx/0xebab7468595bfeb5e50ca9b7f82f44b27b62c45295867eaf41e8f7fc2f7d7b6d) |
| Translator bonds translation B (planted backdoor), 0.01 τ | [0xcb431c263f…](https://evm-testscan.dev.opentensor.ai/tx/0xcb431c263fe96d190dfd7c4db35f037a0b25d2ac26c99d63ac6931ebde1195f4) |
| Validator (UID 0): translation A passes rustc -F unsafe_code and 120 hidden tests; accept opens its window | [0x6bc2f1f47f…](https://evm-testscan.dev.opentensor.ai/tx/0x6bc2f1f47f12f18fb2b0f7ce41c59060e4a320c5fa4549c26858ea4a1759ae63) |
| Validator (UID 0): translation B passes rustc -F unsafe_code and 120 hidden tests; accept opens its window | [0x8d5068823d…](https://evm-testscan.dev.opentensor.ai/tx/0x8d5068823ded90cd475ed7e34591c76d3cb54f199a51c05537e88b9db615537f) |
| Breaker finds witness `7ff2f79bca0774de90dc` (cap 0) against B; validator replays it (C=(-1, b'') Rust=(1, b'')) and attests the kill | [0xf2ea650f4e…](https://evm-testscan.dev.opentensor.ai/tx/0xf2ea650f4e73ee4710ee8e58660e0957e92918c506cc90033ac67adb3f067d38) |
| Window closes; anyone settles A: bond back plus fee, 10% of the fee staked into NetUID 692 | [0x3da9362fd2…](https://evm-testscan.dev.opentensor.ai/tx/0x3da9362fd286b6c41533dff59f7b6d9dbaf212a0bf66f1b15033c6d01424009b) |

| Account | Change (τ, includes gas) |
|---|---|
| customer | -0.032573 |
| translator | +0.014737 |
| breaker | +0.009999 |

The Survived event shows **paid 0.037 τ, staked 0.003 τ**: the 10% buyback went through the staking precompile (0x805) without reverting.

**Refusal seen in an earlier run (job 0).** A kill was attested after job 0's 15-block window had closed (the public RPC rate-limited the script for about a minute). The contract reverted with `WindowClosed` ([0x5be7b11b…](https://evm-testscan.dev.opentensor.ai/tx/0x5be7b11bd90c4bee560dc590998328cfdbaa2824c01434c4274dc067898a239c)). A breaker that misses the window gets nothing, so job 1 uses a 40-block window.
