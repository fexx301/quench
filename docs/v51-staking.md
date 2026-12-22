# V5.1 staking and settlement

V5.1 separates the last step of settlement from staking. The original [V5 DNS run](jobs/dns_batch_v5.md) spent 6,730,778 gas closing a three-function batch. It recorded no staking debit. The [V5 contract](../contracts/src/QuenchEscrowV5.sol) is preserved so its bytecode and receipts can still be checked.

[The funded comparison](jobs/dns_batch_v51.md) used 1,112,791 settlement gas for V5.1, including the staking transaction, against 7,582,619 for the original V5 batch. The contract reserved 0.0003 test TAO and the operator explicitly added 0.0018. The resulting stake was 0.0021. The operator contribution was separate from the migration fee.

## Historical observations

The [read-only probe](../contracts/test/V5StakeProbe.sol) simulated a funded call to staking precompile 0x805 for the same hotkey and subnet 692, from a temporary constructor. The first pinned block is the state immediately before V5 closed. At both testnet blocks 8708853 and 8708923 the [measurements](v51-staking.jsonl) agreed.

| Amount in rao | Gas allowance | Observed debit in rao | Inner gas including call overhead |
|---:|---:|---:|---:|
| 300,000 | 200,000 | 0 | 200,429 |
| 300,000 | 600,000 | 0 | 600,429 |
| 1,500,000 through 2,000,000 at the sampled points | 200,000 | 0 | 200,429 |
| 2,100,000 | 200,000 | 2,100,000 | 78,999 |
| 2,400,000 | 200,000 | 2,400,000 | 78,999 |
| 2,700,000 | 200,000 | 2,700,000 | 78,999 |
| 3,000,000 | 200,000 | 3,000,000 | 78,999 |

V5 attempted 300,000 rao. Increasing the gas allowance tripled the cost of the unsuccessful simulation. The experiment narrows the explanation for the original receipt to a plausible amount-dependent failure. It does not identify the runtime error or a universal chain minimum. [Bittensor's chain error reference](https://www.bittensor.com/docs/errors/chain) describes amount thresholds after fees and slippage. The 2.1 million rao floor is the smallest successful sampled amount, not an assertion about future chain parameters.

## Contract rules

The [V5.1 contract](../contracts/src/QuenchEscrowV51.sol) has its own address and EIP-712 version 5.1. The V5 domain remains version 5. Each accepted function sets aside the whole-rao portion of 10% of its fee. The per-function calculation makes the reserve independent of how a batch is split at close. Failed slots do not contribute. The existing coverage rules still allocate 20% to qualifying breakers or return the unearned portion to the customer.

- Closing credits withdrawals and increments `pendingStakeWei`. It makes no staking call. The `BatchClosed` event reports the reserve, even if nobody has staked it yet.
- Anyone may call `flushStake()` to send the reserve to the immutable hotkey and subnet. The caller pays gas. If the reserve is below the deployment floor, the call also needs the exact shortfall. A zero reserve never accepts a donation.
- The precompile receives at most 200,000 gas. A revert, missing debit or partial debit reverts the flush and leaves the reserve available. A successful `StakeFlushed` event separates the fee contribution, optional top-up and measured debit. Pending stake and withdrawable balances are different liabilities.
- A failed flush cannot undo an earlier close or prevent miners withdrawing. A caller who submits a failed transaction can still spend gas. There is no automated keeper or bounty. If the threshold rises or nobody flushes, stake can remain pending. Check current conditions before using it.

## Rehearsal and measurement boundaries

The [local rehearsal](v51-local.json) repeated the same three-function workload seven times on disposable Anvil. All 21 function settlements paid the expected shares and the reserve accumulated to 0.0021 test TAO without top-ups. The 63 local transactions used 7,589,222 gas in this run, excluding deployment and staking. Signatures and random commitments can change calldata cost slightly.

A separate [historical simulation](v51-historical.jsonl) seeded six prior reserves in a [test fixture](../contracts/test/V51SettlementProbe.sol), closed the seventh batch, and called the candidate's real flush method. The testnet precompile debited all 0.0021 test TAO. The queue reached zero. The 89,593 and 82,837 inner gas observations exclude transaction overhead and use a synthetic, warm fixture. Do not add those numbers to the Anvil measurements or describe them as live receipts.

## Reproduce

Run from an installed checkout with Foundry. The first two commands are local. The last three only perform public RPC reads against testnet 945 and require historical state.

```sh
(cd contracts && forge test --offline)
python scripts/v51_rehearse.py
python scripts/v5_stake_read.py --block 8708853
python scripts/v5_stake_read.py --block 8708923
python scripts/v5_stake_read.py --block 8708853 --settlement
```

These commands require no signing keys, native transfers, or model calls. The first set of unit tests exercises failure and retry, underfunding, excess top-ups, rollback, multiple closers, split masks and conservation of fees and bonds. The separate testnet comparison includes the actual operator top-up in its accounting.
