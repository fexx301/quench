"""Matched translation trial. Offline by default. Paid mode needs an explicit ledger and key."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import judge, translate, spend
from quench.round import evaluate_translations
from quench.tasks import FAMILIES, make_task

MODELS = ("qwen/qwen4-35b-a3b", "deepseek/deepseek-v4-flash-0731")
FIRST = ["crc32", "inet_pton", "json_min"]
ORDER = FIRST + sorted(set(FAMILIES) - set(FIRST))
SEED = 206012


def run(pair):
    family, model, repair = pair
    task = make_task(family, SEED, staged=True)
    os.environ["QUENCH_LLM_MODEL"] = model
    messages = [{"role": "system", "content": translate.system_prompt()},
                {"role": "user", "content": f"Translate this C:\n```c\n{task.c_src}\n```"}]
    row = {"family": family, "model": model, "seed": SEED}
    feedback = translate.REC.parent / ("errors-" + hashlib.sha256(
        json.dumps([messages, model, os.environ["QUENCH_LLM_DIRECT"]]).encode()).hexdigest() + ".json")
    if repair:
        if not feedback.is_file():
            return dict(row, verdict="NO_COMPILE_REPAIR")
        # Only reuse a cached first reply. Never pay to re-create an earlier failure.
        previous = os.environ.get("QUENCH_LLM_REPLAY")
        os.environ["QUENCH_LLM_REPLAY"] = "1"
        try:
            first = translate._extract(translate._chat(messages))
        finally:
            if previous is None:
                os.environ.pop("QUENCH_LLM_REPLAY")
        report = json.loads(feedback.read_text())
        if hashlib.sha256(first.encode()).hexdigest() != report["digest"]:
            raise ValueError("recorded reply changed")
        messages.extend([{"role": "assistant", "content": f"```rust\n{first}\n```"},
                         {"role": "user", "content": report["errors"]}])
    started = time.monotonic()
    try:
        answer = translate._extract(translate._chat(messages))
    except urllib.error.HTTPError as exc:
        row["verdict"] = f"HTTP_{exc.code}"
    except spend.BudgetExceeded:
        row["verdict"] = "BUDGET_STOP"
    except (OSError, RuntimeError, KeyError, IndexError, ValueError) as exc:
        row["verdict"] = type(exc).__name__
        if str(exc).startswith("no recording"):
            row["verdict"] = "MISSING_RECORDING"
        elif str(exc).startswith("empty reply"):
            row["verdict"] = "EMPTY_REPLY"
    else:
        row["reply_seconds"] = round(time.monotonic() - started, 2)
        if not os.getenv("QUENCH_LLM_REPLAY"):
            row["verdict"] = "RECORDED"
            return row
        if not repair:
            verdict, wasm = judge.admit_translation(answer)
            if wasm is None:
                errors = judge.public_detail(verdict.detail, 1500)
                feedback.write_text(json.dumps({"digest": hashlib.sha256(answer.encode()).hexdigest(),
                    "errors": f"rustc rejected it ({verdict.code}):\n{errors}\nFix it."}))
        result = evaluate_translations(task, {1: answer}, "quench-priced-trial-v1")[1]
        row.update(verdict=result.verdict, accepted=result.survived_hidden, compiled=result.wasm is not None)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--repair", action="store_true", help="one repair of compiler failures after offline grading")
    parser.add_argument("--hints", action="store_true")
    parser.add_argument("--direct", action="store_true", help="request reasoning disabled")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=3)
    args = parser.parse_args()
    if args.start < 0 or args.count < 1:
        parser.error("invalid selection")
    path = args.directory.resolve()
    ledger = path / "trial.sqlite"
    os.environ.update(QUENCH_LLM_BASE="https://openrouter.ai/api/v1", QUENCH_LLM_MAX_TOKENS="8192")
    os.environ["QUENCH_LLM_DIRECT"] = "1" if args.direct else "0"
    os.environ["QUENCH_LLM_RUST_HINTS"] = "1" if args.hints else "0"
    if args.paid:
        if not os.getenv("QUENCH_LLM_KEY"):
            parser.error("missing QUENCH_LLM_KEY")
        os.environ.pop("QUENCH_LLM_REPLAY", None)
        os.environ.update(QUENCH_LLM_LEDGER=str(ledger), QUENCH_LLM_DAILY_USD="0.25",
                          QUENCH_LLM_TOTAL_USD="0.25")
    else:
        os.environ["QUENCH_LLM_REPLAY"] = "1"
    selection = ORDER[args.start:args.start + args.count]
    with concurrent.futures.ProcessPoolExecutor(max_workers=2, initializer=set_cache,
                                                initargs=(path,)) as pool:
        pairs = [(f, m, args.repair) for f in selection for m in MODELS]
        for row in pool.map(run, pairs):
            print(json.dumps(row), flush=True)
    if ledger.exists():
        with sqlite3.connect(ledger) as db:
            for item in db.execute("SELECT model,COUNT(*),SUM(actual),SUM(COALESCE(actual,reserved)) FROM attempts GROUP BY model"):
                print("model, requests, reported and charged micro-USD", item, file=sys.stderr)


def set_cache(path):
    translate.REC = path / "replies"


if __name__ == "__main__":
    main()
