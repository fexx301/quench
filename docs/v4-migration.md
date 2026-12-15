# Make v4 the default for new customer jobs

**Default switched on Bittensor testnet 692, December 14, 2026.**
The [live coordinator](../scripts/v4_live.py) settled [Redis job 1 and
DNS job 2](jobs/v4-migration.md). The second run used the default route.
Both used the same operator, separate validator processes, one translator
and two breakers. No external operator or paying customer participated.

## Running the default customer path

`python scripts/customer_job.py run C EXAMPLES --record PATH.json` now selects
[QuenchEscrow v4](escrow-deployments.md). It refuses to post without a public
`--roster`, explicit `--gas-budget-wei` and `--confirm-testnet`. Start with
the read-only planner below. The live Quench profile supports one translator,
one or two breakers, two roster validators (historically 0 and 3), and the testnet-only role wallets.
The general local rehearsal can handle more translators. For separate validator machines see the [v4 mailbox guide](external-v4.md).

Use the [public roster](../examples/jobs/v4-roster.json) for reference. Each
operator needs matching local signing accounts. The Quench profile reads its
test-only EVM wallet store and the separate breaker2-testnet file for UID 5.
The default local validator workers sign in separate processes on one host with shared filesystem
access. Process separation does not establish independent custody or ownership.
The registered validator hotkey authenticates miner requests. Do not commit
wallets, raw transactions, approval files or the private journal.

The following command shape documents the first default-routed job. Substitute
a fresh private record name only for a separately authorized run. It spends
test TAO and sends the C to live miners. There is no automatic wallet funding.

```sh
d=examples/jobs/dns_parse
python scripts/customer_job.py run "$d/job.c" "$d/examples.txt" \
  --roster examples/jobs/v4-roster.json --control "$d/length_control.rs" \
  --record "$RECORD" --ttl 32 --window 30 --audit 30 \
  --gas-budget-wei 25000000000000000 --confirm-testnet
```

The live profile uses a 0.03 test TAO fee, 0.01 bond, 10 gwei price ceiling
and a 0.025 maximum aggregate gas budget. Before each broadcast the coordinator
checks confirmed gas plus the new transaction's gas limit. To include earlier
funding gas supply `--funding FILE` containing a JSON object of public transfer
labels to hashes. The two live runs included funding gas. The read-only
planner's conservative per-call budget differs from these live role reserves.

Reuse exactly the same arguments and record basename after interruption.
The journal lives under `.cache/v4-migration/<record stem>/`. The coordinator
checks previously recorded transaction hashes before issuing subsequent
actions. An unresolved receipt or changed material stops the run. Reconcile
the original on-chain job before doing anything else. The CLI publishes the
certificate to the selected path only after withdrawal and local verification.
Do not clear the cache during a job. The two approved trials have concluded.

```sh
quench escrow-watch --once
quench check-cert docs/jobs/redis_multi_v4.json --anchor
quench check-cert docs/jobs/dns_multi_v4.json --anchor
```

The old testnet trial `scripts/v4_testnet.py` covers only Redis job 0. The
v3 mailbox remains available with explicit v3 selection. Existing jobs always
use their recorded address, including when a different version becomes default.

## Try the first phase

The planner, signed local rehearsal, read-only reviewer and general certificate replay are available.
The existing Redis v4 certificate and all v2/v3 records keep their original paths.

### Wallet-free planning

From an installed checkout, run

```sh
d=examples/jobs/redis_crc16
quench v4-plan "$d/live.c" "$d/examples.txt" --roster "$d/roster.json" \
  --max-gas 600000 --max-gas-price-wei 10000000000
```

Use another supported C file, examples and public roster to plan a different
job. The C must expose the Quench target ABI. The roster contains one customer
address and lists of translators, breakers and two validators. Each entry needs
an integer UID and a distinct public EVM address. Never put private keys in a roster.

The example assumes 600,000 gas units per transaction at up to 10 gwei.
These are example ceilings, not a cost estimate or spending authorization.
For one translator and one breaker the planner budgets up to 13 calls including
refunds, a possible kill and a coverage ballot. The resulting upper bound
is 0.118 test TAO (0.03 fee, 0.01 bond and 0.078 gas). This excludes any
funding transfers, provider charges or contract deployment costs.

Append `--online` for a read-only check of chain 945, runtime, quorum, role
eligibility, gas price and balances. A failed check exits nonzero. At block
8658225 the sample roster passed eligibility but the customer and validator
UID 3 had less than the example ceilings. No funds moved. Recheck before
posting. A successful plan alone cannot guarantee inclusion before a deadline.

### Disposable multi-miner rehearsal

Install Foundry and forge-std as in the project setup. Run from the repository root.

```sh
d=examples/jobs/redis_crc16
python scripts/v4_rehearse.py "$d/live.c" "$d/examples.txt" \
  --candidate "$d/reference.rs" --candidate "$d/reference.rs" \
  --candidate docs/jobs/redis_crc16.rs --candidate examples/add.rs \
  --breakers 2 --control examples/add.rs
python -m pytest -q tests/test_v4_migration.py
```

The script starts a private Anvil process on loopback (chain 31337) with
mock precompiles and fresh disposable accounts. It reserves job zero first.
The repeated candidate tests duplicate refunds. The unrelated addition
function tests rejection and acts as a separate negative control. Breaker
wins are simulated using examples, not live miner responses. No real
staking transfer occurs in this local fixture. The run uses supplied Rust,
with no model calls, and removes the temporary journal on exit.

The [flow](../quench/v4_flow.py) reads job and bond indices from receipts.
The [transaction journal](../quench/v4_jobs.py) records intent and transaction
hash before broadcast. On restart an unknown receipt stops progress for
reconciliation. Never publish the in-progress journal since it holds disclosure
nonces. The tests interrupt the local run seven times after broadcasts and
require the same 26 unique transactions and the original assignment counts.
Separate cases cover no coverage, no survivors and a replayed breaker claim.

## Signed rehearsal and ballot review

Add `--signed` to the rehearsal command above to use the regular commit, reveal
and breaker HTTP protocol on loopback. The driver collects all commitments before
requesting any reveal. Supplied Rust stands in for generated translations.
Breaker fixtures compare only the approved examples and sign their responses.
Two worker processes generate separate temporary Anvil accounts. Each
independently reads the contract, checks registered hotkeys and the submitted
commitment, then derives its own calldata from the approved inputs. The
coordinator checks the decision before sending the local transaction.

The [signed rehearsal](../scripts/v4_signed.py) uses one operator on one machine.
Its temporary worker files disappear when the rehearsal exits. The restart test
checks that an interrupted worker returns the original pending vote. This does
not test a lost host, independent ownership or live testnet recovery.

For wallet-free historical verification run the following from the repository
root with the Quench environment active. This needs a
testnet RPC that retains state at the historical blocks.

```sh
d=examples/jobs/redis_crc16
python scripts/v4_replay_votes.py --export .cache/v4-review
quench v4-review .cache/v4-review/attestCoverage.json "$d/live.c" "$d/examples.txt" \
  --roster "$d/roster.json" --job 0 --voter-uid 0 --caller-uid 3 --ttl 12 \
  --control .cache/v4-review/control.rs --block 8658109
```

The [replay script](../scripts/v4_replay_votes.py) reconstructs both admission
votes and both coverage votes from the signed Redis trial. It compares each
payload byte for byte against the actual transaction using the preceding block.
The read-only CLI prints a digest of the verified payload. Omit `--block` for
an open job to use a snapshot of current state. For any new proposal, use
operator-owned files, a trusted roster and the agreed job ID, caller UID,
bonding period and window lengths. Supply a locally approved Rust control for
coverage. A matching vote verifies the submitted evidence. It cannot establish
that the coordinator included every response.

## Rollout checklist

### December 14–15 · General customer driver

- [x] Reject legacy resume requests with changed source, examples or escrow.
- [x] Accept arbitrary supported C and examples, derive the job ID from the
  confirmed posting event and persist chain ID, escrow address and version.
- [x] Check miner registrations, roles, distinct payout addresses, quorum and
  balances before posting. Show the maximum fee, bond exposure and gas budget.
  Stop before spending if the required participants or funding are missing.
- [x] Support multiple translators and breakers in the local rehearsal. Respect the on-chain bonding,
  disclosure, review, break and audit boundaries. Assign one target per
  accepted WASM digest and account for duplicate refunds.

- [x] Connect signed miners to two Quench-operated signer processes and check both funded jobs.

### December 15–16 · Voting, recovery and verification

- [x] Rehearse the separate voter workflow on local v4. Each voter verifies the source,
  examples, commitments, compiled modules, hidden cases, witnesses and coverage
  evidence before signing. Test two isolated signers and record their ownership.
- [x] Persist transaction intent and reconcile receipts after interruption on local Anvil.
  Test restarts without duplicate posts, bonds, votes or withdrawals.
- [x] Reproduce the four Redis testnet votes at their historical blocks using
  the new reviewer, and test restart of a local signing process.
- [ ] Verify recovery with separately operated signers and pending testnet receipts.
- [x] Generalize certificate replay beyond Redis job 0. Check the exact contract,
  participants, event order, fee split, refunds and withdrawals. Keep historical
  v2 and v3 certificates in CI.

### December 16–17 · Validation and switch

- [x] Pass Python, Foundry, local Anvil and cross-platform determinism checks.
  Include missing disclosure, duplicate submissions, split votes, a failed
  coverage quorum, a broken translation and no survivors.
- [x] Within approved testnet spending limits, run additional jobs through the
  general driver, including a multi-miner job and a surviving translation with
  a coverage payment. Publish successes and failures, receipts, gas and replay
  commands. Verify completed certificates offline and against testnet.
- [x] Switch only new jobs to the [verified v4 address](v4-testnet.json).
  Update the CLI, observer, dashboard and operator documentation together.
  Verify the first default-routed job from posting through withdrawal.

## Hold and rollback

For a deliberate rollback, explicitly select the quorum-2 v3 address with `--escrow 0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd` for new jobs only. Never silently fall back.
After the switch, pause new submissions if routing, quorum, accounting or
certificate checks fail. Reconcile pending transactions before restoring v3
for new jobs. Never repost an existing job automatically. Resume every open
job against its original contract and keep both versions observable until
all funds are accounted for.

The change follows local checkpoints `8060e0b` and `84f6f06`. No escrow rollback occurred during either funded run. Independent ownership remains a
separate milestone until an outside operator participates.
