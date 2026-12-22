"""Seven consecutive local DNS settlements on disposable Anvil, with no provider key."""

import contextlib
import json
from pathlib import Path
import sys
from eth_utils import to_checksum_address

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import dns_batch as dns
from quench.v4_jobs import require
from scripts.settlement_gas import Bench
from scripts.v5_dns import Local, STAKE, anvil, settle

FLOOR_RAO = 2_100_000
RESERVE = 3 * dns.FEE // 10


def run(rpc):
    require(int(rpc("eth_chainId", []), 16) == 31337, "local Anvil only")
    bench = Bench(rpc, 51, stake_key=bytes.fromhex(STAKE[2:]), floor_rao=FLOOR_RAO)
    results = []
    for batch in range(7):
        local = Local(rpc, bench=bench)
        with contextlib.redirect_stdout(sys.stderr):
            state = settle(local)
        require(state["batch"] == batch, "unexpected batch number")
        expected = {
            local.addresses["translator"]: 3 * dns.BOND + 7 * RESERVE,
            local.addresses["breaker"]: RESERVE,
            local.addresses["breaker2"]: RESERVE,
        }
        require(
            state["paid"] == {to_checksum_address(k): v for k, v in expected.items()},
            "wrong withdrawal amounts",
        )
        pending = int(bench.call("pendingStakeWei()"), 16)
        balance = int(rpc("eth_getBalance", [bench.escrow, "latest"]), 16)
        require(pending == balance == (batch + 1) * RESERVE, "unreconciled balance")
        results.append(
            dict(batch=batch, gas=state["gas"], pending_wei=pending, settlement_gas=state["settlement_gas"])
        )
    require(pending == FLOOR_RAO * 10**9, "stake floor not reached")
    return dict(
        chain_id=31337,
        functions=21,
        version="5.1",
        floor_rao=FLOOR_RAO,
        deployment_gas=bench.deploy,
        batches=results,
        settlement_gas=sum(r["settlement_gas"] for r in results),
    )


if __name__ == "__main__":
    with anvil() as rpc:
        print(json.dumps(run(rpc), indent=2))
