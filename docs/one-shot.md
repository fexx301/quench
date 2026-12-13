# One-shot LLM translations of real upstream C

Run on December 13, 2026 (`scripts/one_shot.py`). The question, written down before any call: do one-shot
LLM translations of real upstream C pass ordinary tests yet differ from the C?

Each model got one request: Quench's translation contract plus the C, at temperature 0, with no repair
loop. That is what a team gets by pasting the C into a model. Each reply then went through Quench's
checks: the safe-Rust gate, the unit tests (the job's customer examples; `inet_pton`: 16 typical
addresses), 400 hidden tests seeded from them, the symbolic tier (5 s) and native fuzzing (10 s) run
separately, and the validator's pre-payout audit. A divergence counts only where the C is defined.

The C: musl v1.2.5 `fnmatch` and `dn_comp` (customer jobs 1 and 2, with their glue) and `inet_pton`
(the task family's unstaged C).

| C | model | gate | unit tests pass | hidden tests pass | symbolic | fuzzing | audit |
|---|---|---|---|---|---|---|---|
| fnmatch | anthropic/claude-haiku-5.5 | compiles, safe | 47/47 | 400/400 | nothing | nothing | nothing |
| fnmatch | deepseek/deepseek-v4.1-flash-1017 | compiles, safe | 47/47 | 400/400 | nothing | nothing | nothing |
| fnmatch | qwen/qwen4-35b-a3b | compiles, safe | 47/47 | 400/400 | nothing | nothing | nothing |
| fnmatch | mistralai/mistral-large-4-0 | no reply (RuntimeError) | – | – | – | – | – |
| fnmatch | z-ai/glm-5.3-flashx | no reply (RuntimeError) | – | – | – | – | – |
| fnmatch | x-ai/grok-4.7 | no reply (TimeoutError) | – | – | – | – | – |
| dn_comp | anthropic/claude-haiku-5.5 | compiles, safe | 57/57 | 400/400 | nothing | nothing | nothing |
| dn_comp | deepseek/deepseek-v4.1-flash-1017 | compiles, safe | 57/57 | 400/400 | nothing | nothing | nothing |
| dn_comp | qwen/qwen4-35b-a3b | no reply (RuntimeError) | – | – | – | – | – |
| dn_comp | mistralai/mistral-large-4-0 | no reply (RuntimeError) | – | – | – | – | – |
| dn_comp | z-ai/glm-5.3-flashx | no reply (RuntimeError) | – | – | – | – | – |
| dn_comp | x-ai/grok-4.7 | compiles, safe | 57/57 | 400/400 | nothing | nothing | nothing |
| inet_pton | anthropic/claude-haiku-5.5 | compiles, safe | 16/16 | 400/400 | nothing | nothing | nothing |
| inet_pton | deepseek/deepseek-v4.1-flash-1017 | compiles, safe | 16/16 | 400/400 | nothing | nothing | nothing |
| inet_pton | qwen/qwen4-35b-a3b | compiles, safe | 16/16 | 400/400 | nothing | nothing | nothing |
| inet_pton | mistralai/mistral-large-4-0 | no reply (RuntimeError) | – | – | – | – | – |
| inet_pton | z-ai/glm-5.3-flashx | no reply (RuntimeError) | – | – | – | – | – |
| inet_pton | x-ai/grok-4.7 | compiles, safe | 16/16 | 400/400 | nothing | nothing | nothing |

**Result: 0 of 10 translations were caught.** The pass condition set before the run was at least one
translation that passes the gate and every unit test, yet is caught by the hidden tests, a breaker or
the audit. It was not met. All 10 replies, from four models, matched the C on every test and survived
both breakers and the audit.

**8 of 18 calls returned no translation.** The first run lost 11 calls, most likely because the
account's credit was too low for 18 requests at once. The rerun, after a top-up and with each reply
capped at 16,000 tokens, got 3 more:
* 7 came back empty (GLM and Mistral on all three functions, Qwen on `dn_comp`). These models
  reason before they answer, and the reasoning counts against the cap. A probe of GLM on `fnmatch`
  stopped at the cap with 15,987 of 16,000 tokens spent reasoning and no answer written.
* Grok gave no reply within 15 minutes on `fnmatch`.

A larger cap would let the reasoning models finish, at a higher cost. That wasn't run.

**What it means for Quench.** On these three real functions, the models that answered translated
correctly in one shot, so the README no longer says one-shot rewrites usually break. The case for
Quench is the evidence, not a high error rate:
* A translation that is right and one that is wrong look the same until someone searches for the
  difference.
* Honest misses are rare but real: Claude Haiku 5.5's first answers were wrong 3 times in 96 across
  our task families, none of them among the 12 on upstream musl and SipHash code ([difficulty.md](difficulty.md),
  [difficulty-whole-programs.md](difficulty-whole-programs.md),
  [difficulty-whole-programs-2.md](difficulty-whole-programs-2.md),
  [difficulty-real-world.md](difficulty-real-world.md)).
* A planted backdoor passes the same tests: the live staged backdoor translator passed a round's 120
  hidden tests 91 times out of 91 and was broken in the window every time ([PITCH.md](PITCH.md)).

**Rerun:** replies are recorded in `recordings/llm`. With `QUENCH_LLM_KEY` set and `QUENCH_LLM_REPLAY`
unset, `python scripts/one_shot.py` reuses the recorded replies and requests only the missing ones.
In replay mode, a model with no recording of its own falls back to the translator's old recording,
which would put Haiku's answers under other models' names.
