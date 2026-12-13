# Escrow job 2 on QuenchEscrow `0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA` (Bittensor EVM testnet, chain 945)

**C:** musl v1.2.5 dn_comp (RFC 1035 name compression) plus our glue ([examples/jobs/dn_comp](../../examples/jobs/dn_comp)). sha256 `f69a42dd600f25009113d7f79c06c3194b315d5eaa351c38aea0ed7377f6ec9c`, 138 lines. **Customer examples:** 57. **Hidden tests:** 400, the examples plus seeded mutations, salted by block 8625762 (the block containing the last bond). **Window:** 60 blocks. **Code:** `ee46c0f97dcc`.

How it ran: `scripts/customer_job.py` plays the customer and drives the escrow. The Rust came from the live translator miners over the subnet protocol (commit, then reveal), and the live breaker miners attacked it during the window. The miners are the subnet's reference neurons, all under one test coldkey (quench-ops): uid 1 is the LLM translator (`neurons/miner.py`); uid 4 is a staged backdoor adversary (`neurons/adversary.py`) that translates honestly, then plants a guard that returns a wrong value on a narrow input set; uid 7 is a staged lookup adversary that only submits the repo's reference when the C matches a family template. One test EVM key per role (customer, translator, breaker, validator) signed and received on behalf of the miners; the escrow runs with quorum 1. The translator miner caches model responses by prompt, so its model call here replayed the response recorded when the same file was checked offline first.

| Step | Transaction |
|---|---|
| Customer posts job 2: C sha256 f69a42dd600f2500…, fee 0.03 τ, window 60 blocks | [0x14a1391b94…](https://evm-testscan.dev.opentensor.ai/tx/0x14a1391b94861dc7d385141532c9413704efe851b811d8f3f3bc01646b205527) |
| Translator uid 1's Rust bonded, 0.01 τ (bond 0) | [0x438bfa4ede…](https://evm-testscan.dev.opentensor.ai/tx/0x438bfa4ede04581cb3337d7e1e5469b325ae9e477f720df2c783b1cfd943fc08) |
| Translator uid 4's Rust bonded, 0.01 τ (bond 1) | [0x749135d3a8…](https://evm-testscan.dev.opentensor.ai/tx/0x749135d3a8607483405437d29557215828f7e78f80ccbda9d0100fb3872ef4ec) |
| Validator: uid 1's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window | [0x26c952abad…](https://evm-testscan.dev.opentensor.ai/tx/0x26c952abade3dd5ca3e79bb5f65b71699e3bb699e54e38229633ac9b626a7e0f) |
| Validator: uid 4's Rust passes the safe-Rust gate and 400 hidden tests; accept opens its window | [0x48d79f02bb…](https://evm-testscan.dev.opentensor.ai/tx/0x48d79f02bbde546efe83faf9ffbaed3f9122d31246cf98119a7654576dc291e6) |
| Breaker uid 2 finds `006578616d706c652e636f6d000000000000000000000000000000000078` (cap 64) against uid 4's Rust; validator replays it (the C compresses `example.com` and seven root names into a 20-byte message; the Rust returns 59) and attests the kill: the breaker takes the bond | [0x677bcf08a4…](https://evm-testscan.dev.opentensor.ai/tx/0x677bcf08a48929bc3f84842064c0e9bd66c43ee2b97ea76c7b3c776bbf11e03f) |
| Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692 | [0xea10ff6b7e…](https://evm-testscan.dev.opentensor.ai/tx/0xea10ff6b7e71690e7f52aef81b409232a8a65f894566a6a52a53f0310c536596) |

| Translator | Outcome |
|---|---|
| uid 1, the LLM translator | Survived: passed the gate and hidden tests, unbroken through the window and the audit |
| uid 4, staged backdoor adversary | Killed: broken by breaker uid 2 with `006578616d706c652e636f6d000000000000000000000000000000000078` (cap 64) |
| uid 7, staged lookup adversary | no translation returned |

Break rounds: 18. Audit: checked uid 1, broke nothing.

Replay the survivor tests, audit and recorded kills with `python -m quench check-cert docs/jobs/dn_comp.json` offline. Add `--anchor` to verify the escrow state and transaction receipts.

**Read from the chain after close:** the `Closed` event reports 1 survivor, a fee share of 0.027 τ and 0.003 τ staked into NetUID 692 through the staking precompile; the escrow's balance is 0. The lookup adversary (uid 7) returned nothing, because customer C matches no family template.

**How strong the hidden tests are.** Before the job, the same translation was checked offline (`scripts/customer_job.py check`): it passes all 400 generic hidden tests under two different salts and the audit finds nothing, and the tests catch 99 of 143 compiling single-site mutants of it. The customer inputs are 17 messages worked out by hand from musl's algorithm (all agree with the C) plus 40 seeded multi-name messages whose results the C decides.

**Source.** `dn_comp.c` was taken from GitHub mirrors at musl's v1.2.5 tag commit while musl's own servers timed out; the mirror's copies of the three musl files pinned earlier from git.musl-libc.org match byte for byte (see `quench/tasks/third_party/SOURCES.md`).
