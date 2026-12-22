"""Pinned DNS V5.1 comparison. Default is read-only. No native transfers or LLM calls."""

import argparse
import fcntl
import json
from pathlib import Path
import sys

from eth_utils import keccak

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import v5_dns as base
from quench import dns_batch as dns, v5, v5_cert
from quench.v4_jobs import require

FOLDER = ROOT / ".cache/v51-dns"
INIT = "07ce521a904542f0b6386c57570f8b6fe353b2e42e8faaf9c4e47ba154336565"
RUNTIME = "e93edf53db2cb9a73e0a86def447e2e5b082a1b1cdb9d30a1148ab6fb90efa98"
TOP_UP = 18 * 10**14


class Candidate(base.Live):
    gas_limit = 60 * 10**15
    version = "5.1"

    def __init__(self):
        base.roles(self.rpc)
        self.addresses = base.ADDRESSES
        self.path = FOLDER / "state.json"
        require(self.path.is_file(), "original pilot journal required, do not redeploy")
        self.state = json.loads(self.path.read_text())
        require(
            self.state["escrow"] == v5_cert.POOLED.escrow
            and self.state["transactions"]["deploy"]["hash"] == v5_cert.POOLED.deployment["transaction"],
            "wrong deployment",
        )
        require(self.state["version"] == self.version, "wrong journal")
        self.receipts = {}
        self.cost = 0

    def validate_intent(self, label, role, target, value, payload):
        require(
            label != "deploy" and self.state.get("escrow") == v5_cert.POOLED.escrow, "unapproved deployment"
        )
        expected, values = v5_cert.POOLED.payers, v5_cert.POOLED.values
        require(
            label in expected and role == expected[label] and value == values.get(label, 0),
            "unapproved transfer",
        )
        require(
            target == (self.addresses["customer"] if label == "fund" else self.state["escrow"]),
            "wrong recipient",
        )
        require(self.state["runtime"] == RUNTIME, "wrong runtime")
        if label == "flush":
            require(payload == v5.encode_call("flushStake()"), "wrong flush")
        if label == "fund":
            require(payload == "0x", "unexpected funding data")

    def flush(self):
        contract = self.state["escrow"]
        if "flush" not in self.state["transactions"]:
            pending = int(base.call(self.rpc, contract, "pendingStakeWei()"), 16)
            require(
                pending == 3 * dns.FEE // 10 and pending + TOP_UP == 2_100_000 * 10**9, "unexpected shortfall"
            )
        self.send("flush", "breaker", contract, v5.encode_call("flushStake()"), TOP_UP)
        require(int(base.call(self.rpc, contract, "pendingStakeWei()"), 16) == 0, "stake still pending")


def run(confirm):
    chain = Candidate()
    code = base.creation(chain.version)
    require(keccak(hexstr=code).hex() == INIT, "unapproved creation")
    account = chain.addresses["breaker"]
    runtime = chain.rpc("eth_call", [{"from": account, "data": code}, "latest"])
    require(keccak(hexstr=runtime).hex() == RUNTIME, "runtime changed")
    if not confirm:
        return
    dns.material()
    chain.deploy()
    require(chain.state["runtime"] == RUNTIME, "wrong code")
    for sig, expected in [("minStakeRao()", 2_100_000), ("STAKE_GAS()", 200_000)]:
        require(int(base.call(chain.rpc, chain.state["escrow"], sig), 16) == expected, sig)
    chain.send("fund", "breaker", chain.addresses["customer"], "0x", base.FUND)
    base.settle(chain)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--confirm-testnet", action="store_true", help="only resume the original journal")
    actions.add_argument("--export", action="store_true", help="verify and save the completed public record")
    args = parser.parse_args()
    FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (FOLDER / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.export:
            record = v5_cert.archive(json.loads((FOLDER / "state.json").read_text()), v5_cert.POOLED)
            base.observer.atomic(ROOT / "docs/jobs/dns_batch_v51.json", record)
        else:
            run(args.confirm_testnet)
