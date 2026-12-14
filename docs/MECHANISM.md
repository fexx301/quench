# Quench mechanism

Quench is a two-sided market. **Translators** turn C into safe Rust. **Breakers** find inputs where
that Rust and the C disagree. The validator never judges code quality or asks a model for an
opinion. Every decision is a byte-for-byte comparison of two WebAssembly runs, so any validator
re-running the same round gets the same scores.

## One round

| Step | What happens | Code |
|---|---|---|
| 1. Task | `sha256(secret ‖ block hash)` picks the family and a 64-bit seed. The validator committed to the secret in the previous round's record and reveals it in this one, so miners can't foresee the task and the validator couldn't choose it. The seed sets the family constants and generates an output stage wrapped around the family program. Translators receive only the C. | `tasks.pick_task`, `tasks.make_task`, `gen.stage` |
| 2. Commit | Each translator returns `sha256(task_id ‖ hotkey ‖ rust)`, then reveals. A reveal that doesn't match the commit scores nothing. | `/commit`, `/reveal`, `protocol.commitment` |
| 3. Gate | `rustc -F unsafe_code` (`UNSAFE_RUST_REJECTED`), compile errors (`COMPILE_FAILED`). | `judge.admit_translation` |
| 4. Hidden tests | 120 inputs seeded by a block hash that didn't exist when translators committed. One mismatch: `SEMANTIC_DIVERGENCE_CAUGHT`. | `round.evaluate_translations` |
| 5. Break window | One representative per compiled WASM digest joins the pending pool for **W = 20 rounds**. Breakers receive blinded targets in budgeted slices and a common canary. UIDs with pending submissions cannot participate as breakers. | `round.blind`, `round.canary` |
| 6. Witnesses | A witness is an input. It counts only if the C side runs it without undefined behaviour (UBSan trap: `C_UB_OUT_OF_DOMAIN`, counted against the breaker) and the outputs differ. | `round.judge_witnesses` |
| 7. Settle | A kill inside the window pays the breaker and voids the translator's pending reward. A survivor that reaches W unbroken pays its translator. A round counts toward the window only if some breaker found that round's canary: that proves breakers were working, so knocking them offline or running only lazy ones can't run out a backdoor's window. | `round.settle(live=…)` |
| 8. Weights | Per-round scores feed an EMA. Weights are set with the subnet's commit-reveal (drand timelock). | `chain.set_weights` |

The new signed HTTP protocol includes a fresh nonce in every request. Responses
bind the caller, path and exact request body. Upgrade miners and validators together.
A lottery seeded after commitments selects a representative per digest within each task.
All reveals and the representative mapping are recorded. A recycled UID loses pending
entries tied to its previous hotkey. C fuel exhaustion earns neither a kill nor a penalty.

Each round is written to `rounds/<block>.json` with the hash of the previous record, so the log is
tamper-evident. Validator A anchors the first completed round after startup, then every
sixth round (roughly 90 minutes). Validator B runs on its own 15-minute clock offset by
450 seconds and does not publish a second anchor stream. `python -m quench replay` checks
a public round against validator A's signed digest before compiling its submissions.

## Payouts

Per round, the translator share (0.6) splits across translations maturing that round, and the
breaker share (0.4) splits by kills. A real kill counts 1.0 and a canary kill 0.25.

* **One slot per distinct translation.** Maturing entries whose compiled WASM is identical (copies
  under several uids) share one slot instead of each taking a full one.
* **Faster code earns more.** When two or more distinct translations mature together, 80% of the
  share is split equally and 20% in proportion to inverse mean fuel (wasmtime's instruction count)
  on the round's hidden tests. The tests are seeded by a block after commits closed, so fuel can't be
  tuned in advance, and code that drops a check to save fuel is what breakers are paid to break. With
  n distinct translations maturing together, the fastest gets at most 0.8 + 0.2n times an equal split:
  1.2× for n = 2, which makes a kill worth 0.56 of its pay instead of 0.67. The hiding simulation below
  has that row (n = 2; more translations maturing in the same round is rarer and raises the cap).
* **Junk witnesses cost.** Each junk witness takes 0.1 off that breaker's kill tally, floored at 0:
  committed but never revealed, bad hex, over 4096 bytes, a cap outside 0–4096, an input on which the
  C is undefined, or a target the round doesn't have.

These three rules and the witness order below apply from the first round scored on the code that
introduced them (each round record's `code` field names the commit that scored it); earlier anchored
rounds split equally with no penalty.
`quench verify` replays translation verdicts and kills, which these rules don't change.

**Canary.** A fresh mutant per round, built from a real survivor where one exists (otherwise from the
reference), preferring mutants that pass the hidden tests. Breakers can't pick it out by name or by
order. It gives breakers a floor income when real bugs are rare, which keeps them working. That
matters because the mechanism's security depends on active outside breakers (see the residual below).

**Same-round ties.** All breakers answer the same request. The shortest witness for a target is
judged first (a minimal input is the clearest proof), and equal lengths go by a salt-derived lottery,
not uid order.

## Why the obvious attacks don't pay

| Attack | Defence | Evidence |
|---|---|---|
| Copy another translator's answer | Commit before anyone reveals; constants change every round | `test_commitment_binds_payload_hotkey_task` |
| Look up the answer: rebuild the reference from this public repo | Every task ends in a stage generated from a seed that is revealed after the round (64 bits, too many to search). The family's reference with the exact visible constants fails the hidden tests, and so does one built from a guessed seed | attack lab (`lookup:` rows), `test_seed_commitments_are_checked` |
| Translator games the visible tests | Hidden tests are seeded after the commit | `evaluate_translations(hidden_salt=…)` |
| Breaker submits UB inputs as "bugs" | UBSan traps on the C side make them out of domain, and they count against the breaker | `test_round_scores_reference_and_canary` |
| Breaker farms the canary by name | Opaque ids, hash order, fresh mutant per round | `test_canary_is_fresh_breakable_and_blinded` |
| **Hide a bug in your own translation, collect, then reveal** | Translators are paid only after W unbroken rounds; a kill inside the window voids that pay | `test_hiding_a_found_bug_forfeits_it`, `test_break_window_pays_survivors_late_and_killers_instead` |
| **Own a translator and a breaker, hide the bug for the whole window** | Pre-payout audit: before a survivor pays, the validator runs the symbolic tier and a salt-seeded fuzz on it itself (count budgets, no clock, so every replay agrees). A kill pays nobody and still counts in the maturity split; `quench verify` replays it | `test_audit_breaks_a_due_backdoor_and_its_share_goes_to_no_one`, `test_verify_replays_audit_kills`, `scripts/determinism.py` |
| Hold a witness as insurance and reveal only if an outsider strikes | Witnesses count only when revealed in a round, and all breakers reveal at once, so there's no separate commit to hold | pull protocol, `validator.run_round` |
| Weight-copying validator | Subnet commit-reveal hides weights until the reveal round | `commit_reveal_weights_enabled = True` on NetUID 692 |

## Why W = 20: the hiding simulation

`python scripts/withholding.py` checks each design's closed form against 20,000 simulated trials, then
prints withhold-minus-report for a coalition that owns a translator and a breaker who has found a bug
in it. q is the chance an outside breaker finds the same bug in a given round; a positive number
means hiding pays.

| Design | q = 0.02 | q = 0.05 | q = 0.1 |
|---|---|---|---|
| Probus (kill pays 0.5 of score, paid every round) | +48.50 | +18.50 | +8.50 |
| Quench emission, W = 3 (first live setting) | +0.27 | +0.19 | +0.06 |
| **Quench emission, W = 20 + audit (live now), bug the audit misses (a = 0)** | **−0.00** | **−0.31** | **−0.55** |
| **Same, bug the audit catches a third of the time (a = 0.33)** | **−0.22** | **−0.43** | **−0.59** |
| Same, bug the audit catches 9 times in 10 (a = 0.9) | −0.60 | −0.63 | −0.66 |
| Faster of two maturing together (fuel weighting: K = 0.56), a = 0 | +0.11 | −0.20 | −0.44 |
| Same, a = 0.33 | −0.11 | −0.32 | −0.48 |
| Quench escrow, W = 20, bond 1 | +0.34 | −0.28 | −0.76 |

The first live window (W = 3) let hiding pay until outsiders found a bug in about 10% of rounds, so
the live window is now 20 counted rounds per validator (about five hours with 15-minute slots if every canary is found). Row C-race shows why
witnesses count only when revealed: if a coalition could hold a witness back and reveal it only when
an outsider strikes, hiding would pay at any bond.

Row Q-audit adds the pre-payout audit. If the audit catches the coalition's bug with probability a,
hiding earns (1 − q)^W (1 − a) against 0.67 for reporting, so once a > 0.33 hiding loses at every q,
even with no outside breakers at all. On the held-out backdoors the audit breaks 368/368 at its live
budgets and flags 0/23 correct references (`docs/audit-heldout.md`). That is not a = 1 for everything:
the auditor is public code, so a coalition can test its bug against it first and hide only bugs it
misses. For those bugs the audit adds nothing (a = 0), and the W = 20 row still applies. The fuel weighting raises a fast translator's maturity pay relative to the kill, which moves that threshold from about q = 0.02 to about q = 0.03 (+0.11 at q = 0.02); at a = 0.33 hiding still loses at every q (−0.01 at q = 0.01). The fuzz half
is seeded from the round's hidden salt, so it can't be rehearsed exactly; the symbolic half can.

## Escrow jobs

Emission rounds settle in score units. Escrow jobs settle in TAO through `QuenchEscrow` on the
Bittensor EVM: the translator posts a bond, a kill inside the window pays the killer that bond, and
survivors recover their bonds and share the fee after staking. The customer driver defaults to [v4 with quorum 2](escrow-deployments.md) at `0x6b053b56c96517d084aD501354D75C7b25d5Ce01`. V4 reserves 20% for coverage or a customer refund.
The break window is measured in blocks from each acceptance. It is followed by an audit window in which
validators run the same pre-payout audit as emission rounds and attest an audit kill (`auditKill`)
without racing breakers. An audit kill burns the bond, so it pays nobody: neither a breaker nor the
customer gains from it. Payouts are credited and withdrawn (`withdraw()`), so a payee that reverts
can't block a close. Jobs 0–2 ran on v2 (`0x1Fde…77DA`), where the audit kill had to land inside the
break window and sent the bond to a burn address. `check6_withholding.py` (in the event probes)
models this as design C. With bond b = 1 and a 20-round window, hiding a counterexample against your
own translator loses for any outside discovery rate q ≥ 0.05.

The first six live-miner jobs used the block containing the final bond as the recorded
salt height. The [Redis CRC16 trial](jobs/redis_crc16.md) used a strictly later block. The 400 cases include the
supplied examples. The `ns_parse` survivor faced 21 breaker passes, although the job ran
22 passes overall because the first broke an earlier bond. A block deadline does not
guarantee a particular number of passes.

For explicit v3 test runs, [independent validation](independent-validation.md) can replace
the single voting driver. A local integration test checks two processes on a private EVM.
The [v4 trial contract](fee-market.md) runs alongside v3 and adds a separate vote for canary-based payments.
Neither change rewrites historical testnet results.

## Residual risk, stated plainly

* **Stage grammar is learnable.** The stage is generated from a fixed grammar: integer expressions
  over the byte, its predecessor, its position and a running accumulator, with C's promotion,
  sign-extension and signed/unsigned comparison rules. A miner can learn that grammar and translate
  stages mechanically. That is real C-to-safe-Rust translation for a narrow subset, and it earns nothing
  unless the family program in front of the stage is also translated correctly.
* **Few outside breakers, bugs beyond the public tools.** The pre-payout audit removes the profit from
  hiding any bug the public symbolic tier or fuzzer finds. A coalition that owns a translator and a
  breaker can still hide a bug the auditor misses (tested locally first), and that pays if outside
  breakers find it in fewer than about 2% of rounds (q ≤ 0.02; about 3% for the faster of two
  translations maturing together, because of the fuel weighting). Escrow jobs run the same pre-payout
  audit, in v3 inside its own audit window. Those are exactly the bugs breakers are paid to
  out-search the auditor for.
* **Detection ceiling.** A kill needs a breaker that out-searches the translator's own pre-submit
  check. Breakers get W rounds of attack time per target and family-aware seeds, while translators get
  one commit timeout. Even so, a target nobody can break pays its translator. That's the intended
  outcome if the translation is right, and a miss if it isn't.
* **Honest mistakes are rare; planted ones are the threat.** The baseline translator (Claude Haiku 5.5)
  was wrong on the first try 1 time in 40, and 0 times after its repair loop, across nine families that
  include a 200-line interpreter (`docs/difficulty*.md`). So the breaker side earns its keep against
  *malicious* translators. On the four-literal-byte backdoor the dictionary breaker was designed for,
  plain fuzzing finds 0/18 and dictionary fuzzing 18/18 (`docs/backdoor-race.md`). That pairing was
  built together, so on its own it proves little. On five held-out shapes written before any breaker
  ran (`docs/backdoor-heldout.md`), plain fuzzing finds 20/45 and dictionary fuzzing 24/45. Byte-sum and
  arithmetic triggers fall to both; two bytes far apart, exact length plus a value, and a hashed
  prefix mostly escape both. A source-level symbolic tier closes the gap: it executes the Rust with
  typed bit-vectors, follows loops and iterator chains, and asks Z3 for an input reaching each branch.
  Over three held-out sets on 20 families, each wrapped in its generated output stage (the third
  set, six loop and hash shapes, was written before the executor), it catches 320/320 planted
  backdoors over 20 families, against 231/320 for plain fuzzing and 254/320 with the dictionary (and
  368/368 over all 23 families on the current executor) (`docs/breaker-tiers.md`). These shapes are ours, so a harder trigger can still
  escape; breakers who handle it earn more, and canary backdoors draw from all shapes, so the floor
  pay rewards breadth. On the live targets the methods split the other way too: run alone over 241
  canaries and staged backdoors from 161 rounds, the symbolic tier finds 152/152 backdoors but 9/89
  mutants, and the fuzzer 89/89 mutants but 119/152 backdoors (`docs/breaker-split.md`).
* **Escrow trust.** A kill, accept or reject executes once `quorum` distinct permitted validators attest
  to the same action. The current testnet deployment uses quorum 2: both of NetUID 692's validators
  (uid 0 and uid 3) have linked EVM keys, and its four test jobs took two votes for each accept and kill
  (`docs/escrow-deployments.md`). Both validators have one owner here, so on testnet this shows the
  mechanism, not independence. With
  quorum 1, a validator colluding with a breaker could take an honest bond, but the witness bytes are on
  chain, so a false kill is publicly checkable after the fact. Mainnet needs quorum > 1. With several
  validators, v3's on-chain witness claims (`submitWitness`, then `attestKill` by claim id) keep their
  votes on one claim; a claim names its sender as the breaker, so copying a witness only files a claim
  in the copier's name, and validators attest the claim whose breaker won the commit-reveal.
* **Compiling untrusted code.** Miners' Rust (and customers' C) is compiled on the judge's machine. A
  submission that reads a host file at compile time (`include!`) would print it into the compile error,
  which goes into the published record; `compile_error!(env!(..))` would print an environment variable.
  So the source is screened before the compiler runs (any spelling, aliases and comments included:
  `FORBIDDEN_CONSTRUCT`), compilers run with an empty environment and a time limit, and only the error
  lines are published. The Linux server also runs compilers in a bubblewrap sandbox with
  a read-only filesystem and no network. On macOS the compiler uses resource limits only.
