"""Equal search allowances on deliberately faulty archived testnet submissions only."""
import argparse
import csv
import hashlib
import json
import random
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, fuzz, harvest, judge
from quench.tasks import hidden_inputs, make_task

TEAMS = {"single": ("hybrid",), "replicas": ("hybrid", "hybrid"),
         "specialists": ("symbolic", "fuzz"), "competition": ("hybrid", "symbolic", "fuzz")}


def targets():
    for file in sorted((ROOT / "docs/certificates").glob("*.json")):
        records = [json.loads(raw) for raw in json.loads(file.read_text())["records"]]
        by_id = {r["task_id"]: r for r in records}
        for r in records:
            for key in r["kills"]:
                if key == "canary":
                    source, rust = r, r["canary"]
                elif key.endswith(":4"):
                    source = by_id[key.split(":")[0]]
                    rust = source["translations"]["4"]["rust"]
                else:
                    continue
                task = make_task(source["family"], int(source["seed"]), staged=source.get("staged", False))
                yield r["task_id"] + "/" + key, task, rust


def search(mode, budget, seed, c, wasm, rust, corpus, tokens):
    t = time.monotonic()
    hit = None
    if mode != "fuzz":
        hit = harvest.find(c, wasm, rust, corpus, budget_s=budget if mode == "symbolic" else budget / 2)
    left = budget - (time.monotonic() - t)
    if not hit and mode != "symbolic" and left >= .05:
        hit = fuzz.find_divergence(c, wasm, left, seed, corpus, tokens, threads=1)
    elapsed = time.monotonic() - t
    if hit and elapsed <= budget:
        if judge.check_witness(c, wasm, *hit).code != judge.SEMANTIC_DIVERGENCE_CAUGHT:
            raise ValueError("invalid witness")
        return elapsed, hit[0].hex(), hit[1]
    return None


def benchmark(pool, budget, repeat, only=None):
    for name, task, rust in targets():
        if only and name not in only:
            continue
        c, wasm = build.compile_c(task.c_src), judge.admit_translation(rust)[1]
        if not wasm:
            raise ValueError(name)
        corpus = hidden_inputs(make_task(task.family, task.seed), 64, salt="breaker:" + name.split("/")[0])
        tokens = fuzz.constants(wasm, rust)
        for trial in range(repeat):
            seed = int.from_bytes(hashlib.sha256(f"{trial}/{name}".encode()).digest()[:4], "big")
            order = list(TEAMS)
            random.Random(seed).shuffle(order)
            for team in order:
                modes = TEAMS[team]
                jobs = [pool.submit(search, mode, budget / len(modes), seed + i, c, wasm, rust, corpus, tokens)
                        for i, mode in enumerate(modes)]
                hits = [(result, modes[i]) for i, j in enumerate(jobs) if (result := j.result())]
                (elapsed, hx, cap), winner = min(hits, default=(("", "", ""), ""))
                yield dict(target=name, family=task.family, trial=trial, team=team, allowance=budget,
                           winner=winner, seconds=elapsed, witness=hx, cap=cap)


def summarize(rows):
    results = {}
    for team in TEAMS:
        items = [r for r in rows if r["team"] == team]
        hits = [r for r in items if r["winner"]]
        ids = {r["target"] for r in hits}
        results[team] = dict(attempts=len(items), hits=len(hits), targets=len(ids),
                             exclusive=len(ids - {r["target"] for r in rows if r["team"] != team and r["winner"]}),
                             median_seconds=statistics.median(float(r["seconds"]) for r in hits) if hits else None,
                             budget_usd_per_hit=sum(float(r["allowance"]) for r in items)*.02/3600/len(hits) if hits else None)
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--budget", type=float, default=1.5)
    cli.add_argument("--repeat", type=int, default=3)
    cli.add_argument("--output", type=Path, default=Path("competition.csv"))
    cli.add_argument("--only", nargs="+")
    args = cli.parse_args()
    if args.budget < .3 or args.repeat < 1 or not fuzz.native_fuzzer_bin():
        cli.error("build engine/ in release mode, use --budget >= .3 and --repeat >= 1")
    rows = []
    with ProcessPoolExecutor(max_workers=3) as pool, args.output.open("w") as f:
        for row in benchmark(pool, args.budget, args.repeat, args.only):
            if not rows:
                writer = csv.DictWriter(f, fieldnames=list(row), lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
            f.flush()
            rows.append(row)
    print(json.dumps(summarize(rows), indent=2))
