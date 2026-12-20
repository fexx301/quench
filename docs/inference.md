# Metered translation on OpenRouter

Quench can meter text requests from multiple local translator processes. Point all of them at the same durable SQLite database on a local disk. The service user needs write permission on its parent directory. Keep the database out of Git and out of deployment syncs. Moving to a new file resets accounting.

For example, set all three variables in a shared translator service environment. These are illustrative spending limits in USD.

```sh
export QUENCH_LLM_LEDGER=/var/lib/quench/inference.sqlite
export QUENCH_LLM_DAILY_USD=0.10
export QUENCH_LLM_TOTAL_USD=2.00
```

With no settings the original unmetered behavior applies. Partial settings stop network calls. A cache hit needs no reservation. Co-located translators sharing a recording directory lock and recheck the same prompt before sending. The lock is released on process exit.

For a cache miss, each worker reserves a conservative estimate before making one request. This mode disables automatic HTTP retries and provider fallback. A compiler repair is a new request. The ledger uses UTC days and rounds charges up to the next microdollar. Daily limits reset at midnight and the total persists. A timeout, crash or missing cost keeps the full reservation. Costs over the estimate suspend new requests pending review. The guard cannot stop unrelated keys or other hosts. Use provider-side limits as a second control.

The estimate uses serialized text length plus template overhead, an output ceiling (8192 tokens by default) and [OpenRouter provider price filters](https://openrouter.ai/docs/guides/routing/provider-selection). These filters constrain unit prices. The final bill comes from the provider. Check route availability before switching models.

Inspect spend without reading prompts or keys. Run from the environment configured above.

```sh
python scripts/inference_status.py "$QUENCH_LLM_LEDGER"
```

## Matched model trial

The trial uses public tasks at seed 206012. It sends no hidden inputs. First run the following offline to check the selected families. Missing recordings are explicit outcomes.

```sh
python scripts/model_trial.py --directory .cache/model-trial --direct --hints --count 23
```

Adding `--paid` sends requests with QUENCH_LLM_KEY and records the replies without compiling them. The trial uses its own $0.25 lifetime and daily ledger per trial directory. Reuse the same directory for the whole experiment. Run the same command without `--paid` in the local test environment to grade replies and prepare public compiler feedback. Adding `--repair` to each of those two steps requests and evaluates one repair for rejected source. Missing responses and semantic failures are excluded from compiler repair. Preserve the first network run's output separately, since cached lookups do not measure network latency.

`--direct` asks the provider to disable reasoning. `--hints` appends Rust typing and casting reminders. The corresponding translator options are `QUENCH_LLM_DIRECT=1` and `QUENCH_LLM_RUST_HINTS=1`. Each option changes the cache identity. Neither is enabled in the default miner.

## December 20 model comparison

The [per-family results](model-trial.csv) cover 23 generated task families with the live staged transformation. Each model received the same C source per family, at temperature zero with a maximum of 8192 output tokens. We requested reasoning disabled and included the Rust typing reminders. We used the safe Rust gate and the round evaluator's 120 generated cases with salt `quench-priced-trial-v1`. A pass here measures admission to the break window. No break window or settlement ran in this experiment.

| Model | Replies | Passed first attempt | Compiler or safety rejections | Semantic mismatch | Passed after at most one compiler repair |
|---|---:|---:|---:|---:|---:|
| qwen/qwen4-35b-a3b | 16/23 | 2/23 | 10 | 4 | 3/23 |
| deepseek/deepseek-v4-flash-0731 | 23/23 | 0/23 | 18 | 5 | 1/23 |

Qwen returned HTTP 429 on seven initial requests and one repair. Its successful cases were csv_norm, rle and, after repair, hexdump. DeepSeek passed inflate after repair. The union reached four families. The experiment gave each gate rejection one repair using filtered public diagnostic lines. It never supplied hidden cases to the model. An absent reply or a semantic mismatch ended that attempt. The production translator can use more attempts and different feedback.

The first three families (crc32, inet_pton, json_min) informed prompt development. In a preliminary sample with default reasoning settings, two calls returned HTTP 429 and four returned no usable text. With reasoning disabled, five replies arrived and all five failed compilation. After adding typing reminders, neither model passed any of those three families. Across the remaining 20, Qwen passed three and DeepSeek passed one with repairs included. This is an exploratory test with one seed, two workers and a fixed price filter. Provider availability and ordering can affect results.

The 23-family comparison including repairs incurred $0.012713 in reported Qwen charges and $0.024159 for DeepSeek, rounded up per request to microdollars. Qwen's total with unresolved reservations was $0.032555. Initial successful HTTP replies had median latency of 7.69 s for Qwen and 6.80 s for DeepSeek. Failed calls are absent from latency medians and included in task denominators.

For local context, the first available archived Haiku 5.5 reply per family in ascending block order passed 21 of 23 when regraded with the same salt. Those replies used different task seeds and the original prompt. This sample selects recorded responses, so it cannot measure service availability or support a matched cost comparison. The local caches are outside this report. The CSV captures observed outcomes and a fresh paid run may differ.

Keep the existing translator while testing cheaper options. A low token price alone did not predict a usable translation on this workload.

## Lower first-pass effort for Haiku

Set `QUENCH_HAIKU_LOW_FIRST=1` to request low effort on the first two-message translation prompt for Claude Haiku 5.5 on OpenRouter. Subsequent repairs keep the provider default. Direct mode takes precedence. A separate cache identity prevents a default-effort recording from satisfying a low-effort request. Existing daily and total limits apply to both paths.

[OpenRouter's reasoning controls](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens) let the model spend less of its output window on reasoning. Actual cost depends on the provider and the number of repairs. Compare total charges per accepted translation, failure rate and completion lengths before adopting the setting. New recordings include finish reason and any reported reasoning token count. No reasoning text is stored.
