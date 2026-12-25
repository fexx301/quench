# Jobs that run themselves

Until now every escrow job was driven by a script that held all the keys. [`quench/desk.py`](../quench/desk.py) replaces it: after the customer
posts, each role watches the chain, does its own next step when it is due, and looks again. Any of them can stop and restart at any time.

| Role | What it does by itself | Needs gas |
|---|---|---|
| Customer | Posts a batch of functions with one fee, and puts the C and the examples on the public board | yes, once |
| Translator | Bonds, publishes its Rust, sends the validators' review, closes the batch and withdraws | yes |
| Breakers | Answer the validators' signed requests, then send a kill, or the coverage that pays them | yes |
| Validators | Test, search and sign. They earn nothing from a job | a little, and rarely |

Whoever is paid by a step sends its transaction. Two steps pay nobody, and a validator sends those: a bug that its own audit found, and a
review that a translator keeps back because it rejects the work. If one validator goes silent, the other takes over. Small earnings stay in the contract until they are worth ten times the gas of
withdrawing them.

**The search.** Validators ask every breaker four times in the break window. Next to each function they put a control: the paid Rust with one
small slip in it, new for every search and derived from a block that nobody could foresee. A breaker is paid for coverage if it caught the
control in every function. That shows that it searched, not that it searched well.

**The board** is a folder behind the dashboard. It has no accounts and needs no trust. It keeps a job only if it matches the hash the
customer posted on chain, Rust only if it matches what the translator disclosed, and a vote only if a registered validator signed it.
Each visitor may write 40 times a minute, so nobody can use up the board for the others.

**One bad participant cannot hold up a job.** A breaker whose answer makes no sense earns nothing and costs the others nothing. A vote with
made-up evidence is skipped. Tests play both ([`tests/test_desk.py`](../tests/test_desk.py)). Money still needs two validators that agree, so
two that collude, or one that stays away when there are only two, can still stop a payout.

## Run it

```bash
python -m quench extract src/packet.c parse_header -o job                      # or write job.c yourself
python neurons/desk.py post job/job.c job/examples.txt --fee 0.003 --key keys.json#customer
python neurons/desk.py translator --key keys.json#translator
python neurons/desk.py breaker    --key keys.json#breaker
python neurons/desk.py validator  --key keys.json#validator --wallet W --hotkey H --turn 1
```

Try the whole thing without a wallet, on a chain that lives only on your machine (needs [Foundry](https://getfoundry.sh)):

```bash
python scripts/desk_rehearse.py --functions 3
python -m pytest -q tests/test_desk.py
```

## What it costs

It settles on [QuenchEscrow V5.1](v51-staking.md), which takes up to 32 functions in one batch and pays them with one closing transaction.

| Local rehearsal, real contract code | Gas per function | At 10 gwei and $171 per TAO |
|---|---:|---:|
| One function in the batch | 1,043,363 | $1.78 |
| Three functions in the batch | 371,205 | $0.63 |
| For comparison: the driver script on V4, on testnet | about 1,630,000 | $2.79 |

**The fee has to be higher than that.** The 0.003 TAO in the examples is about $0.51, enough to try it on a testnet and not to pay anyone for real. A
fee of 0.03 TAO, about $5, covers the gas of a single function. The subnet's tenth is staked once 0.0021 TAO have come together.

## Limits

- Everything on this page has run on a local chain only, with every role on one machine. It has not settled a testnet job yet.
- The board is one server, run by Quench. If it is down, jobs wait. A role can be pointed at another board with `--board`.
- A validator that signs without searching is not caught by the contract. The other validator's search and the breakers' coverage are what
  protects the customer.
