"""Build a cost comparison from the two verified testnet batches, including the flush."""

from decimal import Decimal
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import dns_batch as dns, v5_cert
from quench.v4_jobs import require


def tao(amount):
    return format(Decimal(amount) / 10**18, "f")


def report(original, revised):
    require(
        v5_cert.profile(original) is v5_cert.ORIGINAL and v5_cert.profile(revised) is v5_cert.POOLED,
        "wrong comparison arms",
    )
    for r in (original, revised):
        v5_cert.offline(r)
    for key in ("c_root", "rust_root", "modules", "caller", "hotkeys", "payees"):
        require(original[key] == revised[key], "comparison material changed: " + key)
    require(original["salt"] != revised["salt"], "expected separate trials")
    old, new = original["settlement_gas"], revised["settlement_gas"]
    drop = 100 * (old - new) / old
    topup = v5_cert.POOLED.values["flush"]
    reserved = 3 * dns.FEE // 10
    settlement_cost = sum(
        revised["gas"][k] * int(revised["receipts"][k]["effectiveGasPrice"], 16)
        for k in v5_cert.POOLED.steps[2:]
    )
    rows = [
        f"""# V5.1 DNS comparison on Bittensor testnet

[Batch 0 on V5.1](dns_batch_v51.json) used **{new:,} settlement gas** including the separate staking call, {abs(drop):.1f}% {"less" if drop >= 0 else "more"} than [batch 0 on V5](dns_batch_v5.md). Both used the same three DNS functions, Rust submissions, compiled modules, validator accounts, breaker keys and payout recipients. Each used a different bond block to seed 1,200 checks. Quench operated all roles.

## Gas per transaction

| Step | V5 | V5.1 |
|---|---:|---:|"""
    ]
    for name in v5_cert.POOLED.steps[2:]:
        rows.append(f"| {name} | {original['gas'].get(name, 0):,} | {revised['gas'][name]:,} |")
    rows.append(f"""| **Settlement total** | **{old:,}** | **{new:,}** |
| Average per function | {old / 3:,.1f} | {new / 3:,.1f} |
| Deployment, excluded | {original["gas"]["deploy"]:,} | {revised["gas"]["deploy"]:,} |
| Wallet funding, excluded | {original["gas"]["fund"]:,} | {revised["gas"]["fund"]:,} |

This comparison counts nine transactions for V5 and ten for V5.1. It includes all three withdrawals on each contract. The EVM gas price was 10 gwei. V5.1 settlement cost {tao(settlement_cost)} test TAO, or {settlement_cost / (3 * dns.FEE):.2f} times the small test fee. The entire V5.1 EVM run cost {tao(revised["gas_wei"])} test TAO including deployment and funding. A separate native transfer, testnet extrinsic 8711986-0006, moved 0.05 test TAO between Quench wallets and incurred a 0.000110409 test TAO fee.

The V5 close was unusually expensive. The result measures these two runs, not an expected percentage saving on arbitrary jobs. The second deployment also changed the relayer for the coverage vote. No model was asked to translate the sources again.

## What happened to the fee

The translator received {tao(revised["paid"][v5_cert.ROLES["translator"]])} test TAO including the 0.03 returned bond. Both breakers received 0.0003 each. The contract reserved {tao(reserved)} from the combined 0.003 fee. The operator separately contributed **{tao(topup)}** to reach a total stake of **{tao(topup + reserved)}**. Most of that stake came from the operator. Neither profitability nor fee-only sustainability follows from this trial.

The staking call is separate from closing the job. The [local seven-batch rehearsal](../v51-local.json) shows how reserves can accumulate without a top-up. The funded comparison used one batch and an explicit top-up. V4 remains the general job default.

## Receipts

| V5.1 step | Block | Explorer |
|---|---:|---|""")
    for label in v5_cert.POOLED.steps:
        h = revised["transactions"][label]["hash"]
        block = int(revised["receipts"][label]["blockNumber"], 16)
        rows.append(f"| {label} | {block} | [{h[:12]}…](https://evm-testscan.dev.opentensor.ai/tx/{h}) |")
    rows.append("""
## Reproduce

From an installed Quench checkout, run

```sh
python -m quench check-cert docs/jobs/dns_batch_v51.json
python -m quench check-cert docs/jobs/dns_batch_v51.json --anchor
python scripts/v51_report.py
```

The anchored command requires access to public historical chain state. No command above loads signing keys, sends transactions or calls a model. The six signed breaker responses concern deliberately simple controls and do not establish equivalence.
""")
    return "\n".join(rows)


if __name__ == "__main__":

    def load(version):
        return json.loads((ROOT / "docs/jobs" / f"dns_batch_v{version}.json").read_text())

    print(report(load("5"), load("51")), end="")
