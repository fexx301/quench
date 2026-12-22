# Results on 48 unseen functions

December 22, 2026. The [rules](README.md), translator and pool were locked and pushed before either run.

| | Rules, no model | Haiku 5.5, live miner settings | Either one |
|---|---:|---:|---:|
| Solved | 39 | 43 | **46** |
| Small, medium, large (16 each) | 13, 13, 13 | 15, 15, 13 | 15, 16, 15 |
| Solved by this one only | 3 | 7 | |
| Gave no usable answer | 9 | 2 | |
| **Gave a wrong answer** | 0 found | 3 | |
| Provider cost, failures included | $0 | $0.0882 | |
| Median time to translate | 0.06 s | 14 s | |
| Sandbox fuel relative to C, on the 36 both solved | 1.05 | 0.82 | |

**The two fail in different places.** The rules decline C they do not cover. Haiku attempts everything and is sometimes wrong. Its three wrong answers had passed its own fuzzing and were caught by a hidden test, the audit and the final fuzzing, one each.

Running the rules first and Haiku only on the nine functions they declined also solves 46. That would have cost $0.0291, a third of running Haiku on everything.

## What this does not show

- **It is not evidence for decentralization.** One operator running both programs gets the same 46. It shows that a different kind of translator adds coverage and cuts cost, which an open market can reward.
- **43 against 39 is not a reliable ranking.** Only ten functions separate them, split 7 to 3, which chance produces about a third of the time.
- **Solved means no difference was found.** In a separate check the grader caught 100 of 156 deliberately altered translations. We did not sort the rest into harmless changes and misses.
- **Readability is not scored.** The rules output keeps C's memory as one array and is hard to read, but counts the same as Haiku's. These results led to [quality pay](../quality.md).
- These are small, self-contained functions. Quench ran both translators.

Haiku ran once, with reasoning off, an 8,192 token limit and up to four attempts. It made 77 requests, and 32 of its 43 solutions came from the first. The cost is what the provider billed.

## A flaw in the locked translator

Its output is correct but not identical between runs. Helper functions can appear in a different order, so `rust_sha256` in `results-rules.jsonl` may not repeat. The outcomes do. The locked version stays as it is, and the fix belongs in the next one.

## Repeat it

```sh
python scripts/unseen_eval.py rules    # free, offline, about a minute
python scripts/unseen_eval.py haiku    # PAID, stops at $0.20
```

`results-rules.jsonl` and `results-haiku.jsonl` hold every outcome and failing input. The Haiku file also contains its Rust.
