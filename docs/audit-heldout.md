# Pre-payout audit against held-out backdoors

quench.round.audit with its live budgets (z3 rlimit 20,000,000 per solve, 3000 seeded fuzz runs, no clock), on the held-out sets of docs/breaker-tiers.md over 23 families.

| set | planted | broken by the audit | mean time |
|---|---|---|---|
| held-out set 1 | 115 | 115/115 | 0.02 s |
| held-out set 2 | 115 | 115/115 | 0.09 s |
| held-out set 3 (loops) | 138 | 138/138 | 0.08 s |

Correct references flagged: 0/23.
