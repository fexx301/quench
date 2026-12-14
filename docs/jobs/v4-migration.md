# Two live v4 migration trials

Both jobs closed on December 14, 2026 on Bittensor EVM testnet chain 945.
[Job 1](redis_multi_v4.json) tested two breakers with Redis CRC16. [Job 2](dns_multi_v4.json)
verified the new customer default with musl DNS parsing. Job 2 used
`scripts/customer_job.py run` without an escrow override.

| Evidence | Job 1 · Redis CRC16 | Job 2 · musl dns_parse |
|---|---:|---:|
| Examples included in 400 admission cases | 36 | 62 |
| Bonding / disclosure / review blocks | 24 / 32 / 32 | 32 / 32 / 32 |
| Break / audit blocks | 24 / 30 | 30 / 30 |
| Test TAO fee | 0.03 | 0.03 |
| Test TAO bond | 0.01 | 0.01 |
| Translator withdrawal including returned bond | 0.031 | 0.031 |
| Coverage withdrawal per breaker | 0.003 | 0.003 |
| Stake debit | 0.003 | 0.003 |
| Gas for escrow transactions | 0.01628927 | 0.01628939 |
| Gas for funding transfers | 0.00042 | 0.00021 |
| Total gas against 0.025 per-job cap | 0.01670927 | 0.01649939 |

Aggregate gas was **0.03320866 test TAO**. Funding transfers redistributed
existing test balances. Deployment and prior trials are excluded. Escrow gas
alone amounted to about 54% of the fee. This demonstrates gross payments,
without establishing profitability or demand from paying customers.

UID 1 submitted the paid translation. Breakers 2 and 5 each returned one
signed response per job. Each identified a separate incorrect control
([byte order](../../examples/jobs/redis_crc16/byte_order_control.rs) and
[output length](../../examples/jobs/dns_parse/length_control.rs)).
No paid submission was broken. Both validators independently reconstructed the
admission and coverage ballots from the job evidence in separate processes.
All accounts were controlled by Quench. Operator independence remains untested.
Redis and musl did not commission these trials.

UID 5's new payout association was verified at block 8659603. A balance check
stopped the first funding script because the account showed 0.0009995 after a
0.001 transfer. The receipt was reconciled before posting. The remaining balance
covered the 0.0006 withdrawal reserve. No repeat transfer was sent.

## Reproduce

Run from an installed checkout. Omit `--anchor` for a local replay. The
on-chain checks require RPC access to historical state. Both jobs passed
online verification of 11 escrow receipts each, including four votes and
three withdrawals. The three funding transfers were also checked.

```sh
quench check-cert docs/jobs/redis_multi_v4.json --anchor
quench check-cert docs/jobs/dns_multi_v4.json --anchor
quench escrow-watch --version 4 --once
```

Each record contains public signed requests and responses, disclosed sources,
transaction intents, receipt logs and accounting. Historical replay checks the
supplied evidence and cannot prove that no off-chain messages were omitted.

## Job 1 transactions

| Action | Block | Explorer |
|---|---:|---|
| fund customer | 8659809 | [0x9e0717978e…](https://evm-testscan.dev.opentensor.ai/tx/0x9e0717978e0eebe7d9ef60f8edf0f3f26390bb9476ce81190b865ef84de58b43) |
| fund breaker5 | 8659811 | [0x9f77a52982…](https://evm-testscan.dev.opentensor.ai/tx/0x9f77a529820b22d592dbe22353dc10d57218e68c85800cf8e8b3bd3ab75bb9e1) |
| post | 8659860 | [0x71643ccedb…](https://evm-testscan.dev.opentensor.ai/tx/0x71643ccedb0c8406c2eb9c816784295dcab01a3e7652fcb107fb7dbb1d89fedb) |
| bond-1 | 8659863 | [0x9b898f0d00…](https://evm-testscan.dev.opentensor.ai/tx/0x9b898f0d006fea9503538ce36853cb071b412b87bb2ae0843977a17fb0019f7b) |
| disclose-1 | 8659885 | [0x4ec67926af…](https://evm-testscan.dev.opentensor.ai/tx/0x4ec67926af81cc857970af5b79b393cd643721103ff4191ce6f632660d7d0e87) |
| accept-0-0 | 8659919 | [0xe59bc35219…](https://evm-testscan.dev.opentensor.ai/tx/0xe59bc352196ea05df1353ea1939eda42975dab6a397195284f87768eab30f613) |
| accept-0-3 | 8659922 | [0xe3d3b52550…](https://evm-testscan.dev.opentensor.ai/tx/0xe3d3b5255037c51fba1bfeebdba3ec4f93eeeebeb7d8f78a1da367e34bd1aa56) |
| coverage-0 | 8659950 | [0x8a88e7d961…](https://evm-testscan.dev.opentensor.ai/tx/0x8a88e7d96108d4c5b11429d07200f746f175155ab9b1ef5ebe75f5ecc4c0defe) |
| coverage-3 | 8659954 | [0xe705708e49…](https://evm-testscan.dev.opentensor.ai/tx/0xe705708e499fe7f7dfbe62a759130cc9e4433982a731c824d7d5a33b6f77a3f2) |
| close | 8659977 | [0xa564898e1b…](https://evm-testscan.dev.opentensor.ai/tx/0xa564898e1bb9ba110ee09cd2957e572927d509469274c4acad293a4e48ed72aa) |
| withdraw UID 1 | 8659979 | [0x8c30e2bd72…](https://evm-testscan.dev.opentensor.ai/tx/0x8c30e2bd72ab1e3cb131de0dabf236b4811c95a163730d43067f4cac8218b99e) |
| withdraw UID 2 | 8659980 | [0xbec650d750…](https://evm-testscan.dev.opentensor.ai/tx/0xbec650d75083c5e8f0f300cbbbd4089e3e9d958c9c41a2f5d77e0befae499d45) |
| withdraw UID 5 | 8659982 | [0x0d07b1141f…](https://evm-testscan.dev.opentensor.ai/tx/0x0d07b1141f4f2b16abb84b46a223ef4911383a06fbda44508d97dd5ce260e945) |

## Job 2 transactions

| Action | Block | Explorer |
|---|---:|---|
| fund customer | 8660061 | [0xf9a85ee3b7…](https://evm-testscan.dev.opentensor.ai/tx/0xf9a85ee3b70f2d8092021dfd8744139d2335bd1a53024ae76dbf47fcccf3ebb0) |
| post | 8660097 | [0x4184a8e4ca…](https://evm-testscan.dev.opentensor.ai/tx/0x4184a8e4ca17ed815f5f58222188d867a8b3ca2879189cb16dda9d5eff255498) |
| bond-1 | 8660099 | [0xbfaa52a36e…](https://evm-testscan.dev.opentensor.ai/tx/0xbfaa52a36e5c71b98c5367550ffd5e9bde16581efec3239ddf19b8fcc58da433) |
| disclose-1 | 8660131 | [0x7625e907c1…](https://evm-testscan.dev.opentensor.ai/tx/0x7625e907c137a5f0451ae74f32cceaa40f5807ec56655d3d7968ed89296b9742) |
| accept-0-0 | 8660165 | [0xbaa4c8f99b…](https://evm-testscan.dev.opentensor.ai/tx/0xbaa4c8f99b09f7354cb00cadd35fa2558856cea1a1874dbb18aad8d40ef2de66) |
| accept-0-3 | 8660169 | [0xa4ab1913e5…](https://evm-testscan.dev.opentensor.ai/tx/0xa4ab1913e5835cb310b895da336c8e653d07c76d4c288f2e915854a72ee0efba) |
| coverage-0 | 8660203 | [0xb9baca7911…](https://evm-testscan.dev.opentensor.ai/tx/0xb9baca7911438fca4730bb39e132ef2c1f5950a84766a9f6e634a77728a81362) |
| coverage-3 | 8660207 | [0xc9b16320b3…](https://evm-testscan.dev.opentensor.ai/tx/0xc9b16320b323dd8f84ba1a587d22ed01ce415c63384b9a83adf815b13d206fbf) |
| close | 8660230 | [0x4562aa8825…](https://evm-testscan.dev.opentensor.ai/tx/0x4562aa88255a82e4b4a9c4d2e37f80b37f73f382d435f36522c4696596a76720) |
| withdraw UID 1 | 8660232 | [0x73a6e4ebdc…](https://evm-testscan.dev.opentensor.ai/tx/0x73a6e4ebdcb53d3f80cc152855a1d1fbe10ef71c3b2ac1e750af56febe065428) |
| withdraw UID 2 | 8660233 | [0xb506240c45…](https://evm-testscan.dev.opentensor.ai/tx/0xb506240c45b3054a71e10e29ba719e67f574aecc6fe9e37ecac41887e917d10f) |
| withdraw UID 5 | 8660235 | [0xcfa13293f4…](https://evm-testscan.dev.opentensor.ai/tx/0xcfa13293f4d61a023b39165ed742c243fd82180b1d3fb0608029045dc7529a96) |
