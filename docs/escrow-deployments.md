# QuenchEscrow deployments (Bittensor EVM testnet, chain 945)

| Version | Address | Source | Used by |
|---|---|---|---|
| v5.1, queued staking | [`0x1f3f8e38De4b03d163A9281429249b380ddF8f8B`](https://evm-testscan.dev.opentensor.ai/address/0x1f3f8e38De4b03d163A9281429249b380ddF8f8B) | `contracts/src/QuenchEscrowV51.sol` | [DNS comparison](jobs/dns_batch_v51.md) |
| v5, experimental batch | [`0x88AEE7Ac4eF15f75227dac329F8d02b16499616c`](https://evm-testscan.dev.opentensor.ai/address/0x88AEE7Ac4eF15f75227dac329F8d02b16499616c) | `contracts/src/QuenchEscrowV5.sol` | [DNS batch 0](jobs/dns_batch_v5.md) |
| v4, quorum 2 (default) | [`0x6b053b56c96517d084aD501354D75C7b25d5Ce01`](https://evm-testscan.dev.opentensor.ai/address/0x6b053b56c96517d084aD501354D75C7b25d5Ce01) | `contracts/src/QuenchEscrowV4.sol` | [job 0](fee-market.md), [jobs 1 and 2](jobs/v4-migration.md), [job 5](jobs/picohttpparser_chunked_v4_run3.md). Jobs 3 and 4 expired and were refunded |
| v3, quorum 2 (legacy) | [`0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd`](https://evm-testscan.dev.opentensor.ai/address/0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd) | `contracts/src/QuenchEscrow.sol` | job 0: [`jobs/dn_comp-q2.md`](jobs/dn_comp-q2.md), job 1: [`jobs/dns_parse.md`](jobs/dns_parse.md), job 2: [`jobs/ns_parse.md`](jobs/ns_parse.md), job 3: [Redis CRC16](jobs/redis_crc16.md) |
| v3, quorum 1 | [`0x62501B4843fA9Add2D9a3D96182CD10304B86522`](https://evm-testscan.dev.opentensor.ai/address/0x62501B4843fA9Add2D9a3D96182CD10304B86522) | `contracts/src/QuenchEscrow.sol` | job 3 on: [`jobs/fnmatch-v3.md`](jobs/fnmatch-v3.md) (v3's job 0) |
| v2 | [`0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA`](https://evm-testscan.dev.opentensor.ai/address/0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA) | `contracts/src/QuenchEscrowV2.sol` | jobs 0–2: [`escrow-run.md`](escrow-run.md), [`jobs/fnmatch.md`](jobs/fnmatch.md), [`jobs/dn_comp.md`](jobs/dn_comp.md) |

**V5.1** deployed at block 8711995 on December 21, 2026 in
[transaction 0x0ea0aa03…](https://evm-testscan.dev.opentensor.ai/tx/0x0ea0aa03040ec76388d71edc4dbce44de0f5c6f0bf65f487f149f4d03b5ec0c0).
Deployment cost 3,285,537 gas at 10 gwei, or 0.03285537 test TAO.
[Deployment metadata](v51-testnet.json) pins the creation hash, runtime, 2,100,000-rao floor
and 200,000-gas staking allowance. [Staking experiments](v51-staking.md) explain the choice.
This is a separate contract with EIP-712 version 5.1. V4 is still the general customer default.

**V5** deployed at block 8706972 on December 21, 2026 in
[transaction 0x4087cc1f…](https://evm-testscan.dev.opentensor.ai/tx/0x4087cc1f447c872aa17c8e05965cac7620ce4b45a874a0620eac1314d0fa5b55).
It used 3,164,064 gas at 10 gwei, or 0.03164064 test TAO. The deployed runtime matched
the constructor simulation. [Deployment metadata](v5-testnet.json) pins both the
creation and runtime digests. The Solidity contract comes from
`04a034e10b11d44528aaf06498f03a11958662fa`. V4 remains the customer default.

**V4** deployed at block 8657981 on December 14, 2026 in
[transaction 0x0ac136ca…](https://evm-testscan.dev.opentensor.ai/tx/0x0ac136ca020c79cb20a52a2b70e607904c1d88d2987a72178d150cccf21f6ec4).
The deployment used 3,890,628 gas at 10 gwei for a total of 0.03890628 test TAO.
Solidity sources are pinned at `eb5a6ed42e5ba5d1bd23f2441d74a443698a8e3b`, compiled
with solc 0.8.35 and optimization enabled for 200 runs. The runtime matched the
constructor simulation. [Deployment metadata](v4-testnet.json) records its Keccak-256
digest. Use `python scripts/v4_testnet.py verify` for a read-only check.
The existing v3 deployments remain available.

The deployed v3 source is pinned at commit `30d7c7a`. The current source exposes internal hooks for [v4](fee-market.md). All four quorum-2 v3 jobs used the owner-operated driver. The [separate voting path](independent-validation.md) has only been rehearsed locally.

All four contracts were deployed with netuid 692, a minimum bond of 0.01 τ and the same stake hotkey (`0x2e2f7ae2…472f7c68`) for the 10% buyback. v2 and the first v3 use quorum 1, because then only uid 0 had an EVM key linked. **v3 with quorum 2** was deployed on 2026-12-13 in [tx `0x49509559…c298c5`](https://evm-testscan.dev.opentensor.ai/tx/0x495095591e1db59dcbcb9b5c386a1857b674486450ce1423a4c950ac81c298c5) (block 8650372, 3,742,680 gas), the same source and runtime code as the first v3: of 16,992 bytes, exactly 2 differ, the two references to the `quorum` immutable (1 → 2). Before it, validator B's own EVM key was linked to its hotkey (uid 3, `associate-evm-key`, block 8650364), so both of NetUID 692's validators can vote, and each accept, reject or kill executes only on the second vote. Both validators belong to the subnet owner, so this exercises the multi-validator path; it is not independent consensus.

Its job 0 ([`jobs/dn_comp-q2.md`](jobs/dn_comp-q2.md), musl `dn_comp`) shows the quorum on chain. uid 1's accept took two transactions: in [`0x087852d2…`](https://evm-testscan.dev.opentensor.ai/tx/0x087852d2826a455fb70dde83fb8ed10aebf2505cbdbfd841325ea8abbe001b13) validator uid 0 attested (`Attested`, count 1) and the bond stayed `Bonded`; in [`0x3a9fef9b…`](https://evm-testscan.dev.opentensor.ai/tx/0x3a9fef9be579f5b4a809b50db43cdf2b115be0612ff031c3d3e36f7b72b95bc3) uid 3 attested (count 2) and the same transaction emitted `Accepted`. The kill of the staged backdoor took two votes the same way. `python -m quench check-cert docs/jobs/dn_comp-q2.json --anchor` holds. Its job 1 ([`jobs/dns_parse.md`](jobs/dns_parse.md), musl `dns_parse`) ran the same way on 2026-12-13 (13:55–14:14 UTC / 14:55–15:14 WAT): uid 1 survived 18 break rounds and the pre-payout audit (withdrawing 0.0370 τ), uid 4's staged backdoor was killed in round 1 by breaker uid 2 (withdrawing 0.0100 τ), 0.0030 τ was staked into NetUID 692, and `python -m quench check-cert docs/jobs/dns_parse.json --anchor` holds. Its job 2 ([`jobs/ns_parse.md`](jobs/ns_parse.md), musl `ns_parse` with `dn_skipname` and `dn_expand`) ran on 2026-12-13 (15:36–16:11 UTC / 16:36–17:11 WAT): uid 4 committed first (uid 1 timed out at 600 s on the initial pass) and was killed in round 1 by breaker uid 2; uid 1 then committed, bonded as bond 1 before the deadline, survived 21 break rounds and the pre-payout audit (withdrawing 0.0370 τ, breaker 0.0100 τ, 0.0030 τ staked), and `python -m quench check-cert docs/jobs/ns_parse.json --anchor` holds.

**v3** was deployed on 2026-12-13 in [tx `0x3c6b979a…5fb2a2266`](https://evm-testscan.dev.opentensor.ai/tx/0x3c6b979a915c32512882a0508e059b20262c60b8a3dbe5b152dcd275fb2a2266) (block 8648322, 3,742,680 gas). Its runtime code (16,992 bytes) matches `contracts/src/QuenchEscrow.sol` as of commit `a9fcd9d`, built with this repo's `foundry.toml`: 86 bytes differ from `forge inspect QuenchEscrow deployedBytecode`, and every one of them lies inside the 11 slots the compiler's `immutableReferences` reserves for the constructor's values (netuid ×5, minBond ×2, stakeHotkey ×2, quorum ×2), which are zeros in the build and filled in at deployment.

What v3 changes from v2:
- **Pull payments.** Payouts are credited to `claimable` and collected with `withdraw()`, so a payee that reverts can't block `close()` for everyone else.
- **Reentrancy guard** on `close()` and `withdraw()`; every state change happens before an external call.
- **Audit window.** `postJobWithAudit` adds blocks after the break window in which validators can run the pre-payout audit (`auditKill`) without racing breakers. An audit kill **burns** the bond (to `0x…dEaD`): paying a breaker would reward a self-kill coalition, and paying the customer would reward a customer who also runs a validator.
- **On-chain witness claims** (`submitWitness`, `attestKill`) let several validators attest the same claim id instead of splitting votes; a claim names its sender as the breaker, and validators attest the claim whose breaker won the off-chain commit-reveal. The single-transaction `kill` from v2 is still there.
- **Active-slot cap.** Rejected or killed bonds free their slot, so junk bonds can't fill a job (`MAX_BONDS` = 16 active, `MAX_TOTAL_BONDS` = 64).
- **Exact accounting.** The buyback is staked in whole rao, and the remainder of the fee split goes back to the customer, so no wei is stranded.
