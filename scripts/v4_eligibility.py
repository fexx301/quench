"""Read-only testnet preflight for Quench's existing role addresses. No wallet needed."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from eth_abi import encode, decode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import anchor, escrow_poller, job


def check(height=None):
    if int(anchor._rpc("eth_chainId", []), 16) != 945:
        raise ValueError("expected Bittensor EVM testnet")
    block = hex(height) if height is not None else anchor._rpc("eth_blockNumber", [])
    # Recover the actual payees and voters from the archived Redis job.
    record = json.loads((ROOT / "docs/jobs/redis_crc16.json").read_text())
    addresses = []
    for index in (10, 11, 3, 4):
        tx = record["txs"][index][1]
        receipt = anchor.read_transaction(tx, receipt=True)
        if (not receipt or receipt["transactionHash"] != tx or receipt["status"] != "0x1"
                or receipt["to"].lower() != job.ESCROW_V3_Q2.lower()):
            raise ValueError("unverified Redis role transaction")
        addresses.append(receipt["from"])

    lookup = "0x" + format(0x806, "040x")
    roles = {}
    for role, addr, expected in zip(("translator", "breaker", "validator", "validator_b"),
                                    addresses, (1, 2, 0, 3), strict=True):
        data = escrow_poller._sel("uidLookup(uint16,address,uint16)") + encode(
            ["uint16", "address", "uint16"], [692, addr, 64]).hex()
        reply = anchor._rpc("eth_call", [{"to": lookup, "data": data}, block])
        items, = decode(["(uint16,uint64)[]"], bytes.fromhex(reply[2:]))
        if len(items) != 1 or items[0][0] != expected:
            raise ValueError(f"{role} must have exactly one link to UID {expected}")
        roles[role] = dict(uid=expected, associated_at=items[0][1])
    artifact = ROOT / "contracts/out/V4EligibilityProbe.sol/V4EligibilityProbe.json"
    code = json.loads(artifact.read_text())["bytecode"]["object"]
    data = code + encode(["address"] * 4, addresses).hex()
    raw = anchor._rpc("eth_call", [{"data": data}, block])
    if decode(["uint16"] * 4, bytes.fromhex(raw[2:])) != (1, 2, 0, 3):
        raise ValueError("unexpected v4 role assignments")
    return dict(chain_id=945, netuid=692, block=int(block, 16), roles=roles)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block", type=int)
    opts = parser.parse_args()
    subprocess.run(["forge", "build", "--offline", "test/V4EligibilityProbe.sol"],
                   cwd=ROOT / "contracts", check=True, stdout=sys.stderr)
    print(json.dumps(check(opts.block), indent=2))
