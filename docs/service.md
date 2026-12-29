# Buy a check

Send your C and the safe Rust that is meant to replace it. About half a minute later you know whether they differ, and you have a signed
report to show for it. A check costs **$0.10**, for now in testnet credit, which is not real money. A request we cannot work on, such as Rust that does not compile, costs nothing.

You pay in [gamma](https://www.bittensor.com/docs/guides/gamma), Bittensor's dollar credit for a subnet's services. Everything here is
**testnet**, where TAO has no value.

```bash
# once: a new hotkey for paying, and some credit on it. 0.01 test TAO makes about $1.70
btcli wallet new-hotkey -H checker
btcli gamma mint  --netuid 692 --hotkey checker --amount-tao 0.01 --network test
btcli gamma spend --netuid 692 --service-hotkey 5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ --amount-gamma 1 -H checker --network test

# for each check
jq -n --rawfile c yours.c --rawfile rust yours.rs '{c: $c, rust: $rust, function: "your_function"}' > ask.json
btcli --json service call --netuid 692 --network test -H checker --inputs @ask.json check-translation > report.json
btcli service balance --netuid 692 --network test -H checker
```

Your C can be a single function with a [simple signature](operators.md), or a job made by [`quench extract`](extract.md) from a larger
project. Add `"examples": [["00ff", 4096]]`, pairs of hex input and output capacity, to show what real inputs look like. They make the check
much better.

## What you get

| In the report | |
|---|---|
| `verdict` | `held`: no difference found. `broken`: here is an input where the two differ |
| `witness` | That input, and what each side did with it |
| `proven_bytes`, `proof` | The Rust does exactly what the C does on **every** input up to this length, with the proof |
| `tests` | How many hidden tests ran, chosen anew for your request |
| `c_sha256`, `rust_sha256`, `signature` | Which two files it is about, signed by our hotkey |

**Whoever you show it to can check it alone:**

```bash
python -m quench check-report report.json yours.c yours.rs
```

That verifies the signature and the files, then runs the breaking input or replays the proof on their machine.

## What it is not

- **Beyond `proven_bytes` it is evidence, not proof.** Half a minute of attack finds many mistakes, not all.
- **It does not ask the miners.** The check runs on Quench's own server with the validators' tests, fuzzer and prover. To have miners write the
  Rust, or compete to break yours for a bounty, [post a job](desk.md).
- **No floating point in proofs.** Tests and attacks still cover it.
- It runs one check at a time and says `busy` otherwise. Requests go up to 700 KB.

## Where the money goes

Making gamma buys this subnet's alpha and burns it, and spending gamma destroys it. Nobody at Quench receives TAO for a check. What a
customer pays makes the alpha scarcer that miners and validators earn, so the subnet's income does not depend on emissions alone.
