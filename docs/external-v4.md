# A separate validator for one v4 testnet job

The coordinator can relay a vote from a different machine. The validator keeps the
account and decision journal locally. The coordinator still supplies the customer,
miner payout accounts and a registered validator hotkey for contacting miners.
The historical jobs had one owner. The new transport has a local two-process
rehearsal. Independent ownership and a two-host testnet settlement are still unverified.

## Start without a wallet

After [setup](operators.md), run the disposable Anvil demonstration. It requires
Foundry with forge-std installed in contracts/lib. No testnet transaction is sent.

```sh
python -m pytest -q tests/test_v4_mailbox.py -rs
python -m scripts.v4_operator --help
```

Check that the quorum test ran. It uses a loopback chain and a separate signer
process, interrupts that signer, checks the identical vote on restart, settles
with two voters and replays the resulting record offline.

## Agree before posting

Use the same revision on both machines. Agree on source, examples, optional
control, time windows, job budget and [public roster format](../examples/jobs/v4-roster.json).
Replace one validator entry with the volunteer's actual public UID and EVM address.
Keep exactly two distinct active permitted voters on subnet 692. Retain the
coordinator's registered caller in the roster. The defaults are UID 3 and
quench-ops/validator. To change them use --caller-uid on both machines and
--caller-wallet and --caller-hotkey on the coordinator. Miner funding profiles
are unchanged. The examples below assume the coordinator retains UID 3.

Use a **fresh private directory per voter per job** on an authenticated,
bidirectional shared filesystem. Each machine can mount it at a different path.
Both accounts need read/write access to new files (atomic files use mode 0600).
Use a private mapped identity or equivalent mount permissions. Test this before
coordinating. The software does not provide networking or file synchronization.
Only request.json, response.json and ack.json belong there. Treat them as private
transaction material. Keep the local approved inputs, keystore and history outside
that share. Never send wallets to the coordinator. Use an isolated Linux host
with the compiler sandbox for live work.

On each machine set ROSTER to the local approved roster path, VOTER to the
external numeric UID and BOX to the private mount. Here is a Bash example
using the public Redis fixture. Choose a new record name for a new trial.

```bash
d=examples/jobs/redis_crc16
common=("$d/live.c" "$d/examples.txt" --roster "$ROSTER" --caller-uid 3
        --ttl 32 --window 30 --audit 30 --gas-budget-wei 25000000000000000
        --control "$d/byte_order_control.rs")
# External validator, read-only. Checks the network, plan, associations and balances.
# Exits 1 while anyone is short of test TAO; identity or association mismatches stop it outright.
python -m scripts.v4_operator "${common[@]}" --uid "$VOTER"
# Acknowledge the same plan. Works before anyone is funded.
python -m scripts.v4_operator "${common[@]}" --uid "$VOTER" --directory "$BOX" --check-in
# Coordinator, at the same time and also without a wallet: wait for that acknowledgement.
python -m scripts.v4_operator "${common[@]}" --uid "$VOTER" --directory "$BOX" --confirm-voter
```

Check-in authorizes no vote. Both sides wait up to 180 seconds and confirm a
matching plan digest through the share. Do this **before** anyone sends test TAO,
so a mismatched roster, source or window costs nothing. It checks coordination,
not who owns a key. The coordinator's job run asks for one more check-in right
before posting, which confirms the voter is still online when funds are committed.

## Coordinated testnet session

Only proceed after explicit approval for the job. Posting commits 0.03 test
TAO and a translator bond of 0.01, plus up to 0.025 aggregate gas in this
profile. Compiler and model calls can incur additional costs. Reserve 0.006 test
TAO for each validator. The driver checks readiness before posting.

```bash
# Voter: run --check-in again now. Coordinator only, RECORD is a fresh private .json path.
python scripts/customer_job.py run "${common[@]}" --record "$RECORD" \
  --external-validator "$VOTER=$BOX" --confirm-testnet
```

The coordinator announces the job number and confirmed posting transaction.
Confirm both on chain 945 and agree on them separately. Set JOB and POST on
the voter machine. KEYSTORE points to the voter's local encrypted test EVM
JSON file. The signer prompts locally. Leave the process running through
settlement. The second command permits signed votes for this job only.

```bash
voter=("${common[@]}" --uid "$VOTER" --job "$JOB" --post "$POST")
python -m scripts.v4_operator "${voter[@]}"
python -m scripts.v4_operator "${voter[@]}" --directory "$BOX" --keystore "$KEYSTORE" --sign-testnet
```

The reviewer reconstructs each vote locally. The coordinator checks the signed
envelope against its own intended action before broadcasting. Approval does
not guarantee all responses were included. Mailbox selection is recorded in
remote_voter_uids and is not proof of independent ownership.

## Recovery and evidence

Responses time out after 120 seconds. The voter exits after 30 idle minutes.
Use the same arguments and the same voter home on restart. Preserve
~/.quench/v4-votes/ and the coordinator's .cache/v4-migration/ journal.
Use a dedicated account for the trial. Never clear a pending vote, replace a
participant or start another job to retry. Check transaction receipts, deadlines
and remaining fees before resuming. A missed on-chain deadline can prevent
completion. Stop and reconcile unresolved transactions manually. Do not
repost automatically.

After settlement, each participant should run `python -m quench check-cert "$RECORD" --anchor`
with Foundry and record the public transaction references and any discrepancies.
Ask each owner for consent before publishing attribution. Keep trial records
separate from the signup checklist in the portal.
