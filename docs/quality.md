# Paying more for better Rust

Passing every check used to be nearly all that mattered. Then a [rule-based translator](../quench/rules.py) with no model solved [39 of 48 unseen functions](unseen-v1/RESULTS.md) at no cost, with output nobody would want to maintain. It would have earned a full share.

`quench/quality.py` scores a translation only after it has survived. It uses two counts and no judge's opinion.

| Part | Weight | Full marks |
|---|---:|---|
| Being correct | 0.4 | Always, once it survives |
| Speed | 0.3 | Uses no more sandbox fuel than the C on the hidden tests |
| Size | 0.3 | At most 1.5 times the C's source tokens, and since scoring version 3 also at most 4 KB plus 3 times the C's compiled code. The worse of the two counts |

Past those limits a part falls in proportion, so twice the C's fuel earns half the speed marks. A translation's price is an equal split of its round times its score. What poor code loses is burned on chain. Until scoring version 2 it was only left out of the scores, which are normalised, so in effect the other miners shared it ([mechanism](MECHANISM.md#what-changed-in-scoring-version-2)).

## What it does on real output

The two limits were chosen before looking at any measurements.

| | Compute against C, median | Tokens against C, median |
|---|---:|---:|
| Reference and archived Rust, 28 development functions | 0.7 | 1.1 |
| Rules translator, 27 of the same functions | 8.3 | 5.2 |

On the 48 unseen functions

| | Rules | Haiku |
|---|---:|---:|
| Solved | 39 | 43 |
| Median score where both solved | 0.71 | 1.00 |
| Lowest score where both solved | 0.51 | 0.87 |
| Slots earned under the old rule | 19.9 | 26.1 |
| Slots earned now, with 7.0 burned | 14.3 | 24.7 |

Haiku scored higher on all 36 functions both solved. The free translator still earns a living, which is right, because a correct answer has value.

## Ways to game it

| Attempt | Why it does not pay |
|---|---|
| Drop checks to save fuel | Wrong answers are what breakers are paid to find, and full marks need only match the C |
| Squeeze the code as short as possible | No extra marks below 1.5 times the C |
| Shorten names, strip comments | Both are free already |
| Hide a program in a string, number or long name | Those count by length |
| Submit copies | Identical compiled code still shares one slot |
| Make a rival look bad | Your pay does not depend on their score |
| Hide a bug until payday | A breaker is paid the same price at once, so hiding only adds risk |

## Limits

- **Size is not readability.** Short code can still be hard to follow. This separates mechanical output from ordinary Rust, not good style from bad.
- Fuel counts WebAssembly instructions with C carrying its undefined-behaviour checks. It is not native speed.
- The C's macros and harness count towards its tokens.
- Customer escrow jobs split fees equally in the contract. Quality pay covers subnet emissions only.
- Validators must switch in the same round, or their weights will disagree. Both testnet validators switched on December 22, 2026, and scored their first translations on December 23. Quench runs both.
