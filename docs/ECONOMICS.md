# Economics and go-to-market

## Who pays, and for what

The buyer is a team that has to move C into Rust and needs evidence that the Rust does what the C
did. The pressure is public: US agencies (NSA in 2022, CISA in 2023, the White House ONCD in 2024) have urged a move to
memory-safe languages, and DARPA's TRACTOR program funds automated C-to-Rust translation. Tools like
c2rust produce `unsafe` Rust. An LLM produces safe-looking Rust with no guarantee attached.

Quench offers replayable evidence for safe Rust (`-F unsafe_code`) that matched the C on
the recorded tests and survived a break window in which anyone could take the translator's bond by
finding one input where they disagree.

**First customers:** parsers and decoders. These are the functions memory-safety bugs come from, and
they fit Quench's entry point (`bytes in → bytes out`): every family in this repo is one (LEB128, LZ77, INI, CSV, JSON, UTF-8, DEFLATE,
TLV, base64, printf formatting, an expression interpreter).

## Flow of value

| Flow | Source | Destination | Where |
|---|---|---|---|
| Job fee | Customer | Surviving translators split the fee after staking | `QuenchEscrow.close` |
| Buyback | 10% of the fee when staking succeeds | Staked into NetUID 692 through precompile 0x805 | `QuenchEscrow.close` (seen on chain: 0.003 τ of a 0.03 τ fee) |
| Translator bond | Translator | Back to the translator if it survives; to the breaker on a kill; to the customer on a reject | `QuenchEscrow` |
| Emissions | Subnet | Miners by validator weights: 60% of a round for its translations, 40% for proofs and the canary. What nobody earns is burned ([prices](MECHANISM.md#payouts)) | Yuma consensus; first paid at epoch 8616298. Burning and paid proofs started with scoring version 2 in round 8739630, December 25, 2026 |

Emissions bootstrap the market. They keep translators and breakers working on rotating tasks before
there are customers. Fees then add demand: a successful buyback turns part of the fee into subnet stake. If staking fails, the full fee remains available to survivors.

## Unit costs (measured on this prototype)

| Cost | Measured | Notes |
|---|---|---|
| Translator LLM call | ~600 output tokens per reply (mean of 64 recorded replies) | At Claude Haiku 5.5's $0.10 / $0.50 per M tokens via OpenRouter, an attempt is roughly $0.0005; the repair loop allows up to 4 |
| Validator judging, per translation | under 0.3 s including compile; 0.02 s for 120 hidden tests on a compiled module | `leb128` and the 200-line `calc` interpreter |
| Witness check | one WASM run of each side, fuel-metered | deterministic, so every validator gets the same answer |
| Escrow gas | 0.01480808 test TAO for v4 job 0 | [Ten testnet transactions](jobs/redis_crc16_v4.md#accounting), excluding deployment and funding |
| Breaker search over the window | 600 CPU-seconds (20 rounds x 10 s x 3 breakers) | the largest estimated cost, for active search |
| **All-in, per certified function** | **about $0.004 plus gas** at an assumed $0.02 per vCPU-hour | [`docs/throughput.md`](throughput.md), measured cold on recorded live translations |

Validation is cheap because no model is asked for an opinion: a verdict is two deterministic
WebAssembly runs, compared byte for byte. That's what lets the subnet scale. Adding validators means
more people re-running the same checks (`python -m quench verify` re-judges logged rounds), not more
judgment calls to reconcile.

Judging also scales with cores: each compile is its own `rustc` process, and 14 translations judge
in 0.4 s against 1.9 s one at a time. Breaker time is capped per round; past the cap, targets are
sharded so each still meets a breaker every round ([`docs/throughput.md`](throughput.md)).

**Beyond emissions:** any fee above the all-in cost pays for the work itself, before emissions, and
on a successful stake, 10% of it buys the subnet's own token. At a few dollars per function, the fee covers the per-job cost
several hundred times over.

## When fees can replace emissions

Per job, the variable cost is cents (above). What a miner really has to cover is a server running all
month. The live subnet's nine processes run on one Hetzner CX23 (2 vCPU, 4 GB) at **$7.09 a month**
(price shown on December 13, 2026), so this table assumes one such server per miner. It shows how many
paid jobs a month cover every miner's server from fees alone, after the 10% buyback. Fee levels are
proposals, not tested with buyers.

| Miners (translators + breakers) | Servers per month | Jobs/month at $5 | at $20 | at $50 |
|---|---|---|---|---|
| 10 | $71 | 16 | 4 | 2 |
| 50 | $354 | 79 | 20 | 8 |
| 200 | $1,418 | 316 | 79 | 32 |

Two limits on this table:

* It is a floor. It covers servers, not a margin or the miners' time.
* In v3 the fee after staking goes to surviving translators, and breakers earn from kills (the bond) and from
  emissions. Without emissions, a breaker facing good translators would earn little. The [v4 experiment](fee-market.md) reserves
  20% of paid fees for canary winners. The first [live v4 job](jobs/redis_crc16_v4.md) paid that share. At 50 miners and $5 per
  function, the model gives 171 jobs per month to cover an average breaker at a 1% error
  rate, or 178 with perfect translations. The table above ignores how revenue is split.

The [first v4 trial](jobs/redis_crc16_v4.md#accounting) used 0.01480808 test
TAO for ten escrow transactions, or 49.36% of the 0.03 test fee. That excludes
the funding transfer and one-time deployment. The simple estimates above do
not model this observed gas burden.

The [local settlement benchmark](settlement-gas.md) compares immediate
v4 withdrawals, pooled v4 withdrawals and the experimental v5 contract.
Savings depend on batch size and shared participants. The [live DNS batch](jobs/dns_batch_v5.md) used 55.2% more gas per function than V4 DNS job 2. It recorded zero staking debit. The [V5.1 repeat](jobs/dns_batch_v51.md) used 85.3% less settlement gas than V5, including the staking call. It required a separate 0.0018 test TAO top-up. The model below does not assume these savings generalize.

## Pricing (proposal, not tested with buyers)

Tied to the fees-vs-emissions table above ($5 / $20 / $50) and the variable cost estimate in
[`throughput.md`](throughput.md) ($0.0005 per LLM attempt + $0.0033 per 20 break rounds at 3 breakers
× 10 s/round and $0.02/vCPU-hr, excluding escrow gas).

| Tier | Fee / function | Break window | Min translator bond | Variable cost (before gas) |
|---|---|---|---|---|
| Standard | $5 | 20 break rounds (600 CPU-s) | 1× fee | ~$0.004 |
| Parser | $20 | 60 break rounds (1,800 CPU-s) | 1× fee | ~$0.011 |
| High-assurance | $50 | 180 break rounds (5,400 CPU-s) | 2× fee | ~$0.031 |

* Customers can also buy a re-open at any tier: post the same C again to put a certified translation
  back in front of breakers when new tools appear.
* Customers without TAO would pay via a hosted front end that takes card payment and posts the TAO
  escrow on their behalf (**planned, not built**).

These tiers describe proposed breaker search budgets. The deployed contract uses
block deadlines. The first five quorum-2 test jobs used 60 break blocks and 20 audit blocks,
with a 0.01 τ bond and 0.03 τ test fee. The proposed bond ratios and round counts have
yet to be tested with buyers.

## Go-to-market

1. **Open-source parsers first.** Run Quench over well-known C decoders and publish the certificates
   and any kills. The live subnet has covered six targets from musl v1.2.5 (commit `0784374d`),
   `fnmatch`, `dn_comp`, `dns_parse` and `ns_parse` (with `dn_skipname`) as escrow jobs, `dn_expand`
   and `inet_pton` as task families. The SipHash reference and [Redis CRC16](jobs/redis_crc16.md) bring the total to eight. Next,
   from the same pinned musl: `inet_aton.c`, `inet_ntop.c`, `ether.c`, `strverscmp.c`. Each fits the
   `bytes in → bytes out` entry point with a short wrapper.
2. **A CLI and CI step for teams already migrating.** `python -m quench translate file.c` gives a local
   translation and a local break attempt today; the GitHub Action ([`action.yml`](../action.yml),
   running in [`.github/workflows/verify-cert.yml`](../.github/workflows/verify-cert.yml)) verifies
   committed certificates in CI; the paid version posts the job to the subnet.
3. **Incubation or a validator partner** (Bitstarter is one example) as the path to mainnet: sandboxed
   Rust compilation (running on the server since Dec 13), a quorum from independent validators (quorum 2
   runs on testnet with the owner's two validators), mainnet subnet registration funding (192.40 τ on
   Dec 13, 2026 via `btcli subnets create-cost --network finney`), and more whole-program families.

## What is not proven yet

* No buyer has paid. Pricing is a proposal.
* Twelve individual jobs, two [DNS batches](jobs/dns_batch_v51.md) and one [job that ran by itself](desk.md#the-first-one-on-testnet) settled across [six testnet deployments](escrow-deployments.md).
  V2 ran the scripted example, fnmatch and dn_comp. Quorum-1 v3 ran fnmatch again.
  Quorum-2 v3 settled [dn_comp](jobs/dn_comp-q2.md), [dns_parse](jobs/dns_parse.md),
  [ns_parse](jobs/ns_parse.md) and [Redis CRC16](jobs/redis_crc16.md).
  V4 paid a [Redis CRC16 coverage fee](jobs/redis_crc16_v4.md) without a kill on the paid submission. [Jobs 1 and 2](jobs/v4-migration.md) and [job 5](jobs/picohttpparser_chunked_v4_run3.md) split the coverage fee between two breakers.
  Both accounts that voted on each admission and kill belong to the subnet owner.
  The deployed validators do not poll escrow jobs automatically.
* Real C codebases call libc and share state across files; Quench's entry point currently takes one
  self-contained `bytes → bytes` function. Twelve families are whole programs (interpreters, parsers,
  a DEFLATE decoder), and three are upstream code taken verbatim (musl's `dn_expand` and `inet_pton`,
  the SipHash reference), with shims for the few libc pieces they use. Multi-file code isn't handled yet.
