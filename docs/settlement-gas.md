# Settlement costs with batched escrow

**Local result, December 14, 2026.** With one translator and the same two
coverage recipients, five functions settled in nine transactions instead of
55. Gas per function fell 87.0%. Single-function savings were 36.6%, below
the 70% target. The [v5 contract](../contracts/src/QuenchEscrowV5.sol) later deployed on
[testnet](escrow-deployments.md) for a separate DNS trial. V4 still handles testnet jobs.

## Results

The [fixed plan](settlement-benchmark.json) specified four sizes, three arms
and targets of 70% and 85% before the run. All values are receipt gas per
function, rounded for display. The baseline closes and withdraws each v4 job
separately. The accumulated arm withdraws once per recipient after all v4
jobs. Each v5 batch closes together and withdraws once per recipient.

| Functions | V4 immediate | V4 accumulated | V5 batch | V5 reduction vs immediate | V5 gas / fee at 10 gwei |
|---:|---:|---:|---:|---:|---:|
| 1 | 1,752,689 | 1,752,689 | 1,111,900 | 36.6% | 37.06% |
| 5 | 1,725,382 | 1,606,596 | 224,556 | 87.0% | 7.49% |
| 10 | 1,721,973 | 1,588,339 | 113,647 | 93.4% | 3.79% |
| 20 | 1,720,257 | 1,579,199 | 58,214 | 96.6% | 1.94% |

The fee column converts gas at the archived 10 gwei price and divides by
0.03 test TAO per function. It is a projection. The [live v4 jobs](jobs/v4-migration.md)
cost about 1.63 million gas each, versus 1.75 million for one local v4 job.
Use the local baseline for comparisons. The [testnet DNS pilot](jobs/dns_batch_v5.md) used 7,582,619 gas for three functions, with 88.8% spent on closure. Its fee and batch size differed.

[All 12 results with gas for every transaction](settlement-gas.json) include
deployment separately (3,890,244 gas for v4 and 3,163,680 for v5). The same
matrix reproduced byte for byte. Earlier harness attempts failed while
waiting for receipts and encoding nested signature tuples. Those runs
produced incomplete jobs. The final harness polls for receipts, encodes
the tuple array explicitly, and reports failed scenarios as errors.

## How to reproduce

Use the Quench Python environment and Foundry with forge-std and the Solidity
compiler cached. The recorded environment used solc 0.8.35, optimization enabled
for 200 runs, and Anvil 1.7.1. Start at the repository root.

```sh
(cd contracts && forge test --offline)
python -m pytest -q tests/test_settlement_costs.py
python scripts/settlement_gas.py > /tmp/quench-settlement.json
cmp docs/settlement-gas.json /tmp/quench-settlement.json
python scripts/settlement_gas.py --records docs/jobs/redis_multi_v4.json docs/jobs/dns_multi_v4.json
```

The [harness](../scripts/settlement_gas.py) launches fresh loopback Anvil
chains, uses local test accounts, and includes calldata and transaction
overhead. Setup, deployment and mining are excluded from the settlement
total. Every arm uses the same mock metagraph, UID lookup and staking
precompiles. The staking mock debits zero, so the successful translator
receives 80% plus the returned bond. Separate Foundry tests simulate the
10% debit. The timing rule guarantees a full break window after review in
v5. Block waits have no gas charge.

The common path uses distinct synthetic digests, a 0.01 bond per function,
one surviving translator, two validators, and the same two payees on every
function. It measures settlement only. Larger proof sets, more competing
translators, different coverage groups, individual closes and disputes can
raise costs. The primary matrix excludes off-chain verification and relay
operations outside the counted transactions.

A [separate two-function rehearsal](settlement-rehearsal.json) checked the
archived v4 Redis and DNS records offline, used their C, Rust, module and
coverage digests, and verified all six inclusion proofs against the local
contract. It used 1,114,496 gas total, nine transactions, and three withdrawals.
The historical evidence supplied fixture data. No new external operator
checked it and no live funds moved.

## Contract and client design

- Each batch commits to an ordered tree of 1–32 C digests. Each translator
  bonds every slot, commits to a salted Rust root and discloses it only
  after bonding ends. The customer pays one uniform fee per function.
  Each translator locks exactly the configured minimum per function.
- A relayer submits two EIP-712 signatures together. The domain binds the
  chain, contract and version. The ballot binds batch, bond, exact action
  and voter identity. Quorum still requires two distinct active permitted
  UIDs with matching associations and hotkeys. Signature order is canonical.
  No relayer is trusted to select a different payout or decision.
- A 32-bit mask selects functions. Review digests follow ascending bit order.
  Zero represents rejection. Accepted copies under a second bond receive
  refunds per function. Packed masks record consumed decisions and prevent
  replay. Kill decisions name a single function, witness, capacity and
  beneficiary. The zero beneficiary denotes an audit burn.
- Cover functions with the same sorted payee set in one vote. Each function
  can enter one coverage group. A failed covered bond cannot earn coverage
  even when another translation survives. Missing coverage returns the
  reserved amount to the customer. Rounding happens per function.
- Anyone can close disjoint subsets after the audit period. An unreviewed
  function gets its bond back, a failed function with no survivor gets a
  full customer fee refund, and other functions can still pay. A withdrawal
  collects the caller's total credit. The [client ledger](../quench/v5.py)
  reconciles the ordered stream of credits and withdrawals across jobs.
  Reconciliation requires complete history from a zero balance.

## Release boundary

The Python helpers build roots, inclusion paths, typed ballots, quorum
payloads and a credit ledger. The benchmark uses local Anvil signers.
The DNS pilot uses a separate [fixed-batch operator](../scripts/v5_dns.py),
a fresh random nonce, two local validator processes and a [V5 certificate verifier](../quench/v5_cert.py).
It is limited to the three published DNS sources. The general customer driver still uses V4. V5 uses quorum-approved direct kills, the
path exercised by the live v4 driver. It does not expose v3's separate
witness-claim queue.

## V5.1 testnet follow-up

The [repeat trial](jobs/dns_batch_v51.md) isolated staking from payouts. It used 1,112,791 gas for ten transactions including staking, down 85.3% from the V5 batch. The fee reserve supplied 0.0003 test TAO, and the operator supplied 0.0018 separately. See the [historical and local simulations](v51-staking.md) for the staking floor and limitations.

## Follow-up on the expensive V5 close

In [DNS batch 0](jobs/dns_batch_v5.md), the close accounted for 6,730,778 of 7,582,619 settlement gas. The staking debit was zero. Gas estimation returned 6,612,611 for a one-, two- or three-function close. The first gas guard stopped the call before broadcast. All three slots ultimately closed together, and the final escrow balance and all four outstanding credits were zero.

A local [regression experiment](../scripts/v5_staking_probe.py) gives the outer close 500,000 gas and substitutes a [staking test double](../contracts/experiments/BoundedStake.t.sol) that consumes its entire call allowance. Run `python scripts/v5_staking_probe.py` with the pinned Foundry project installed. The script works in a temporary directory and never sends a transaction.

| Source under test | Behavior under simulated failure | Regression checks |
|---|---|---:|
| Deployed V5 source | Close failed atomically, balances unchanged | 14/14 |
| Candidate with 200,000 gas reserved as the maximum for the staking call | Close succeeded and all three participants withdrew their credits | 14/14 |

The baseline test expects that failure. Both runs also exercise successful mock staking and conservation across 256 randomized inputs. This isolates a plausible failure mode. It does not establish the reason for the real precompile's behavior. The 200,000 limit is experimental and could prevent a valid stake that needs more gas. Measure the success path with realistic staking amounts before considering a new deployment. The deployed contract remains unchanged and V4 remains the default.
