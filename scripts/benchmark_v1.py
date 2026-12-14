"""Offline, fixed-work comparison on archived submissions and exact recorded prompts."""
import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, fuzz, judge, sandbox, translate
from scripts.one_shot import targets

PLAN = json.loads((ROOT / "docs/benchmark-v1.json").read_text())


def cases(strategy, examples):
    rng = random.Random(PLAN["seed"])
    for i in range(PLAN["cases_per_strategy"]):
        data, cap = rng.choice(examples)
        if strategy == "uniform":
            yield rng.randbytes(rng.randrange(257)), rng.randrange(257)
        elif strategy == "example_mutation":
            yield fuzz._mutate(rng, data, [b"\0", b"\xff"]), cap
        elif strategy == "boundary":
            yield (data, data[:-1], data+b"\0", data+b"\xff")[(i // 6) % 4][:4096], (
                0, 1, max(0, cap-1), cap, min(cap+1, 4096), 4096)[i % 6]
        else:
            raise ValueError(strategy)


def submissions():
    inputs = {n: (c, ex) for n, c, ex in targets()}
    for name in PLAN["jobs"]:
        rec = json.loads((ROOT / f"docs/jobs/{name}.json").read_text())
        c = rec["c_src"]
        ex = [(bytes.fromhex(h), cap) for h, cap in rec["examples"]]
        inputs.setdefault(name, (c, ex))
        for uid, rust in sorted(rec["translations"].items()):
            yield name, "archived-uid-"+uid, c, ex, rust
    for name in PLAN["one_shot"]:
        c, ex = inputs[name]
        for model in PLAN["models"]:
            prompt = dict(model=model, base=PLAN["provider"], messages=[
                dict(role="system", content=translate.CONTRACT),
                dict(role="user", content=f"Translate this C:\n```c\n{c}\n```")])
            key = hashlib.sha256(json.dumps(prompt, sort_keys=True).encode()).hexdigest()
            path = ROOT / f"recordings/llm/{key}.json"
            rust = translate._extract(json.loads(path.read_text())["content"]) if path.exists() else None
            yield name, model, c, ex, rust


def evaluate(c, examples, rust):
    if rust is None:
        return {"status": "missing_recording"}
    verdict, wasm = judge.admit_translation(rust)
    row = dict(status=verdict.code, rust_sha256=hashlib.sha256(rust.encode()).hexdigest())
    if wasm is None:
        return row
    cr, rr = sandbox.Runner(build.compile_c(c)), sandbox.Runner(wasm)
    for strategy in PLAN["strategies"]:
        stats = dict(traps=0, fuel=0, mismatches=0, first=None)
        for i, (data, cap) in enumerate(cases(strategy, examples), 1):
            a, b = cr.run(data, cap), rr.run(data, cap)
            if a.trapped:
                stats["fuel" if a.out_of_fuel else "traps"] += 1
            elif a.observable() != b.observable():
                stats["mismatches"] += 1
                stats["first"] = stats["first"] or i
        row[strategy] = stats
    return row


if __name__ == "__main__":
    for name, source, c, ex, rust in submissions():
        try:
            outcome = evaluate(c, ex, rust)
        except Exception as error:
            outcome = dict(status="error", detail=str(error)[:200])
        print(json.dumps(dict(job=name, source=source, **outcome)), flush=True)
