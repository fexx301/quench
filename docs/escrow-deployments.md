# QuenchEscrow deployments (Bittensor EVM testnet, chain 945)

| Version | Address | Source | Used by |
|---|---|---|---|
| v3 (current) | [`0x62501B4843fA9Add2D9a3D96182CD10304B86522`](https://evm-testscan.dev.opentensor.ai/address/0x62501B4843fA9Add2D9a3D96182CD10304B86522) | `contracts/src/QuenchEscrow.sol` | job 3 on: [`jobs/fnmatch-v3.md`](jobs/fnmatch-v3.md) (v3's job 0) |
| v2 | [`0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA`](https://evm-testscan.dev.opentensor.ai/address/0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA) | `contracts/src/QuenchEscrowV2.sol` | jobs 0–2: [`escrow-run.md`](escrow-run.md), [`jobs/fnmatch.md`](jobs/fnmatch.md), [`jobs/dn_comp.md`](jobs/dn_comp.md) |

Both were deployed with netuid 692, a minimum bond of 0.01 τ, quorum 1 (of NetUID 692's two validators, only uid 0 has an EVM key linked to vote on escrow actions), and the same stake hotkey (`0x2e2f7ae2…472f7c68`) for the 10% buyback.

**v3** was deployed on 2026-12-13 in [tx `0x3c6b979a…5fb2a2266`](https://evm-testscan.dev.opentensor.ai/tx/0x3c6b979a915c32512882a0508e059b20262c60b8a3dbe5b152dcd275fb2a2266) (block 8648322, 3,742,680 gas). Its runtime code (16,992 bytes) matches `contracts/src/QuenchEscrow.sol` as of commit `a9fcd9d`, built with this repo's `foundry.toml`: 86 bytes differ from `forge inspect QuenchEscrow deployedBytecode`, and every one of them lies inside the 11 slots the compiler's `immutableReferences` reserves for the constructor's values (netuid ×5, minBond ×2, stakeHotkey ×2, quorum ×2), which are zeros in the build and filled in at deployment.

What v3 changes from v2:
- **Pull payments.** Payouts are credited to `claimable` and collected with `withdraw()`, so a payee that reverts can't block `close()` for everyone else.
- **Reentrancy guard** on `close()` and `withdraw()`; every state change happens before an external call.
- **Audit window.** `postJobWithAudit` adds blocks after the break window in which validators can run the pre-payout audit (`auditKill`) without racing breakers. An audit kill **burns** the bond (to `0x…dEaD`): paying a breaker would reward a self-kill coalition, and paying the customer would reward a customer who also runs a validator.
- **On-chain witness claims** (`submitWitness`, `attestKill`) let several validators attest the same claim id instead of splitting votes; a claim names its sender as the breaker, and validators attest the claim whose breaker won the off-chain commit-reveal. The single-transaction `kill` from v2 is still there.
- **Active-slot cap.** Rejected or killed bonds free their slot, so junk bonds can't fill a job (`MAX_BONDS` = 16 active, `MAX_TOTAL_BONDS` = 64).
- **Exact accounting.** The buyback is staked in whole rao, and the remainder of the fee split goes back to the customer, so no wei is stranded.
