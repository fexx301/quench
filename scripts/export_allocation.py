"""Build the public allocation fixture from local trial receipts, without provider calls."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import spend, translate
from quench.round import evaluate_translations
from quench.tasks import make_task

DOCS = ROOT / "docs"
BASE = "https://openrouter.ai/api/v1"


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def extract(folder, plan):
    # The two preliminary three-family trials occupy the first twelve ledger rows.
    # Match the remaining receipts by multiset, since parallel completion order varies.
    uri = (folder / "trial.sqlite").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        receipts = Counter(db.execute("SELECT model, reserved, actual FROM attempts WHERE id > 12"))
    with (DOCS / plan["csv"]).open() as table:
        trial = list(csv.DictReader(table))
    attempts = []
    for item in trial:
        model, family = item["model"], item["family"]
        task = make_task(family, plan["seed"], staged=True)
        messages = [{"role": "system", "content": translate.CONTRACT + translate.RUST_HINTS},
                    {"role": "user", "content": f"Translate this C:\n```c\n{task.c_src}\n```"}]
        for phase in ("first", "compile_repair"):
            status = item[phase]
            if status == "NO_COMPILE_REPAIR":
                continue
            identity = dict(model=model, base=BASE, messages=messages, reasoning={"enabled": False})
            key = digest(identity)
            reserve = spend.constrain(dict(model=model, messages=messages, max_tokens=8192), BASE)
            entry = dict(family=family, model=model, phase=phase, prompt_sha256=key,
                         reserved=reserve, reported=None, verdict=status)
            if status != "HTTP_429":
                record = json.loads((folder / "replies" / (key + ".json")).read_text())
                if record["model"] != model or record["base"] != BASE:
                    raise ValueError(f"wrong provider for {key}")
                rust = translate._extract(record["content"])
                result = evaluate_translations(task, {1: rust}, plan["admission_salt"])[1]
                if result.verdict != status:
                    raise ValueError(f"{family}/{model}/{phase}: expected {status}, got {result.verdict}")
                entry["reported"] = spend.micros(record["usage"]["cost"])
                entry["rust_sha256"] = sha256(rust.encode()).hexdigest()
                if result.survived_hidden:
                    entry["rust"] = rust
                if phase == "first" and item["compile_repair"] != "NO_COMPILE_REPAIR":
                    feedback = folder / ("errors-" + sha256(json.dumps([messages, model, "1"]).encode()).hexdigest() + ".json")
                    report = json.loads(feedback.read_text())
                    if report["digest"] != entry["rust_sha256"]:
                        raise ValueError("compiler feedback mismatch")
                    messages.extend([{"role": "assistant", "content": f"```rust\n{rust}\n```"},
                                     {"role": "user", "content": report["errors"]}])
            receipts[model, reserve, entry["reported"]] -= 1
            attempts.append(entry)
    if any(receipts.values()):
        raise ValueError(f"ledger mismatch: {[(key, n) for key, n in receipts.items() if n]}")
    return attempts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    data = extract(args.directory, json.loads((DOCS / "allocation-v1.json").read_text()))
    for row in data:
        print(json.dumps(row, sort_keys=True))
