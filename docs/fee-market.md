# Can breakers earn when translations are correct?

[QuenchEscrowV4](../contracts/src/QuenchEscrowV4.sol) is a local Foundry experiment.
The public subnet still uses v3. The v3 source before adding the internal split hook is at
commit `30d7c7a`. Its fee logic still reserves zero for coverage.

V4 reserves 20% of a successfully settled fee for canary winners. A successful stake
uses another 10%, leaving 70% for surviving translators. Kill bounties still come from
the broken bond. If no translation survives the entire fee returns to the customer.
After the break window and before the audit window ends, two or more permitted validators
must agree on the same job, bond, evidence digest and sorted list. A validator can vote once
per job. The contract credits at most 32 distinct nonzero addresses, excluding the customer.
Rounding dust and a coverage pool without quorum go back to the customer.

[The slate builder](../quench/coverage.py) replays each recorded winning canary input
in the selected block range and deduplicates by payout address. Validators must share an
authenticated source log and a verified registration snapshot. The contract trusts their
quorum on eligibility. This is not Sybil-proof. A party controlling multiple payees could
capture more of the pool. A short job can miss every canary, and different validator logs
can split the vote. A production rollout needs job-specific canaries, identity binding and
agreement on a common evidence log. No fee vote or deployment was made on testnet.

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
