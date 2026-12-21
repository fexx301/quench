# When does a second translator earn its cost?

The second model added one working translation, for `inflate`. Trying Qwen first and switching to DeepSeek when necessary delivered all four accepted functions with 51 requests. Sending the same jobs to both models took 65. A centralized scheduler given the two parallel strategies matched the miner pair exactly.

The extra coverage is evidence of complementary implementations. The comparison provides no measured advantage from decentralization. Bittensor's role here is to let new suppliers enter and earn from verifiable work. Independent participation, latency under load and net operating costs remain open questions.

## What the comparison holds constant

This is a retrospective replay of the [December 20 trial](inference.md). The prior admission results were known when we wrote the [replay plan](allocation-v1.json). The first three families informed prompt revisions. We report the other 20 separately and keep all 23 in the [complete results](allocation-results.csv). Each family has one staged C input at seed 206012. No new provider calls were made.

Each strategy receives the same task set, maximum requests and spending allowance. Actual requests and charges vary. Neither hardware time nor network and settlement costs are matched. These estimates cover model inference only. We did not mix in the earlier Haiku run, which used different seeds.

Each model gets one initial attempt. Repair policies allow one follow-up only when the compiler or safety gate rejected the source. Serial fallback switches models if a reply is unavailable or still fails to compile. It stops at the first compiling candidate, even if that candidate later fails testing. No policy can consult hidden outcomes to choose what to buy.

The parallel policies reserve both calls together, then reserve the eligible repairs together. A wave that cannot fit is skipped intact. This is a scheduling choice. Real miners could make partial progress under a different policy. The centralized pair is an explicit parity control using the same two submissions, so a tie is required by construction.

## Primary result and budget sensitivity

The primary ceiling is $0.002916 per family with up to four requests. The two parallel policies could not reserve both requests together for any family under that strict ceiling. Qwen alone solved two. Here is the effect of allowing the same total budget to carry over between tasks.

| Strategy | Passed with fixed caps | Passed with shared pool | Pooled calls | Reported USD | Accounted USD |
|---|---:|---:|---:|---:|---:|
| Qwen, one attempt | 2 | 2 | 20 | 0.006225 | 0.020049 |
| DeepSeek, one attempt | 0 | 0 | 20 | 0.010201 | 0.010201 |
| Qwen with repair | 2 | 3 | 29 | 0.011667 | 0.025491 |
| DeepSeek with repair | 0 | 1 | 36 | 0.021137 | 0.021137 |
| Qwen then DeepSeek | 2 | 4 | 51 | 0.026129 | 0.039953 |
| DeepSeek then Qwen | 0 | 3 | 60 | 0.032473 | 0.039080 |
| Centralized pair | 0 | 4 | 65 | 0.032804 | 0.046628 |
| Miner pair | 0 | 4 | 65 | 0.032804 | 0.046628 |

Pooling was added as a sensitivity analysis after the fixed-cap results. It applies a shared $0.058320 budget across the 20 families in alphabetical order. No pooled strategy hit this limit. In the full sweep, per-family ceilings range from $0.002916 to $0.025 and request ceilings from one to four. All costs are in integer microdollars in the CSV. The reported column rounds each receipt up to a microdollar. The accounted column retains the original maximum reservation for unresolved HTTP 429 responses. An unresolved reservation is not a confirmed bill.

Qwen with repair cost $0.008497 per passing family under pooling. The Qwen-first fallback policy cost $0.009988 per pass and recovered one additional family at an incremental $0.014462. These figures describe this small workload. A single different result could reverse the ordering. Do not extrapolate to customer libraries or infer that an accepted translation is correct for all inputs.

## Verification

All four admitted sources passed their original 120 checks and 400 additional generated cases each. All 1,600 additional C executions were comparable. Among these there were 1,570 distinct input and capacity pairs new to their respective tasks after excluding duplicate cases and overlaps with admission.

| Family | Model | Attempt | New distinct pairs | Mismatches |
|---|---|---|---:|---:|
| csv_norm | Qwen | First | 400 | 0 |
| hexdump | Qwen | Repair | 385 | 0 |
| rle | Qwen | First | 388 | 0 |
| inflate | DeepSeek | Repair | 397 | 0 |

The [attempt file](allocation-attempts.jsonl) contains 74 requests, including eight rate limits. It retains each admitted source, plus hashes and verdicts for other recorded answers. The exporter regraded all 66 replies locally and matched the multiset of model, reservation and charge against the original ledger after excluding 12 pilot requests. The public replay trusts the recorded rejection and billing data. It recompiles and checks all admitted sources without a provider key.

From an installed checkout run

```sh
python scripts/allocation.py > /tmp/quench-allocation.csv
cmp docs/allocation-results.csv /tmp/quench-allocation.csv
```

The results include both cohorts and 384 strategy configurations. `blocked_families` counts tasks with at least one request group skipped because of a ceiling. `attempted` counts tasks with any request. A task may appear in both. The optional export script requires the original private cache and billing ledger. The replay does not.
