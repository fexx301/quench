"""Read-only regression check of general v4 ballots against the archived Redis trial."""
from functools import lru_cache
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import anchor, v4_cert, v4_jobs, v4_votes
from quench.v4_jobs import require


def replay(read, export=None):
    folder = ROOT / "examples/jobs/redis_crc16"
    source = (folder/"live.c").read_text()
    examples = (folder/"examples.txt").read_text()
    control = (folder/"reference.rs").read_text().replace("to_be_bytes()", "to_le_bytes()")
    roster = json.loads((folder/"roster.json").read_text())
    plan = v4_jobs.plan(source, examples, roster, gas_per_tx=1000000, gas_price=10**10, ttl=v4_cert.TTL)
    r = json.loads((ROOT/"docs/jobs/redis_crc16_v4.json").read_text())
    txs = r["txs"]
    proposal = dict(job=0, escrow=v4_cert.ESCROW, idx=0, uid=1, proof=dict(commit=r["commit"], reveal=r["reveal"]),
                    nonce=r["nonce"], post=txs["post"], bond=txs["bond"], disclose=txs["disclose"])
    for action, prefix in (("acceptModule","accept"), ("attestCoverage","coverage")):
        proposal["action"] = action
        if action == "attestCoverage":
            proposal["responses"] = [dict(block=a["block"],uid=2,transcript=a["transcript"])
                                     for a in r["attempts"] if a.get("covered")]
        for i, role in enumerate(("validator","validator_b")):
            tx = read("eth_getTransactionByHash", [txs[prefix+"-"+role]])
            voter = roster["validators"][i]
            require(tx["from"].lower() == voter["address"].lower() and tx["to"].lower() == v4_cert.ESCROW.lower()
                    and int(tx["value"],16) == 0, "unexpected vote transaction")
            height = int(tx["blockNumber"],16)-1
            reviewer = v4_votes.Reviewer(v4_votes.snapshot(height,read), plan, v4_cert.RUNTIME, 0, source,
                                         examples, v4_cert.CALLER, control)
            payload, _ = reviewer.validate(proposal, voter["address"])
            require(payload == tx["input"].lower(), "vote does not match recorded transaction")
            if export and i == 0:
                export.mkdir(parents=True, exist_ok=True)
                (export / f"{action}.json").write_text(json.dumps(proposal, indent=2)+"\n")
                if action == "attestCoverage":
                    (export/"control.rs").write_text(control)
            print(f"UID {voter['uid']} {action} matched at block {height+1}", flush=True)


if __name__ == "__main__":
    @lru_cache(maxsize=512)
    def cached(method, encoded):
        return anchor._rpc(method, json.loads(encoded))

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="save reconstructed public proposals for quench v4-review")
    replay(lambda method, args: cached(method, json.dumps(args, sort_keys=True)), parser.parse_args().export)
