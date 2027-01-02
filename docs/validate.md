# Run a Quench validator on testnet

About ten minutes, no GPU, no AI key, no public address and no open port. Everything here is Bittensor **testnet**. Test TAO has no monetary value.

A small Linux machine (2 vCPU, 4 GB RAM) is enough. The validator only makes outbound connections to miners and the chain, compiles submissions inside a sandbox, runs deterministic WebAssembly checks and submits commit-reveal weights. Use Linux with `bubblewrap` — macOS has no compiler sandbox here, so do not run a validator against untrusted miners on a Mac. Use a fresh testnet wallet, not one that holds anything real.

## 1. Install

Install Python 3.11 to 3.14 (the Bittensor package does not support 3.15 yet), [rustup](https://rustup.rs) and `bubblewrap`.

```sh
git clone https://github.com/fexx301/quench && cd quench
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cargo build --manifest-path engine/Cargo.toml --release --locked --offline
cargo build --manifest-path prover/Cargo.toml --release --locked --offline
python -m quench replay
```

The last line downloads the newest anchored round and re-judges it on your machine without a wallet. If it passes, your compilers, sandbox and prover match ours.

### Check the sandbox

A validator compiles Rust from strangers, so make sure `bubblewrap` starts before contacting live miners:

```sh
bwrap --ro-bind / / --unshare-net true && echo "sandbox works"
```

Ubuntu 24.04 blocks unprivileged user namespaces by default. If you see an error, allow `bwrap` and try again:

```sh
printf 'abi <abi/4.0>,\ninclude <tunables/global>\nprofile bwrap /usr/bin/bwrap flags=(unconfined) {\n  userns,\n}\n' | sudo tee /etc/apparmor.d/bwrap
sudo apparmor_parser -r /etc/apparmor.d/bwrap
```

## 2. Register and get a validator permit

```sh
btcli wallet create -w quench-val -H val1
btcli subnets register --netuid 692 --network test -w quench-val -H val1
```

Miners and the relay only answer hotkeys that hold a **validator permit** on subnet 692. On testnet, staking a small amount of test TAO onto your hotkey is enough to qualify:

```sh
btcli stake add --netuid 692 --network test -w quench-val -H val1 --amount-tao 1
```

Need test TAO for registration or stake? Share your **public** coldkey and hotkey SS58 addresses in a [GitHub issue](https://github.com/fexx301/quench/issues) or the Quench channel — we can fund registration or delegate test TAO straight to your hotkey. Nobody from Quench will ever need your seed phrase, password or wallet files.

Wait one tempo if needed, then confirm your UID has a validator permit:

```sh
btcli subnets metagraph 692 --network test
```

Use a dedicated hotkey for validation — do not share a hotkey with a miner. The validator only signs with the hotkey, so you can keep the coldkey off the server and copy just the hotkey and `coldkeypub.txt`.

## 3. Rehearse one round

Run a single live round without submitting weights or EVM anchors, then verify the round log you just wrote:

```sh
python neurons/validator.py \
  --wallet quench-val --hotkey val1 \
  --network test --netuid 692 \
  --rounds 1 --no-anchor --no-weights \
  --log-dir rounds-ext

python -m quench verify rounds-ext --rejudge 1 --anchors 0
```

You should see translators commit and reveal, breakers answer and find the canary, and `quench verify` reproduce the scores cleanly.

## 4. Run continuously

Start the validator on a fixed clock slot so it does not collide with our two validators (which start at `:00` and `:30` past the hour):

```sh
python neurons/validator.py \
  --wallet quench-val --hotkey val1 \
  --network test --netuid 692 \
  --slot-period 3600 --slot-offset 900 \
  --no-anchor \
  --log-dir rounds-ext
```

- `--slot-period 3600 --slot-offset 900` runs once an hour at `:15` past the hour. Use `--slot-period 7200` for every two hours if you want lower CPU usage.
- `--no-anchor` skips optional EVM record anchoring, so you do not need an EVM key or test gas.
- Weights are sent via commit-reveal once every `101` blocks (the subnet's rate limit is `100`).
- Keep `rounds-ext/seed_secret` private: it holds the secret for your next round's task seed.

## 5. Check that it works

After a couple of epochs, inspect the metagraph:

```sh
btcli subnets metagraph 692 --network test
```

Your UID should show a recent `last_update` block and non-zero validator dividends once commit-reveal weights reveal on chain. Every round record is saved under `rounds-ext/<block>.json` and can be checked independently at any time with `python -m quench verify rounds-ext --anchors 0`.

## Optional: vote on paid escrow jobs

Emission validation above is everything needed to secure the live subnet. If you also want to participate in quorum-2 settlement of customer jobs on the Bittensor EVM testnet, see [jobs that run themselves](desk.md) and [independent escrow validation](independent-validation.md).

Questions, bugs, or test TAO requests: [GitHub issues](https://github.com/fexx301/quench/issues) or say hello in the Quench channel.
