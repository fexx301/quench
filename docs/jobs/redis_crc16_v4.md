# Redis CRC16 on QuenchEscrow V4

On December 14, 2026, UID 2 earned **0.006 test TAO** for checking a translation
that survived. The [v4 contract](https://evm-testscan.dev.opentensor.ai/address/0x6b053b56c96517d084aD501354D75C7b25d5Ce01)
settled job 0 on Bittensor EVM testnet, chain 945, subnet 692.
[Download the signed job record](redis_crc16_v4.json) or [inspect the Rust](redis_crc16.rs).

## What happened

UID 1 returned the same Rust bytes as in the [earlier v3 trial](redis_crc16.md).
The coordinator verified the miner's signed commitment and reveal and ran the
[36 examples](../../examples/jobs/redis_crc16/examples.txt) before funding.
This was a single-translator trial. The coordinator knew the Rust before posting
and kept the nonce private until disclosure. The live contract enforced separate
bond and disclosure periods. This run did not test competition between translators.

The C was the [Redis 7.2.4 CRC16 function with the Quench adapter](../../examples/jobs/redis_crc16/live.c).
The disclosure matched the commitment. Block 8658042 supplied the hidden-test salt.
The coordinator checked 400 cases including the 36 examples, then validator UIDs
0 and 3 approved the compiled module. The 60-block window started at 8658047.

The testnet WebSocket timed out during miner discovery. The coordinator resumed
the same job using the EVM metagraph. The first recorded breaker request was at
block 8658063. Ten signed rounds included both the paid Rust and a separate
control using reversed byte order. UID 2 reproduced the control error in all
ten rounds. These were repeated trials of the same control. There were no
reported mismatches on the paid Rust. The pre-payout audit found none either.

Both validators attested the same coverage evidence during the 20-block audit
window. The breaker earned one share of the coverage pool. No paid bond was
forfeited. The escrow held zero wei after withdrawals.

## Accounting

| Item | Test TAO |
|---|---:|
| Job fee | 0.03000000 |
| Translator fee share | 0.02100000 |
| Breaker coverage share | 0.00600000 |
| Subnet staking | 0.00300000 |
| Translator bond returned | 0.01000000 |
| Translator withdrawal including bond | 0.03100000 |
| Breaker withdrawal | 0.00600000 |
| Gas for 10 job transactions | 0.01480808 |
| Gas for the 0.035 internal funding transfer | 0.00021000 |
| One-time contract deployment gas | 0.03890628 |
| Total network gas including deployment and transfer | 0.05392436 |

Gas for the job alone was 49.36% of the customer fee. The gross coverage payment
does not measure net profit. Test TAO amounts do not establish mainnet prices.
The customer, both validators and the two miners were under common control.
Redis did not commission the trial. This result demonstrates the coverage
payment path and cannot establish independent operation or customer demand.

## Replay

From the installed checkout, run

```sh
python -m quench check-cert docs/jobs/redis_crc16_v4.json
python -m quench check-cert docs/jobs/redis_crc16_v4.json --anchor
python scripts/v4_testnet.py verify
```

Offline verification checks signed messages, admission, replayed control evidence,
the coverage digest and the audit. The online check also checks the deployed
runtime, block hashes, contract calls, vote events and withdrawals. It requires
testnet RPC access. The driver is specific to this trial and the recorded role
accounts. The general customer and independent voting paths remain on v3.

## Transactions

| Action | Testnet transaction |
|---|---|
| Deployment | [0x0ac136ca020c…](https://evm-testscan.dev.opentensor.ai/tx/0x0ac136ca020c79cb20a52a2b70e607904c1d88d2987a72178d150cccf21f6ec4) |
| Fund | [0x0ea73096350e…](https://evm-testscan.dev.opentensor.ai/tx/0x0ea73096350ea5f06bc1186b21122d59e4b7edd52daed9f7debbff2152a0fb04) |
| Post | [0xd011c0427de7…](https://evm-testscan.dev.opentensor.ai/tx/0xd011c0427de7b55f7114a0429bf063e5358b0f00d9e6584ab2dee8c3af9d63d1) |
| Bond | [0x73caefaf43ed…](https://evm-testscan.dev.opentensor.ai/tx/0x73caefaf43ed55b24e74867490483d2218786ce00fc876a96edff54117a52212) |
| Disclose | [0x0b7f1aa497ea…](https://evm-testscan.dev.opentensor.ai/tx/0x0b7f1aa497ea1021ddb1a6fe3f10ca93f2d9ac5bcd3f0d63cdc21786378c6dcc) |
| Accept validator | [0xe974f8ae19b0…](https://evm-testscan.dev.opentensor.ai/tx/0xe974f8ae19b08096385e3cae618b78892954bc1e9dc3a4df96b49b986454a092) |
| Accept validator b | [0xbbce27cddbcf…](https://evm-testscan.dev.opentensor.ai/tx/0xbbce27cddbcff0ff3a8f0946dd788d30e9f5507cb3b984a2eb91efbb4c88490d) |
| Coverage validator | [0x1ffb9a773555…](https://evm-testscan.dev.opentensor.ai/tx/0x1ffb9a77355599556de6372c9fd70a43828293d7b52b31856aa1709514d464ea) |
| Coverage validator b | [0x85bbabc9cd97…](https://evm-testscan.dev.opentensor.ai/tx/0x85bbabc9cd9739af62b53a7ba30c36abbbd923f08c53ecfac426e93dd62ebd87) |
| Close | [0x8e02445ea9b0…](https://evm-testscan.dev.opentensor.ai/tx/0x8e02445ea9b0f806871f3dc9822cdad5aecbeb680ae3e809f418079375446e2c) |
| Withdraw translator | [0x44d32780e92e…](https://evm-testscan.dev.opentensor.ai/tx/0x44d32780e92ed381727f161fb2de4eec562b0bf50a7a64c6c9b61ba26b32cef9) |
| Withdraw breaker | [0x42342016bb7f…](https://evm-testscan.dev.opentensor.ai/tx/0x42342016bb7f26dc33a73f07404268b756588f56be2a15206a55ac8b58217645) |
