# Run an independent escrow validator

After the [quick start](../README.md#quick-start), inspect up to 16 jobs per public quorum-2 contract (v4 and v3). This mode uses read-only JSON-RPC and needs no wallet.

```sh
python -m quench escrow-watch --once
```

Omit `--once` to poll once a minute. For historical evidence, run
`python -m quench check-cert docs/jobs/dns_parse.json --anchor` with Foundry installed.
For a public emission round use `python -m quench replay`. These are three separate checks.

## V4 review

Use [external v4 coordination](external-v4.md) for a separate validator, wallet-free check-in and recovery.

The [v4 rehearsal and review instructions](v4-migration.md#signed-rehearsal-and-ballot-review)
cover signed loopback requests, isolated local voting and read-only checks of
testnet proposals with `quench v4-review`. The signing commands below remain
specific to v3.

## Rehearse the voting path locally

```sh
python -m pytest -q tests/test_observer.py -rs
```

The integration test requires Foundry, including Anvil. It creates an isolated local
chain, installs mock Bittensor precompiles, deploys v3 and bonds the two archived
`dns_parse` submissions. Separate processes with disposable accounts recheck their
inputs. The test requires that one vote leaves the state unchanged, a false witness
receives no votes, the recorded witness takes two votes and the honest bond survives.
The test never uses a personal wallet. This establishes process separation on one
machine. Independent operators have yet to run a live test job.

## Redis CRC16 trial

Use the [validator packet](redis-crc16-validator.zip) and confirm its digest
against the [trial record](../examples/jobs/redis_crc16/README.md).
The local v3 and v4 tests can be selected with
`python -m pytest -q tests/test_observer.py -k redis_crc16`.

## Joining a legacy v3 testnet run

1. Agree on a job ID, a specific C file, a fixed examples file, the breaker payout address
   and a private job-specific directory for exchanging requests and receipt hashes.
   Each validator keeps a trusted local copy of the C and examples outside the directory.
   V3 commits to the C hash only. Operator agreement on the examples matters.
2. Each operator runs the following command with their own local paths. Start without
   signing. The loop reads the contract and checks incoming requests every ten seconds.
   A validator needs local Rust and C compilation support. Use a sandboxed Linux host
   for untrusted submissions. A proposed command never goes to the shell.

```sh
python -m quench escrow-watch --job "$JOB_ID" --material examples/jobs/redis_crc16 \
  --mailbox "$MAILBOX" --breaker "$BREAKER_ADDRESS"
```

3. Testnet voting is opt-in. An operator needs an active, permitted validator on
   testnet 692, a linked test EVM address, and test gas. Each signing account must
   have only its own role in the existing local Quench EVM key store. Add
   `--sign validator` or `--sign validator_b` to that operator's command. Never share
   a wallet or store a key in the mailbox. A read-only observer needs no key.
4. The job driver runs separately with the customer, translator and breaker test EVM
   roles only. It still uses the existing permitted subnet hotkey to contact miners.
   For legacy jobs add `--escrow 0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd --mailbox "$MAILBOX"` to the usual `scripts/customer_job.py run` command.
   Without that flag, the driver retains its earlier scripted voting mode. Sharing the
   directory requires a trusted filesystem or external file synchronization. Exchange
   only the public `.request` and `.vote` files, with atomic writes and access controls.
   The driver waits up to 240 seconds per action and verifies receipts in quorum order.

## What validators enforce

- The escrow is pinned to v3 quorum 2 on EVM testnet chain 945. A signing worker uses
  the default testnet RPC. The customer cannot choose an arbitrary transaction or value.
- Each voter reads the current job, bonds and posted hashes. It checks the operator's
  approved material, checks all bond receipts, fetches the EVM block immediately after
  the last bond and derives 400 cases from that salt. This mode requires a fixed cohort.
  Additional late bonds invalidate the proposed salt or receipt set and halt voting.
- Each voter rebuilds the Rust, repeats the gate and hidden tests, and refuses proposals
  inconsistent with the result. Kill proposals require a replayed mismatch and the
  operator-approved payee. An audit kill must also reproduce in the deterministic audit
  within the audit window. The driver chooses which witnesses to forward. It cannot make
  an invalid witness pass, but it could withhold a valid one.
- The worker records intent locally before signing and stores the resulting transaction
  hash. A crash between these steps requires operator review of the account nonce,
  transaction status and on-chain vote before recovery. The local journal is separate
  from the mailbox. A timeout never falls back to the driver's keys.

The four historical v3 quorum-2 jobs used the owner's two validator keys and the original
scripted path. The new path has not been used to spend testnet funds. No signing worker
is enabled by default.
