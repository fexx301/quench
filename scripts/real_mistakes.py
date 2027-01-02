"""The mistakes nobody planted: translations by our honest AI miner that passed all 120 hidden tests, until a breaker found an input.

  python scripts/real_mistakes.py [--tests 2000]

Reads the rounds from the public record and runs both programs here. For each mistake it shows what the breaker sent, and how many
more tests of the hidden kind would have noticed. `python -m quench replay --block N` checks the same round against the chain.
One is from our second validator, whose rounds the website does not offer, so its programs are in docs/mistakes.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from quench import build, judge, replay, sandbox  # noqa: E402
from quench.tasks import hidden_inputs, make_task  # noqa: E402

FOUND = {8722380: 8722380, 8749980: 8749680, 8751180: 8751180, 8759280: 8758980, 8794074: 8793774}  # the round it was found in: the round it is from


def public(found: int, written: int) -> dict:
    with urllib.request.urlopen(f"{replay.DASHBOARD}/api/replay/{found}", timeout=60) as r:
        records = {rec["task_id"]: rec for rec in map(json.loads, json.load(r)["records"])}
    rec, (breaker, sent, *_) = records[str(written)], records[str(found)]["kills"][f"{written}:1"]
    cap = next(w[3] for w in records[str(found)]["witnesses"] if w[:3] == [breaker, f"{written}:1", sent])
    return {k: rec[k] for k in ("family", "seed", "staged")} | {"found": found, "breaker": breaker, "input": sent, "cap": cap, "rust": rec["translations"]["1"]["rust"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tests", type=int, default=2000)
    n, ok = ap.parse_args().tests, True
    kept = [json.loads(f.read_text()) for f in (ROOT / "docs/mistakes").glob("*.json")]
    for rec in sorted([public(*x) for x in FOUND.items()] + kept, key=lambda rec: rec["found"]):
        breaker, sent, cap = rec["breaker"], rec["input"], rec["cap"]
        task = make_task(rec["family"], int(rec["seed"]), staged=rec["staged"])
        c = sandbox.Runner(build.compile_c(task.c_src))
        rust = sandbox.Runner(judge.admit_translation(rec["rust"])[1])
        differ = lambda d, cap: c.run(d, cap).observable() != rust.run(d, cap).observable()  # noqa: E731
        ok &= differ(bytes.fromhex(sent), cap)
        print(f"round {rec['found']}, {rec['family']}: breaker {breaker} sent {bytes.fromhex(sent)!r}\n"
              f"    the C and the Rust {'differ' if differ(bytes.fromhex(sent), cap) else 'DO NOT DIFFER'} on it. "
              f"Of {n} more hidden tests, {sum(differ(*x) for x in hidden_inputs(task, n, salt='more'))} would have noticed", flush=True)
    return not ok


if __name__ == "__main__":
    sys.exit(main())
