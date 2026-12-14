# Escrow job 3 on QuenchEscrow `0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd` (Bittensor EVM testnet, chain 945)

The [Redis 7.2.4 CRC16 function](https://github.com/redis/redis/blob/7.2.4/src/crc16.c)
ran on Quench v3. [UID 1’s Rust](redis_crc16.rs) survived 400 tests, 19 breaker
rounds and the final audit. UID 2 caught a deliberate error in UID 4’s staged
submission in round one. All 12 receipts, six votes and both withdrawals
verified against the [certificate](redis_crc16.json).

Quench ran this trial using public source. Redis did not commission it.
Both voter UIDs (0 and 3) belong to the subnet owner. One driver computed the
verdicts and signed through two validator accounts. The miners also run under
Quench control. This demonstrates settlement with a staged negative control.
Independent validation and v4 coverage payments remain separate milestones.

## Reproduction

The [submitted source](../../examples/jobs/redis_crc16/live.c) has SHA-256
`15dbeb1e6dad075bf21ede35ae25c6f28265be3a3cce7b23db5f17c8e8a7409d`.
It retains the original copyright and license notice, which accompanies the
Rust lookup table. The trial used the deployed protocol and driver at
`cb166479dbbc` with a local in-process transaction signer and receipt journal.
The deployed harness supplies stdint.h, so the live file leaves the first
line blank. The two source variants agreed on outputs and fuel for all 400
preflight cases. Separate builds embedded different temporary file paths.

The 36 Quench examples and 364 seeded cases used salt block 8656631.
The escrow windows lasted 60 and 20 blocks. A separate local cross-check
matched Python's CRC16 implementation on 1,036 cases. Reproduce it with
`python -m pytest -q tests/test_customer_job.py -k redis_crc16_testnet`.

## Settlement

The customer posted 0.03 test TAO and the translator account bonded 0.01
for each of two submissions. The surviving translation received 0.027 plus
its returned bond, the breaker received the other 0.01 bond, and 0.003 went
to staking. These figures exclude network gas.

| Step | Transaction |
|---|---|
| Customer posts job 3: C sha256 15dbeb1e6dad075b…, fee 0.03 τ, break window 60 blocks, then an audit window of 20 | [0xd3ba93824c…](https://evm-testscan.dev.opentensor.ai/tx/0xd3ba93824c6c2f32f2d19a5efb6dd7a8de304cdeaf72695313f05b9990065f3c) |
| Translator uid 1's Rust bonded, 0.01 τ (bond 0) | [0x8410cda1f1…](https://evm-testscan.dev.opentensor.ai/tx/0x8410cda1f181e42dbf26410e9ed536b10231f5c8d8d48da4f33ffe639b6f357e) |
| Translator uid 4's Rust bonded, 0.01 τ (bond 1) | [0xc3cf08d792…](https://evm-testscan.dev.opentensor.ai/tx/0xc3cf08d792631e4637f33b4d5e819ff34288e0fd291a29e9c15e45938bde6c02) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0xd4025500de…](https://evm-testscan.dev.opentensor.ai/tx/0xd4025500de737175df0cc0d45fbf66c5a56afc3e831ed6acea57395e6d0e2f1c) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0x5094a4a460…](https://evm-testscan.dev.opentensor.ai/tx/0x5094a4a4609f904ad619d270942dc6fcde233d6dd4a7446678023c354dc27e1b) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 0, vote 1 of 2) | [0x276e1cc61f…](https://evm-testscan.dev.opentensor.ai/tx/0x276e1cc61fd1c4745315c3fc2fbb31f7e769b635adfa647ee420fe3714492379) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window (validator uid 3, vote 2 of 2) | [0x62b7946a76…](https://evm-testscan.dev.opentensor.ai/tx/0x62b7946a76bcf1d834c9e0204611de480d8e9bcab21ec90c32474f9b42ea95dd) |
| Breaker uid 2 finds `e8fbe4c41000106c39` (cap 0) against uid 4's Rust; validator replays it (C=(-1, b'') Rust=(5921370, b'')) and attests the kill: the breaker takes the bond (validator uid 0, vote 1 of 2) | [0x58a9072730…](https://evm-testscan.dev.opentensor.ai/tx/0x58a9072730c467554d0a527981abda61f140ec9d5ff9d100815770a104818653) |
| Breaker uid 2 finds `e8fbe4c41000106c39` (cap 0) against uid 4's Rust; validator replays it (C=(-1, b'') Rust=(5921370, b'')) and attests the kill: the breaker takes the bond (validator uid 3, vote 2 of 2) | [0x4a97d70923…](https://evm-testscan.dev.opentensor.ai/tx/0x4a97d7092386c58b4779977717d2adf98555ffe420170177f7f0fca8cff2d5bd) |
| Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 (credited; each payee withdraws) | [0xcb5b54c874…](https://evm-testscan.dev.opentensor.ai/tx/0xcb5b54c8741a22abae0b75d8c0971fd004705d1cb1c72036ff7245ab0c6777e1) |
| Translator key withdraws 0.0370 τ | [0x86054bbc59…](https://evm-testscan.dev.opentensor.ai/tx/0x86054bbc59c2996943a3b1d182f677bbf25fdcf8bb1ee7de679518fe2d104ea8) |
| Breaker key withdraws 0.0100 τ | [0x6c5eeadf1f…](https://evm-testscan.dev.opentensor.ai/tx/0x6c5eeadf1f5ec4b58dfceab8c354775ea1abef7d511020ec7c387d6cefbb2f75) |

| Translator | Outcome |
|---|---|
| uid 1, the LLM translator | Survived: passed the gate and hidden tests, unbroken through the window and the audit |
| uid 4, staged backdoor adversary | Killed: broken by breaker uid 2 with `e8fbe4c41000106c39` (cap 0) |
| uid 7, staged lookup adversary | no translation returned |

Break rounds: 19. Audit: checked uid 1, broke nothing.

Replay the survivor tests, audit and recorded kills with `python -m quench check-cert docs/jobs/redis_crc16.json` offline. Add `--anchor` to verify the escrow state and transaction receipts.
