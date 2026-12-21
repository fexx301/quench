"""Generate the DNS settlement report from the verified V5 and V4 certificates."""

import json
from decimal import Decimal
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import dns_batch as dns, v4_replay, v5_cert
from quench.v4_jobs import require


def tao(wei):
    return format(Decimal(wei) / 10**18, "f")


def report(record):
    v5_cert.offline(record)
    v4 = json.loads((ROOT / "docs/jobs/dns_multi_v4.json").read_text())
    v4_replay.offline(v4)
    c, rust, _ = dns.material()[1]
    require(
        v4["plan"]["c_sha256"] == dns.sha(c).hex() and v4["sources"]["1"] == dns.sha(rust).hex(),
        "different DNS reference",
    )
    baseline = sum(int(v4["receipts"][t["tx"]]["gasUsed"], 16) for t in v4["transactions"].values())
    gas = record["settlement_gas"]
    increase = 100 * (gas / (3 * baseline) - 1)
    paid = record["paid"]
    fee = 3 * dns.FEE
    bond = 3 * dns.BOND
    debit = bond + fee - sum(paid.values())
    settlement = sum(
        record["gas"][k] * int(record["receipts"][k]["effectiveGasPrice"], 16) for k in v5_cert.STEPS[2:]
    )
    per_role = {k: 0 for k in ("translator", "breaker", "breaker2", "customer")}
    for label in v5_cert.STEPS[2:]:
        per_role[v5_cert.PAYER[label]] += record["gas"][label] * int(
            record["receipts"][label]["effectiveGasPrice"], 16
        )
    lines = [
        f"""# Three DNS functions settled in a single V5 batch

On December 21, 2026, [QuenchEscrow V5](https://evm-testscan.dev.opentensor.ai/address/{record["escrow"]}) on Bittensor EVM testnet chain 945 settled batch 0 in **nine escrow transactions**. Quench operated the customer, both validators and all miners on subnet 692. This was a testnet demonstration using existing code. No outside customer paid for it.

## What changed

The [DNS crate](../../migrations/quench-dns/) packages the Rust already submitted by UID 1 in three separate v3 jobs. V5 bonded the same sources together, in order, under one fresh commitment. No model generated new code during the batch. Each function had a separate decision bit and all three passed.

| Slot | Original job | Example inputs | V5 comparison cases |
|---|---|---:|---:|"""
    ]
    for i, (name, (_, _, examples)) in enumerate(zip(dns.NAMES, dns.material(), strict=True)):
        lines.append(f"| {i} | [{name}]({name}.md) | {len(examples)} | 400 |")
    lines.append(f"""
Block {int(record["receipts"]["bond"]["blockNumber"], 16)} seeded a second corpus. The original and new sets contain 2,400 checks across 2,200 distinct function, input and capacity combinations. Agreement on these cases does not prove equivalence.

Two local processes rebuilt the inputs and signed typed votes with separate validator accounts (UIDs 0 and 3). The relay submitted both votes together. The registered breakers, UIDs 2 and 5, returned six signed responses. Each assignment included a deliberately simple constant-return control separate from the paid translation. Both breakers caught the control on all three tasks. That demonstrates the verification and payment path. It does not establish search depth or an advantage over a centralized service.

## Settlement and costs

| Item | Test TAO |
|---|---:|
| Three customer fees combined | {tao(fee)} |
| Refundable translator bond | {tao(bond)} |
| Translator withdrawal including bond | {tao(paid[v5_cert.ROLES["translator"]])} |
| UID 2 coverage withdrawal | {tao(paid[v5_cert.ROLES["breaker"]])} |
| UID 5 coverage withdrawal | {tao(paid[v5_cert.ROLES["breaker2"]])} |
| Actual staking debit | {tao(debit)} |
| Gas for nine settlement transactions | {tao(settlement)} |
| Gas including deployment and funding transfer | {tao(record["gas_wei"])} |

The one-time 0.004 test TAO funding transfer moved existing funds between Quench wallets. The original 0.05 test TAO ceiling stopped the close before broadcast. The operator resumed with a 0.125 cap. A separate native transfer (testnet extrinsic 8708850-0006) moved 0.08 test TAO to the relay wallet and incurred a 0.000110409 test TAO native fee, excluded from the EVM gas column. Settlement gas was {100 * settlement / fee:.1f}% of the deliberately small test fee. The two breaker accounts also relayed transactions. Their gross payouts do not represent profit.

| Role | Settlement gas paid in test TAO |
|---|---:|""")
    for role, cost in per_role.items():
        lines.append(f"| {role} | {tao(cost)} |")
    lines.append(f"""
The batch used **{gas:,} gas** or **{gas / 3:,.1f} per function**. For context, [V4 DNS job 2](dns_multi_v4.json) used {baseline:,} gas in eleven escrow transactions for the same C and Rust as slot 1. V5 used **{increase:.1f}% more gas** per function relative to that one-job reference. The comparison excludes deployment and wallet funding. Two other functions shared the batch overhead and the terms differed. This compares the recorded batch with one historical job. The other two slots have no matched V4 runs.

The close consumed {record["gas"]["close"]:,} gas ({100*record["gas"]["close"]/gas:.1f}% of settlement gas). It recorded zero stake debit, so the translator received 80% of the fee plus the returned bond. The contract catches a failed staking call and leaves the undebited share available for payout. The receipt alone cannot identify the cause of the zero debit. Do not extrapolate local gas savings to this deployment.

## Receipts

| Step | Block | Gas | Explorer |
|---|---:|---:|---|""")
    for label in v5_cert.STEPS:
        h = record["transactions"][label]["hash"]
        block = int(record["receipts"][label]["blockNumber"], 16)
        lines.append(
            f"| {label} | {block} | {record['gas'][label]:,} | [{h[:12]}…](https://evm-testscan.dev.opentensor.ai/tx/{h}) |"
        )
    lines.append("""
## Reproduce

Run from a Quench checkout with the pinned toolchain. The [certificate](dns_batch_v5.json) refers to committed source material. The first command checks the submitted programs, signatures, receipts and ledger offline. The second also queries the testnet. Neither sends a transaction.

```sh
python -m quench check-cert docs/jobs/dns_batch_v5.json
python -m quench check-cert docs/jobs/dns_batch_v5.json --anchor
python scripts/v5_report.py
```

V4 remains the default for new customer jobs. The V5 pilot supports this fixed DNS batch. The signed reply times and return blocks are observations by the coordinator. The anchored replay verifies the assignment block hashes and contract receipts, not the exact instant a miner began work.
""")
    return "\n".join(lines)


if __name__ == "__main__":
    print(report(json.loads((ROOT / "docs/jobs/dns_batch_v5.json").read_text())), end="")
