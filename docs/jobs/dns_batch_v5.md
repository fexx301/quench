# Three DNS functions settled in a single V5 batch

On December 21, 2026, [QuenchEscrow V5](https://evm-testscan.dev.opentensor.ai/address/0x88AEE7Ac4eF15f75227dac329F8d02b16499616c) on Bittensor EVM testnet chain 945 settled batch 0 in **nine escrow transactions**. Quench operated the customer, both validators and all miners on subnet 692. This was a testnet demonstration using existing code. No outside customer paid for it.

## What changed

The [DNS crate](../../migrations/quench-dns/) packages the Rust already submitted by UID 1 in three separate v3 jobs. V5 bonded the same sources together, in order, under one fresh commitment. No model generated new code during the batch. Each function had a separate decision bit and all three passed.

| Slot | Original job | Example inputs | V5 comparison cases |
|---|---|---:|---:|
| 0 | [dn_comp-q2](dn_comp-q2.md) | 57 | 400 |
| 1 | [dns_parse](dns_parse.md) | 62 | 400 |
| 2 | [ns_parse](ns_parse.md) | 79 | 400 |

Block 8706976 seeded a second corpus. The original and new sets contain 2,400 checks across 2,200 distinct function, input and capacity combinations. Agreement on these cases does not prove equivalence.

Two local processes rebuilt the inputs and signed typed votes with separate validator accounts (UIDs 0 and 3). The relay submitted both votes together. The registered breakers, UIDs 2 and 5, returned six signed responses. Each assignment included a deliberately simple constant-return control separate from the paid translation. Both breakers caught the control on all three tasks. That demonstrates the verification and payment path. It does not establish search depth or an advantage over a centralized service.

## Settlement and costs

| Item | Test TAO |
|---|---:|
| Three customer fees combined | 0.003 |
| Refundable translator bond | 0.03 |
| Translator withdrawal including bond | 0.0324 |
| UID 2 coverage withdrawal | 0.0003 |
| UID 5 coverage withdrawal | 0.0003 |
| Actual staking debit | 0 |
| Gas for nine settlement transactions | 0.07582619 |
| Gas including deployment and funding transfer | 0.10767683 |

The one-time 0.004 test TAO funding transfer moved existing funds between Quench wallets. The original 0.05 test TAO ceiling stopped the close before broadcast. The operator resumed with a 0.125 cap. A separate native transfer (testnet extrinsic 8708850-0006) moved 0.08 test TAO to the relay wallet and incurred a 0.000110409 test TAO native fee, excluded from the EVM gas column. Settlement gas was 2527.5% of the deliberately small test fee. The two breaker accounts also relayed transactions. Their gross payouts do not represent profit.

| Role | Settlement gas paid in test TAO |
|---|---:|
| translator | 0.00204585 |
| breaker | 0.06927583 |
| breaker2 | 0.0033243 |
| customer | 0.00118021 |

The batch used **7,582,619 gas** or **2,527,539.7 per function**. For context, [V4 DNS job 2](dns_multi_v4.json) used 1,628,939 gas in eleven escrow transactions for the same C and Rust as slot 1. V5 used **55.2% more gas** per function relative to that one-job reference. The comparison excludes deployment and wallet funding. Two other functions shared the batch overhead and the terms differed. This compares the recorded batch with one historical job. The other two slots have no matched V4 runs.

The close consumed 6,730,778 gas (88.8% of settlement gas). It recorded zero stake debit, so the translator received 80% of the fee plus the returned bond. The contract catches a failed staking call and leaves the undebited share available for payout. The receipt alone cannot identify the cause of the zero debit. Do not extrapolate local gas savings to this deployment.

## Receipts

| Step | Block | Gas | Explorer |
|---|---:|---:|---|
| deploy | 8706972 | 3,164,064 | [0x4087cc1f44…](https://evm-testscan.dev.opentensor.ai/tx/0x4087cc1f447c872aa17c8e05965cac7620ce4b45a874a0620eac1314d0fa5b55) |
| fund | 8706974 | 21,000 | [0x75e836135d…](https://evm-testscan.dev.opentensor.ai/tx/0x75e836135dfa43b5ff9b433cbc6b6ce20e522cebb96b8d9ddafc4d722a5f2685) |
| post | 8706975 | 118,021 | [0x1eac8959c3…](https://evm-testscan.dev.opentensor.ai/tx/0x1eac8959c31feb1a80bc38621f81d6733002667e1fb73303f2606453a7fc6646) |
| bond | 8706976 | 132,374 | [0x483a66a541…](https://evm-testscan.dev.opentensor.ai/tx/0x483a66a54120254fc2b2fd8cff99552e330b437c26537d6bda440dfafb5a1330) |
| disclose | 8706986 | 39,793 | [0x83c2846739…](https://evm-testscan.dev.opentensor.ai/tx/0x83c28467396bf84a449d90a5524513650f23325b4d3bfcbc3b6ed5af85e6cc99) |
| review | 8707019 | 164,387 | [0xa3e5f2e4bd…](https://evm-testscan.dev.opentensor.ai/tx/0xa3e5f2e4bd5a935b72b46f5d5f92bf42181b4d21886f7e15ab11902c47eac2d7) |
| coverage | 8707062 | 300,012 | [0x05bdada066…](https://evm-testscan.dev.opentensor.ai/tx/0x05bdada066ad7b79d56bf89507b4bc8131ae763124925d2062d4dc5d4440db75) |
| close | 8708854 | 6,730,778 | [0x484e4e0a9d…](https://evm-testscan.dev.opentensor.ai/tx/0x484e4e0a9df22d5b00b24eb3e15222ff726839f8f29f60a92ac0eb9286099419) |
| withdraw-translator | 8708855 | 32,418 | [0xe3f42fe151…](https://evm-testscan.dev.opentensor.ai/tx/0xe3f42fe151075587fcaa1f264d60308854b0d0bf7a99c738a152a29676289ad2) |
| withdraw-breaker | 8708856 | 32,418 | [0xc819a4e0e9…](https://evm-testscan.dev.opentensor.ai/tx/0xc819a4e0e93be74c3a0b2c922aab62084f19cf23094b26a7802038acedb09ba8) |
| withdraw-breaker2 | 8708857 | 32,418 | [0xabf51c86a0…](https://evm-testscan.dev.opentensor.ai/tx/0xabf51c86a058a7353c30bac75c48eaa5237521335292f3f32b3f499a6f27acb2) |

## Reproduce

Run from a Quench checkout with the pinned toolchain. The [certificate](dns_batch_v5.json) refers to committed source material. The first command checks the submitted programs, signatures, receipts and ledger offline. The second also queries the testnet. Neither sends a transaction.

```sh
python -m quench check-cert docs/jobs/dns_batch_v5.json
python -m quench check-cert docs/jobs/dns_batch_v5.json --anchor
python scripts/v5_report.py
```

V4 remains the default for new customer jobs. The V5 pilot supports this fixed DNS batch. The signed reply times and return blocks are observations by the coordinator. The anchored replay verifies the assignment block hashes and contract receipts, not the exact instant a miner began work.
