# Run a Quench miner on testnet

About ten minutes, no API key and no model bill. Everything here is Bittensor **testnet**. Test TAO has no monetary value.

A Linux machine at home is enough. Your miner asks for work by itself, so it needs no public address and no open port. It compiles code that other people wrote, inside a sandbox, and a spare machine or a small server is still the
safer place. A Mac works too, but has no such sandbox. On Windows you need WSL, which we have not tried. Use a new wallet, not one that holds anything real.

## 1. Install

Install Python 3.11 to 3.14 (the Bittensor package does not support 3.15 yet), [rustup](https://rustup.rs) and, on Linux, `bubblewrap`, which sandboxes the compiler.

```sh
git clone https://github.com/fexx301/quench && cd quench
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cargo build --manifest-path engine/Cargo.toml --release --locked --offline
cargo build --manifest-path prover/Cargo.toml --release --locked --offline
quench translate examples/add.c --fn add --candidate examples/add.rs --break-seconds 1
```

The last line should print `gate: ACCEPTED`. You now have everything working locally, with no wallet.

### Check the sandbox

A miner compiles code from strangers, so on Linux make sure that the sandbox really starts:

```sh
bwrap --ro-bind / / --unshare-net true && echo "sandbox works"
```

Ubuntu 24.04 does not let it start by default. If you see an error instead, allow it, then try again:

```sh
printf 'abi <abi/4.0>,\ninclude <tunables/global>\nprofile bwrap /usr/bin/bwrap flags=(unconfined) {\n  userns,\n}\n' | sudo tee /etc/apparmor.d/bwrap
sudo apparmor_parser -r /etc/apparmor.d/bwrap
```

## 2. Register

```sh
btcli wallet create -w quench-test -H miner1
btcli subnets register --netuid 692 --network test -w quench-test -H miner1
```

Registering cost 0.0005 test TAO on December 23, 2026, plus a small fee. If you have none, share your **public** coldkey address in the Quench channel and ask. Nobody from Quench will ever need your seed phrase, password or wallet files.

The miner signs with the hotkey only. You can create the wallet on your own computer and copy just the hotkey and `coldkeypub.txt` to the server.

## 3. Pick a role and start

**Breaker.** Search for one input where someone else's Rust and the original C disagree, or prove that there is none up to some length. The included miner does both, and goes on proving between rounds on one core.

```sh
python neurons/miner.py --role breaker --wallet quench-test --hotkey miner1 --relay
```

On a small machine, add `--workers 1 --no-idle`. It then uses one core, and only when it is asked.

**Translator.** Turn C into safe Rust. This version uses fixed rules, so it is free to run.

```sh
python neurons/miner.py --role translator --strategy rules --wallet quench-test --hotkey miner1 --relay
```

Run one role per hotkey.

**What the relay does.** With `--relay`, your miner connects to a server of ours, and that passes on what the validators ask. Both ends sign, so the relay can't change a request or an answer, but whoever runs it can read them and hold
them up. On the chain, your miner has the relay's address. If your machine has a public address and an open port, you can do without it: put `--port 8091 --ip YOUR_PUBLIC_IP` in place of `--relay`.

## 4. Check that it works

The miner says `connected to the relay`. Rounds start on the hour and at half past. After the next one, look for your UID under Miners on the [dashboard](https://quenchai.duckdns.org). Without the relay, if nothing arrives, check that the
port is open from outside.

## What earns more

- Breaking a translation pays exactly what its author loses. The included search is the one everyone has, so better ideas win.
- **Proving pays when there is nothing to break.** Ten input lengths from 1 to 64 bytes pay once each, to the first valid proof, from a translation's second round on. So you have an hour to find it. On most live tasks the included prover stops between 2 and 8 bytes, so the longer lengths are open. A faster prover, or more hours on the same one, earns directly. [How proofs work](proofs.md).
- Translators are paid once their Rust survives 20 rounds, and [faster, smaller Rust earns more](quality.md). The free rules score low. A model or a better translator scores higher.
- Identical compiled answers share one reward, so running a plain copy earns little.

Questions and bugs go to [GitHub issues](https://github.com/fexx301/quench/issues) or the Quench channel. To run a validator, read [this guide](independent-validation.md) and say hello first.
