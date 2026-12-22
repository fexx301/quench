# V5.1 DNS comparison on Bittensor testnet

[Batch 0 on V5.1](dns_batch_v51.json) used **1,112,791 settlement gas** including the separate staking call, 85.3% less than [batch 0 on V5](dns_batch_v5.md). Both used the same three DNS functions, Rust submissions, compiled modules, validator accounts, breaker keys and payout recipients. Each used a different bond block to seed 1,200 checks. Quench operated all roles.

## Gas per transaction

| Step | V5 | V5.1 |
|---|---:|---:|
| post | 118,021 | 118,041 |
| bond | 132,374 | 132,404 |
| disclose | 39,793 | 39,750 |
| review | 164,387 | 164,369 |
| coverage | 300,012 | 300,268 |
| close | 6,730,778 | 155,232 |
| flush | 0 | 105,605 |
| withdraw-translator | 32,418 | 32,374 |
| withdraw-breaker | 32,418 | 32,374 |
| withdraw-breaker2 | 32,418 | 32,374 |
| **Settlement total** | **7,582,619** | **1,112,791** |
| Average per function | 2,527,539.7 | 370,930.3 |
| Deployment, excluded | 3,164,064 | 3,285,537 |
| Wallet funding, excluded | 21,000 | 21,000 |

This comparison counts nine transactions for V5 and ten for V5.1. It includes all three withdrawals on each contract. The EVM gas price was 10 gwei. V5.1 settlement cost 0.01112791 test TAO, or 3.71 times the small test fee. The entire V5.1 EVM run cost 0.04419328 test TAO including deployment and funding. A separate native transfer, testnet extrinsic 8711986-0006, moved 0.05 test TAO between Quench wallets and incurred a 0.000110409 test TAO fee.

The V5 close was unusually expensive. The result measures these two runs, not an expected percentage saving on arbitrary jobs. The second deployment also changed the relayer for the coverage vote. No model was asked to translate the sources again.

## What happened to the fee

The translator received 0.0321 test TAO including the 0.03 returned bond. Both breakers received 0.0003 each. The contract reserved 0.0003 from the combined 0.003 fee. The operator separately contributed **0.0018** to reach a total stake of **0.0021**. Most of that stake came from the operator. Neither profitability nor fee-only sustainability follows from this trial.

The staking call is separate from closing the job. The [local seven-batch rehearsal](../v51-local.json) shows how reserves can accumulate without a top-up. The funded comparison used one batch and an explicit top-up. V4 remains the general job default.

## Receipts

| V5.1 step | Block | Explorer |
|---|---:|---|
| deploy | 8711995 | [0x0ea0aa0304…](https://evm-testscan.dev.opentensor.ai/tx/0x0ea0aa03040ec76388d71edc4dbce44de0f5c6f0bf65f487f149f4d03b5ec0c0) |
| fund | 8711996 | [0xefb994ad46…](https://evm-testscan.dev.opentensor.ai/tx/0xefb994ad46370d8c7a12ceb48a3e370e5e9c650802f1d584c7bf6e5bdb7ee3e4) |
| post | 8711997 | [0x259c10047b…](https://evm-testscan.dev.opentensor.ai/tx/0x259c10047b2f65b65da0d06cda7600c7d06235246f1bfea400983c0cce88b947) |
| bond | 8711998 | [0xf95703e26a…](https://evm-testscan.dev.opentensor.ai/tx/0xf95703e26a858546c8f27cb5193fa511aab33848a4599047fafe4edee388a20a) |
| disclose | 8712008 | [0xdd169c63db…](https://evm-testscan.dev.opentensor.ai/tx/0xdd169c63db139285c167bd58b695d002f1ec25e5a030e37fc32213ac2227ad92) |
| review | 8712042 | [0xf434d24ad6…](https://evm-testscan.dev.opentensor.ai/tx/0xf434d24ad6e3f629c0891351e176d1cf84b4cfaf4e4fd67575a18665b9648647) |
| coverage | 8712084 | [0x64fdad9b33…](https://evm-testscan.dev.opentensor.ai/tx/0x64fdad9b332681d9e265f9fa3b771f810dbd7eb06f8cd83a119280d6be4b9bce) |
| close | 8712101 | [0xb5912f814c…](https://evm-testscan.dev.opentensor.ai/tx/0xb5912f814cdf154ef43616f09311a28c124433265c5312f14ef8022d727c6d61) |
| flush | 8712102 | [0x0cf3e4638a…](https://evm-testscan.dev.opentensor.ai/tx/0x0cf3e4638aca1f842c87a88e76d58d830fe9837d177ef33b09caac213b4f4a4b) |
| withdraw-translator | 8712103 | [0x89b9bef473…](https://evm-testscan.dev.opentensor.ai/tx/0x89b9bef473175cf50ba1b2a1542cbde0a49d0b0281c7bc9abfe6bfb7108712ad) |
| withdraw-breaker | 8712104 | [0x1a0ff67004…](https://evm-testscan.dev.opentensor.ai/tx/0x1a0ff670041c12035ed5672f8182f67dfdcf022a0960f0292a6ca6bfd0e73132) |
| withdraw-breaker2 | 8712105 | [0x375ad470d6…](https://evm-testscan.dev.opentensor.ai/tx/0x375ad470d63a47b4b45454e0272fc8e9d10cc867724c1e61cc7798e0bd1f3bc1) |

## Reproduce

From an installed Quench checkout, run

```sh
python -m quench check-cert docs/jobs/dns_batch_v51.json
python -m quench check-cert docs/jobs/dns_batch_v51.json --anchor
python scripts/v51_report.py
```

The anchored command requires access to public historical chain state. No command above loads signing keys, sends transactions or calls a model. The six signed breaker responses concern deliberately simple controls and do not establish equivalence.
