"""Read-only historical testnet staking simulations. No signing, accounts or deployment."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from eth_abi import encode, decode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import v5_cert

BLOCK = 8708853  # state immediately before close
GAS = 1_000_000


def simulate(code, block, rao, allowance, read=v5_cert.read):
    data = (
        code
        + encode(
            ["bytes32", "uint256", "uint256"],
            [bytes.fromhex(v5_cert.DEPLOYMENT["stake_hotkey"][2:]), rao, allowance],
        ).hex()
    )
    request = {"from": v5_cert.ROLES["breaker"], "data": data, "gas": hex(GAS), "value": hex(5 * 10**15)}
    raw = read("eth_call", [request, hex(block)])
    ok, before, after, used = decode(["bool", "uint256", "uint256", "uint256"], bytes.fromhex(raw[2:]))
    if before < rao * 10**9 or not 0 <= before - after <= rao * 10**9:
        raise ValueError("unexpected simulated balance")
    return dict(rao=rao, allowance=allowance, call_success=ok, debit_wei=before - after, call_gas=used)


def settlement(block, read=v5_cert.read):
    artifact = ROOT / "contracts/out/V51SettlementProbe.sol/V51SettlementProbe.json"
    code = json.loads(artifact.read_text())["bytecode"]["object"]
    data = code + v5_cert.DEPLOYMENT["stake_hotkey"][2:]
    request = {
        "from": v5_cert.ROLES["breaker"],
        "data": data,
        "gas": hex(4_800_000),
        "value": hex(34_802 * 10**12),
    }
    raw = read("eth_call", [request, hex(block)])
    fields = (
        "close_inner_gas",
        "flush_inner_gas",
        "pending_before",
        "pending_after",
        "debit_wei",
        "translator_credit",
        "first_breaker_credit",
        "second_breaker_credit",
    )
    return dict(zip(fields, decode(["uint256"] * len(fields), bytes.fromhex(raw[2:])), strict=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block", type=int, default=BLOCK)
    parser.add_argument("--settlement", action="store_true")
    args = parser.parse_args()
    subprocess.run(
        ["forge", "build", "--offline", "test/V5StakeProbe.sol", "test/V51SettlementProbe.sol"],
        cwd=ROOT / "contracts",
        stdout=sys.stderr,
        check=True,
    )
    if int(v5_cert.read("eth_chainId", []), 16) != 945:
        raise ValueError("expected testnet 945")
    artifact = ROOT / "contracts/out/V5StakeProbe.sol/V5StakeProbe.json"
    code = json.loads(artifact.read_text())["bytecode"]["object"]
    block = v5_cert.read("eth_getBlockByNumber", [hex(args.block), False])
    print(json.dumps(dict(chain_id=945, netuid=692, block=args.block, block_hash=block["hash"])), flush=True)
    if args.settlement:
        print(json.dumps(settlement(args.block)))
        return
    for amount in (300_000, 1_500_000, 1_800_000, 2_000_000, 2_100_000, 2_400_000, 2_700_000, 3_000_000):
        for limit in (200_000, 600_000) if amount in (300_000, 3_000_000) else (200_000,):
            print(json.dumps(simulate(code, args.block, amount, limit)), flush=True)


if __name__ == "__main__":
    main()
