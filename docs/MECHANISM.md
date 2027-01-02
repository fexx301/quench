# Quench mechanism

Quench is a two-sided market. **Translators** turn C into safe Rust. **Breakers** break it, by finding an input
where that Rust and the C disagree, or prove that no input up to some length does. The validator never asks a model for an
opinion. A break is a byte-for-byte comparison of two WebAssembly runs, a proof is replayed step by step, and quality is two
counts, so any validator re-running the same round gets the same scores.

**Every fact has one price and is paid once. What nobody earns is burned.** Most of the design follows from that line.

These are the rules of scoring version 6. A round's record names its version, here `"scoring": 6`, and a replay judges
every round by the rules it was played under. [What changed, and why](#what-changed-in-scoring-version-6). Rounds without that field are the oldest and used version 1.

## One round

| Step | What happens | Code |
|---|---|---|
| 1. Task | `sha256(secret ‖ block hash)` picks the family and a 64-bit seed. The validator committed to the secret in the previous round's record and reveals it in this one, so miners can't foresee the task and the validator couldn't choose it. The seed sets the family constants and generates an output stage wrapped around the family program. Translators receive only the C. | `tasks.pick_task`, `tasks.make_task`, `gen.stage` |
| 2. Commit | Each translator returns `sha256(task_id ‖ hotkey ‖ rust)`, then reveals. A reveal that doesn't match the commit scores nothing. | `/commit`, `/reveal`, `protocol.commitment` |
| 3. Gate | `rustc -F unsafe_code` (`UNSAFE_RUST_REJECTED`), compile errors (`COMPILE_FAILED`). | `judge.admit_translation` |
| 4. Hidden tests | 120 inputs seeded by a block hash that didn't exist when translators committed. One mismatch: `SEMANTIC_DIVERGENCE_CAUGHT`. | `round.evaluate_translations` |
| 5. Break window | One representative per compiled WASM digest joins the pending pool for **W = 20 rounds**, at a price fixed on entry. Breakers receive blinded targets in budgeted slices, how far each is proven, and a common canary. UIDs with pending submissions cannot participate as breakers. | `round.blind`, `round.canary` |
| 6. Witnesses | A witness is an input. It counts only if the C side runs it without undefined behaviour (UBSan trap: `C_UB_OUT_OF_DOMAIN`, counted against the breaker) and the outputs differ. | `round.judge_witnesses` |
| 7. Proofs | A breaker claims "no input of up to N bytes tells these apart" and names a proof by its hash. Proofs count from a translation's second round on, also in the round that breaks it. For each target the validator fetches the longest claim, checks it and accepts it, or charges the breaker and tries the next. | `round.judge_proofs`, [proofs.md](proofs.md) |
| 8. Settle | A kill pays the breaker the translation's price. A survivor that reaches W unbroken and passes the validator's own audit pays that price to its translator. New proven lengths pay their breaker. The rest is burned. A round counts toward the window only if some breaker found that round's canary. | `round.settle`, `round.burn` |
| 9. Weights | Per-round scores feed an EMA. Weights are set with the subnet's commit-reveal (drand timelock). Weight on the subnet owner's key is burned by the chain. | `chain.set_weights` |

The new signed HTTP protocol includes a fresh nonce in every request. Responses
bind the caller, path and exact request body. Upgrade miners and validators together.
A lottery seeded after commitments selects a representative per digest within each task.
All reveals and the representative mapping are recorded. A recycled UID loses pending
entries tied to its previous hotkey. C fuel exhaustion earns neither a kill nor a penalty.

Each round is written to `rounds/<block>.json` with the hash of the previous record, so the log is
tamper-evident. Validator A anchors the first completed round after startup, then every
sixth round (roughly six hours). Validator B runs on its own hourly clock offset by
1,800 seconds and does not publish a second anchor stream. `python -m quench replay` checks
a public round against validator A's signed digest before compiling its submissions.

## Payouts

A round is worth 1. Its translations are worth 0.6 and what breakers can establish about them 0.4.

| What | Price | Paid to |
|---|---|---|
| A translation | 0.6 times its share of the round (1 / the distinct survivors, less for near copies), times its [quality](quality.md) (0.4 to 1) | Its translator after W unbroken rounds, or the first breaker who breaks it. If the validator's audit breaks it, nobody |
| A proven length: 1, 2, 4, 8, 12, 16, 24, 32, 48 or 64 bytes | 0.036 times the translation's share of its round, each | The first valid proof that reaches it, from the translation's second round on. One proof takes every length up to its own that is still open |
| The round's canary | 0.04 | The breaker with the shortest witness |
| A bad claim | minus 0.02 | Taken off that breaker's round, never below 0 |

* **Absolute prices.** Nobody's pay depends on what a rival earns or loses. Whatever is not earned goes to the subnet owner's
  key, where the chain burns it. Only if a single round owes more than 1, because several rounds' worth falls due at once, is
  everyone scaled down together.
* **What translations have in common is paid once.** The same compiled module under several uids is cut down to one representative by a
  salt lottery. Near copies stay in and are searched, and they split one share. Only code that the hidden tests
  need is compared. With the best of sixteen disguises for each of 79 programs, six wallets with one translation were paid like 1.12 honest ones on average,
  and like 3.63 in the worst case. [How, how well, and what gets past it](copying.md#near-copies-in-the-same-round).
* **Bad claims.** Committed but never revealed, bad hex, over 4096 bytes, a cap outside 0 to 4096, an input on which the C is
  undefined, a target the round doesn't have, or a proof that is missing, damaged, about other programs or shorter than claimed.
  After one false proof the validator ignores that breaker's other proofs for the round, so it can waste one check at most. Keys without a proof that ever
  held share half of the time for checking until everybody else has had a turn, because a new key has no score to lose.

**Why pay for proofs.** Honest models are rarely wrong, so a breaker who searches properly usually finds nothing. If only breaks
paid, checking good work would never be worth it. A proof is evidence that the work was looked at, it cannot be faked, and climbing
to the next length is also how the prover meets the bugs that short inputs reach. [proofs.md](proofs.md) explains the format, what
it does not cover and how we attack it.

**Canary.** A fresh mutant per round, built from one of its survivors where there is one (otherwise from the reference), preferring
mutants that pass the hidden tests. It shows that breakers were reachable and able in that round, and nothing more. When a round has
two or more survivors, the one the canary was made from is held back until the next round, because the two side by side would differ
by one line. With a single survivor, a breaker can tell that the only new target is the canary. That is why finding it pays little
and why evidence that a translation was really examined comes from proofs.

**Same-round ties.** Every breaker gets every target while there is time for that. With more targets, each gets an equal share, drawn anew
every round, and all get the canary. The shortest witness for a target is judged first (a minimal input is the
clearest proof), as is the longest proof, and ties go by a salt-derived lottery, not uid order.

**Why a kill pays exactly the translator's price.** A coalition of a translator and a breaker can plant a bug and report it, or hide it and hope.
If a kill paid less than the price, hiding a bug that nobody else finds would pay more than reporting it. If it paid more, planting one would beat
translating correctly. Only the same amount leaves neither. What a coalition does gain is time: its pay comes up to 20 rounds sooner, once.

### What changed in scoring version 6

| Version 5 | What was wrong | Now |
|---|---|---|
| Padding was measured against the size of the C | Good Rust can be much shorter than its C, and then padding still hid copies. [Loophole](#checked-from-outside) saw this by reading the rule and measured it by hand. With Rust as short as we could write it, six wallets were paid like up to 5.91 honest ones | Only compiled code that the hidden tests need is compared. The validator switches operations off, and what can stay off without changing a test does not count. Neither does a value that only takes a detour, for example through memory ([how](copying.md#near-copies-in-the-same-round)) |
| A translation that broke paid no proofs in that round | Whoever found a bug could first collect the proofs for shorter inputs, worth up to 0.36, and report the bug an hour later | Both count in the same round. The total is the same, so from the second round on waiting gains nothing. In the first, proofs don't count yet, and it can still gain up to 0.36 |
| A false proof costs 0.02, but no score goes below zero | It cost a new key nothing, and a crowd of them with the longest claims could keep the validator busy while honest proofs waited | Keys without a proof that ever held share half of the time for checking until everybody else has had a turn |

The last two were found by [SameRows](#checked-from-outside).

### What changed in scoring version 5

| Version 4 | What was wrong | Now |
|---|---|---|
| A proof was paid from the first round that shows a translation | Its author could look for one before anybody else had seen the Rust, and take every length that a few seconds of search do not reach. In our simulation that was worth 5% to 7% more pay | Proofs count from the second round on. Everybody has had the hour between two rounds, and the longest proof goes first |

[Swift Bot Labs checked this change](https://github.com/fexx301/quench/issues/1#issuecomment-8203823754) before it went live. In the same simulation that trick now pays exactly what honest work does. That rests on an estimate: an author gains about three minutes on an hour, and wins one more length with it in 4% of the cases. The result does
not depend much on it. At 15% the trick still gains nothing, at 30% it gains 1%, at 50% up to 2%. On our 23 live task families, the included prover needs about 25 times as long for 4 bytes as for 2, and about 8 times as long for 8 as
for 4 (the middle of 12 and of 4 families).

### What changed in scoring version 4

We found this one ourselves, on December 29, 2026, while preparing the rule for an outside review.

| Version 3 | What was wrong | Now |
|---|---|---|
| A copy was recognised by how much of the smaller program is inside the larger | If every copy is padded with useless code of another kind, even the smaller one is mostly padding. Six uids got 5.9 shares for one translation | The size of the C says how much code the work needs, and padding beyond it does not count ([how](copying.md#near-copies-in-the-same-round)) |

### What changed in scoring version 3

An outside review of the public code, on December 25, 2026, found these.

| Version 2 | What was wrong | Now |
|---|---|---|
| Only identical compiled modules shared a reward | A branch that never runs made a copy "distinct", so nine uids with one translation took nine shares | What translations have in common is paid once |
| Quality counted source tokens | A small macro could unfold into a megabyte of code that made the audit's prover give up, at full marks | The compiled size counts too |
| The longest claimed proof was always fetched first | A crowd of false claims could keep honest proofs waiting, round after round | Whoever last claimed falsely is asked last, claims above 64 bytes are ignored, and an answer has one deadline however slowly it drips |

### What changed in scoring version 2

Going through the first version as an attacker turned up three faults, all fixed here.

| Version 1 | What was wrong | Now |
|---|---|---|
| A kill was paid from a shared breaker pot | With three or more translators, submitting a wrong translation and reporting it with your own breaker earned more than translating correctly, up to 14% of a round with twenty (`scripts/withholding.py`) | A kill pays exactly what the translator loses |
| Unearned pay was "paid to nobody" in the score | Weights are normalised on chain, so it was shared out among the other miners after all | It is set on the owner's key and burned |
| The canary was sent next to its original | In 75 of 75 live rounds with a survivor, a one-line difference gave it away | The original waits a round when there is another survivor |

## Checked from outside

On December 29, 2026, [Swift Bot Labs](https://github.com/swiftbotlabs/incentive-ci) ran version 4 of this rule against scripted cheats: ours, and eight of their own. They are another team in this hackathon, in the track for
developer tools, and offered it for free. [Their report](https://github.com/fexx301/quench/issues/1), with every cheat in it:

> v4 closes the v3 padded-copier hole. […] Across every strategy we ran on v4, the highest G was 1.05.

G is pay for cost next to an ordinary miner. The 1.05 is for proving your own work before anybody else can see it, which [version 5](#what-changed-in-scoring-version-5) ended. They [checked that change too](https://github.com/fexx301/quench/issues/1#issuecomment-8203823754), before it went live. They used our simulation, which runs the validator's real `run_round` with invented programs and
miners, and they read the moving average, which is not in it. Neither shows how the rule does against miners we have not thought of.

A hint of theirs also led us to copies that [send values through memory](copying.md#attacked). An early version 6 did not see through that. We closed most of it before version 6 went live.

On December 30, 2026, [Loophole](https://github.com/mryavascann/loophole), which looks for holes in the reward rules of other subnets, rebuilt how version 5 splits a slot between translators. It worked from
the public text, in its own words, and ran none of our code. In 6,000 tries the search found nothing over its bar of 1.2: the best plan earned 1.04 times an honest miner on average. On version 3, the same search reached the hole that
we had told them about, at 1.6. The weakness with short Rust, which led to version 6, did not come from the search. It came from reading the rule and measuring by hand. All of this is their own small model, with four C programs and three
honest rivals, and without breakers, canaries or proofs.

They repeated all of it on an early version 6 ([`e5487e4a8b`](https://github.com/fexx301/quench/commit/e5487e4a8b17a31d926c08ee7b9ff1c98cdf30f4)), before the last five changes to the rule. All 7 runs of the search ended at a single key,
paid like an honest miner. The two short translations that had been paid like two honest ones were paid like 0.88 and 0.92. Noise by hand was still paid like 1.30 honest translations on average, and like 2.24 for an RPN calculator,
before the cost of the keys. They sent us that program and one of its noisy copies. In the version that they tested, the copy counted as 12% the same work. In the released one, it counts as all of it.
[Their own account](https://github.com/mryavascann/loophole/blob/main/docs/found-in-other-subnets.md#quench-one-old-hole-then-nothing-new) is public.

On the same day, Alex of [SameRows](https://github.com/alexowoade/samerows), another entry in this hackathon, went through version 5 and sent us three weaknesses with a number for each. All three came out the
same with our code. A breaker who waits with a bug and first collects its proofs could earn 0.96 instead of 0.6. A crowd of new keys could hold up honest proofs with false ones, at no cost. A chain of 18 copies takes 86% of a slot.
Version 6 [ends the first two](#what-changed-in-scoring-version-6), except in a translation's first round. The chain is still [possible](copying.md#what-this-does-not-stop). This was a swap: we went through their pay rule too.

### The first miners from outside

Since January 1, 2027, two people from outside have mined here, both with our own breaker, from home and through [our relay](join.md#3-pick-a-role-and-start). Both are swaps: we run a miner on their subnets too.

| Until January 2, 10:30 UTC | Angel of [Apodikt](https://github.com/angelraph/apodikt) (testnet subnet 790), uid 9 | Alex of [SameRows](https://github.com/alexowoade/samerows) (746), uid 8 |
|---|---:|---:|
| Rounds answered | 23 | 3 |
| Bugs won | 17, all planted by us | 3, and **nobody had planted one of them** |
| Proofs paid | 1, for every input of up to 4 bytes | 0 |
| Rounds with pay | 9 | 2 |
| Incentive on chain at block 8795117 | 0.024 | 0.068 |

**The real one.** In round 8793774, an AI translated a calculator for our honest miner. The Rust passed all 120 hidden tests, and three breakers, two of ours and Angel's, found nothing in it. An hour later, Alex's breaker sent 42 bytes on which the C and the
Rust differ. Judge it again yourself: `python -m quench replay --block 8794074`. It is [one of six](../README.md#it-has-already-caught-six) such mistakes so far.

**What was arranged.** Our own breakers were switched off for Alex's first two rounds, 8794074 and 8794224, as Alex had done for us. In all others they competed. Of Angel's 17 bugs, ours had found 16 as well, and once Angel's input was the shorter one. When
several find an input of the same length, a draw decides.

**What we learned.** Angel read our code before running it, and found that under Windows our sandbox left the other drives readable. Alex's line kept dropping, and then a request or an answer was lost for good. Both are fixed.

This shows that strangers can join from home and earn, and that one more breaker can catch what others missed. It is one find and not a statistic, and both ran our software. On the chain they have our relay's address.

## Why the obvious attacks don't pay

| Attack | Defence | Evidence |
|---|---|---|
| Copy another translator's answer | Commit before anyone reveals; constants change every round | `test_commitment_binds_payload_hotkey_task` |
| Look up the answer: rebuild the reference from this public repo | Every task ends in a stage generated from a seed that is revealed after the round (64 bits, too many to search). The family's reference with the exact visible constants fails the hidden tests, and so does one built from a guessed seed | attack lab (`lookup:` rows), `test_seed_commitments_are_checked` |
| Translator games the visible tests | Hidden tests are seeded after the commit | `evaluate_translations(hidden_salt=…)` |
| Breaker submits UB inputs as "bugs" | UBSan traps on the C side make them out of domain, and they count against the breaker | `test_round_scores_reference_and_canary` |
| Breaker does only the canary | It pays 0.04 of a round, and proofs up to 0.36. Opaque ids, hash order, fresh mutant per round, original held back | `test_canary_is_fresh_breakable_and_blinded`, `test_a_whole_round_offline` |
| **Plant a bug and report it with your own breaker** | A kill pays what the translator loses, so the best case equals an honest translation, and any other breaker may report it first | `test_every_fact_is_paid_once`, `planting()` in `scripts/withholding.py` |
| Claim a proof you don't have, damage one, or borrow one from another program | The validator replays every step against its own build of both programs. A false claim costs its breaker | attack lab, `test_the_checker_refuses_damaged_proofs`, `test_claims_are_checked_longest_first_and_false_ones_cost` |
| Resubmit a published proof | Each length is paid once | `test_every_fact_is_paid_once` |
| Send a proof that takes forever to check | Size, circuit and work limits are the same for prover and checker, and are counted in steps | `prover/src/aig.rs`, `prove.unpack` |
| **Hide a bug in your own translation, collect, then reveal** | Translators are paid only after W unbroken rounds; a kill inside the window voids that pay | `test_hiding_a_found_bug_forfeits_it`, `test_break_window_pays_survivors_late_and_killers_instead` |
| **Own a translator and a breaker, hide the bug for the whole window** | Pre-payout audit: before a survivor pays, the validator runs the prover, the symbolic tier and a salt-seeded fuzz on it itself (count budgets, no clock, so every replay agrees). A bug that some input within the audit's proven length triggers can never be paid for. A kill pays nobody; `quench verify` replays it | `test_audit_breaks_a_due_backdoor_and_its_share_goes_to_no_one`, `test_verify_replays_audit_kills`, `scripts/determinism.py` |
| Hold a witness as insurance and reveal only if an outsider strikes | Witnesses count only when revealed in a round, and all breakers reveal at once, so there's no separate commit to hold | pull protocol, `validator.run_round` |
| Weight-copying validator | Subnet commit-reveal hides weights until the reveal round | `commit_reveal_weights_enabled = True` on NetUID 692 |

## Why W = 20: the hiding simulation

`python scripts/withholding.py` checks each design's closed form against 20,000 simulated trials, then
prints withhold-minus-report for a coalition that owns a translator and a breaker who has found a bug
in it. q is the chance an outside breaker finds the same bug in a given round, a the chance that the audit does; a positive
number means hiding pays.

| Design | q = 0.02 | q = 0.05 | q = 0.1 |
|---|---|---|---|
| Probus (kill pays 0.5 of score, paid every round) | +48.50 | +18.50 | +8.50 |
| Scoring 1, W = 3 (first live setting) | +0.27 | +0.19 | +0.06 |
| Scoring 1, W = 20, bug the audit misses (a = 0) | −0.00 | −0.31 | −0.55 |
| **Scoring 2, one price, W = 20, bug the audit misses (a = 0)** | **−0.33** | **−0.64** | **−0.88** |
| **Same, bug the audit catches a third of the time (a = 0.33)** | **−0.55** | **−0.76** | **−0.92** |
| Quench escrow, W = 20, bond 1 | +0.34 | −0.28 | −0.76 |

With one price the comparison is simple. Reporting pays the translation's price now. Hiding pays at most the same price, later, and
only if nobody else finds the bug for twenty rounds: (1 − q)^20 (1 − a) of it. So reporting wins at every q above zero, even against
a bug that no audit can find. Under scoring 1 a kill was worth 0.67 of maturity pay at best, and hiding won whenever outsiders found
bugs in fewer than about 2% of rounds.

Row C-race shows why witnesses count only when revealed: if a coalition could hold a witness back and reveal it only when an
outsider strikes, hiding would pay at any bond.

On the held-out backdoors the audit breaks 368/368 at its live budgets and flags 0/23 correct references
(`docs/audit-heldout.md`). That is not a = 1 for everything: the auditor is public code, so a coalition can test its bug against it
first. The fuzz half is seeded from the round's hidden salt, so it can't be rehearsed exactly. The prover and the symbolic half can.
What the prover adds is a floor: up to the length it finishes, nothing is left to find.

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
* **Few outside breakers, bugs beyond the public tools.** Hiding a bug you found now always loses against reporting it. A
  translator who plants a bug for another reason, such as an attack on whoever uses the code, still gets paid if the audit and
  every breaker miss it for twenty rounds. A proof rules that out up to its length. Beyond it, those are exactly the bugs breakers
  are paid to out-search the auditor for.
* **Proofs cover short inputs.** In 20 seconds the included prover stops at 1 to 4 bytes on 20 of the 23 live families, and reaches 8, 8 and 64
  on the others. The six real mistakes by our honest miner
  so far needed longer inputs than the prover reaches on those programs, and breakers caught them ([proofs.md](proofs.md#limits-we-know-of)).
* **The prover itself could be wrong.** Proofs are checked by the code that builds the circuit, so a fault there would affect both
  sides. It is tested against the real sandbox on tens of thousands of runs and by trying every short input after a proof, and any
  kill inside a proven length raises an alarm.
* **Authors know their work a little earlier.** A translator can start on a proof before anybody else has seen its Rust, and hand it to a breaker of its own. Since proofs count
  from the second round on, that is a few minutes on top of the hour that everybody has. The proof is true and is paid once, so nothing false is bought.
* **Clones win ties.** When several breakers send equally good answers a lottery decides, so more UIDs mean more tickets. The total
  paid does not change, and each UID costs a registration.
* **Many open translations leave less time for each.** Breakers have four minutes in a round for all of them together, and every uid can add
  one per round. So whoever hides a bug and also floods the pool with copies makes a quick find less likely. The copies share one payment, each
  uid costs a registration, breakers can go on proving between rounds, and the audit before a payout has its full budget for each.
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
  escape, and breakers who handle it earn more. On the live targets the methods split the other way too: run alone over 241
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
  So the source is screened before the compiler runs (`FORBIDDEN_CONSTRUCT`), compilers run with an empty
  environment and a time limit, and only the error lines are published. On Linux they also run in a
  bubblewrap sandbox: read-only, without network or other processes, and with no sight of the home
  folder, the checkout or the round secrets. On macOS there is no sandbox, so run a validator on Linux.
  *Until December 25, 2026 the screen could be passed*, with a comment between a macro's name and its
  `!`, with a macro that is handed the name, or with assembler in C. An outside review found the first
  two. We know of no submission that used them: all miners were ours.
