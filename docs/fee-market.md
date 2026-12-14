# Can breakers earn when translations are correct?

[V4](../contracts/src/QuenchEscrowV4.sol) is deployed alongside v3 on
[Bittensor EVM testnet](escrow-deployments.md). V4 is the default for new customer jobs. The legacy mailbox remains on v3.

## Live coverage payment

[Redis CRC16 job 0](jobs/redis_crc16_v4.md) settled on testnet. UID 2 withdrew
0.006 test TAO from the job fee after reproducing a byte-order error in the
separate control. The paid translation survived. This establishes that the
payment path works. One owner operated all accounts and supplied the job.
The cost scenarios below remain simulations.

## Testnet eligibility

On December 14, 2026 the revised V4 contract passed a read-only simulation
against the Bittensor testnet precompiles at block **8657839** (chain 945,
subnet 692). The two miner associations are live.

| Role | UID | Association block | Result |
|---|---:|---:|---|
| Translator | 1 | 8657822 | Protocol 1, eligible |
| Breaker | 2 | 8657825 | Protocol 2, eligible |
| Validator A | 0 | 8616231 | Active permit |
| Validator B | 3 | 8650364 | Active permit |

From an installed checkout with Foundry and the Solidity compiler cached,
run `python scripts/v4_eligibility.py` for a fresh check. To replay the
snapshot use `python scripts/v4_eligibility.py --block 8657839` with an RPC
that retains that block. The [script](../scripts/v4_eligibility.py) reads
the payout and voter addresses from the Redis job receipts. It uses
`eth_call` to run the [compiled probe](../contracts/test/V4EligibilityProbe.sol)
without a wallet or a persistent deployment. It checks the four distinct UIDs,
rejects swapped miner roles and confirms neither miner can vote.

### Why eligibility changed

The first preflight at block 8657732 found all six miners inactive, including
UIDs 1 and 2 with unused validator permits. Both miner addresses were unlinked.
Bittensor's [activity cutoff](https://www.bittensor.com/docs/hyperparameters/activity-cutoff)
measures validator weight updates. It cannot tell whether a miner is serving.
Quench now checks the [registered axon and UID association](https://www.bittensor.com/docs/guides/evm/read-chain-state)
for miners. A payout address needs exactly one UID, a nonzero hotkey, a
published endpoint and the correct protocol. An active permitted validator
cannot mine. A dormant permit alone does not disqualify a miner.

For each job the contract pins the address, UID, association block, hotkey and
role at first participation. Reusing a UID or address in another role fails.
A published endpoint alone cannot prove work or independent ownership.
Validators must still check signed responses, commitment matches and replayable
evidence before voting. Each participating miner needs its own association.
The v3 driver that shares payout accounts across several miners must not be
used for a multi-miner v4 job. Recheck the mappings before any funded trial.

## V4 settlement

Use a funded job with a nonzero audit window and at least two validators.
Before the deadline each eligible UID can bond once. The commitment binds chain,
contract, job, translator, source SHA-256 and a fresh 32-byte nonce. Use
`quench.coverage.bond_commitment`. The next 32 blocks allow disclosure of the
hash and nonce. Supply the matching source to validators separately. The next
32 blocks allow review. These durations are experimental. Validators must agree
on the compiled WASM digest via `acceptModule`. The first module to reach quorum
opens a window. Copies receive bond refunds. Unreviewed bonds expire after review.
The old two-argument accept entry point is disabled in v4.

The coverage vote binds the evidence, job, bond, sorted addresses and associated
UIDs. One to 32 distinct eligible breaker UIDs qualify. Customer and translator
addresses and their associated UIDs are excluded. [The job slate builder](../quench/coverage.py)
rechecks recorded canary results against the job C. Operators still have to
authenticate the common log, winner ordering and UID snapshot. Multiple UIDs
may share an owner. The [v4 trial driver](../scripts/v4_testnet.py) coordinates two accounts under one operator. The [general driver](../scripts/v4_live.py) uses separate signer processes under common ownership. [Two further trials](jobs/v4-migration.md) paid two breakers each.

A surviving job reserves 20% for coverage. The staking debit is measured from
the escrow balance, capped at the whole-rao portion of 10%. Surviving modules
split the rest. Dust, missing quorum and coverage tied to a subsequently killed
bond return to the customer. If no bond survives the full fee returns.

Run `(cd contracts && forge test)` and `python -m pytest -q tests/test_observer.py`.
The local Anvil v4 case uses two voting accounts on one host, the archived dns_parse
survivor, and a recorded staged submission as the decoy. The breaker withdrew
0.006 from a 0.03 fee without a kill on the paid translation. The translator
withdrew 0.034 including its 0.01 bond because the mock staking call debited zero.
The final escrow balance was zero. Foundry separately tests a 10% debit and
256 randomized fee amounts. The initial unoptimized deployment failed on Anvil.
The optimized build passed with standard code size enforcement.

## Monthly simulation with correct translations

Run `python scripts/coverage_stress.py`. These are illustrative assumptions.
Each scenario covers 100 months with seeds 1214–1313, 25 breakers, a $5 fee,
$7.09 monthly hosting, 90% availability per round, $0.0033 per online breaker
per round and an 80% chance of one uniformly chosen online winner. Distinct
winners split the pool if quorum succeeds. There are no kills or subsidies.
Gas, correlated outages and differences in operator skill are omitted.

| Jobs | Quorum probability | Rounds | Mean net | Median net | Profitable breaker-months | Pools refunded |
|---:|---:|---:|---:|---:|---:|---:|
| 50 | 90% | 3 | $-5.76 | $-5.86 | 0.0% | 11.3% |
| 178 | 90% | 3 | $-2.33 | $-2.46 | 8.7% | 10.9% |
| 300 | 90% | 3 | $0.94 | $0.85 | 64.7% | 10.8% |
| 500 | 90% | 3 | $6.28 | $6.14 | 99.2% | 10.9% |
| 300 | 50% | 3 | $-3.81 | $-3.94 | 2.2% | 50.4% |
| 300 | 90% | 1 | $0.69 | $0.99 | 61.4% | 27.7% |
| 300 | 90% | 6 | $-1.60 | $-1.60 | 13.9% | 9.7% |


At 178 jobs the average operator loses $2.33. At 300 jobs with three rounds
and 90% quorum the mean turns positive, yet 35.3% of breaker-months still
fail to turn a profit. The simpler expectation model below charges one search
per job across the pool and assumes coverage whenever quorum succeeds.

## Stress test

Run `python scripts/fee_market.py`. Values below are expected dollars per operator
per month and expected missed faults per month. Floors are monthly job counts to cover
each group's costs on average. They do not guarantee every operator a profit.

| Scenario | Translator net | Active breaker net | Missed faults | Translator floor | Breaker floor |
|---|---:|---:|---:|---:|---:|
| 10 miners | $61.20 | $13.64 | 0.00 | 11 | 35 |
| 50 miners | $6.57 | $-2.94 | 0.00 | 52 | 171 |
| 200 miners | $-3.68 | $-6.05 | 0.00 | 208 | 684 |
| 10 jobs, subsidy $8 | $2.28 | $1.32 | 0.00 | 0 | 0 |
| 10 jobs, subsidy $4 | $-1.72 | $-2.68 | 0.00 | 23 | 75 |
| 10 jobs, subsidy $0 | $-5.72 | $-6.68 | 0.00 | 52 | 171 |
| Perfect translators, 0% coverage fee | $10.91 | $-7.10 | 0.00 | 40 | none |
| Perfect translators, 20% coverage fee | $6.91 | $-3.10 | 0.00 | 51 | 178 |
| Half the breakers offline | $6.57 | $1.55 | 0.00 | 52 | 83 |
| All breakers offline | $6.91 | — | 1.00 | 51 | none |
| Coverage vote split | $6.57 | $-6.90 | 0.00 | 52 | 3796 |
| 10% wrong, half of faults hidden | $5.21 | $-2.30 | 5.00 | 58 | 149 |
| 10% wrong, every fault hidden | $6.91 | $-3.10 | 10.00 | 51 | 178 |

Baseline assumptions are 100 jobs monthly, a $5 fee, a $5 bond, 50 miners split evenly by
role, one translation per job, 1% faulty submissions, all faults reported, no subsidy,
successful staking and coverage quorum. Net subtracts $7.09 monthly per operator and pools
$0.0033 search and $0.0005 translation cost per job across the corresponding active group.
The subsidy is hypothetical monthly income per active operator. Gas, labour, stake volatility
and validator expense are excluded. The earlier aggregate server estimate in ECONOMICS
ignores role imbalance and is a lower bound.

A reported fault in this model leaves no survivor, transfers the bond and refunds the fee.
For the collusion cases, assume the specified fraction of bad translations evades both
reporting and the audit. The table shows the cost of that assumption. A cooperating
translator and breaker together keep the fee less staking when undetected, while a
self-reported kill just recycles their bond. An outsider's kill forfeits the bond.
With a $5 bond and $4.50 net fee their expected gain from hiding is
`4.50 × (1 − p) − 5 × p` before costs, where p is the chance of an outside kill during
the window. That falls below zero above 47.4%, or 3.16% per independent round over
20 rounds. Correlated searches weaken this protection. Perfect translators still leave
breakers below server cost until 178 jobs/month at 50 miners. Zero activity would
require a separate liveness rule to prevent unwatched settlements.
