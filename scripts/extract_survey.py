"""How much real C can become a job? Runs quench/extract.py over checkouts of C projects.

  python scripts/extract_survey.py CHECKOUTS [--json out.json]
  python scripts/extract_survey.py out.json          # print the tables of docs/extract.md again

CHECKOUTS holds one Git checkout per project, named owner_name. docs/extract-survey.tsv has the commits.

Counts every function of library code with at least two branches and 60 to 4,000 syntax tree nodes. Each one either becomes a
job that compiles alone, is defined on simple inputs, tells them apart and minds its own memory, or gets a reason why not.
The older rules (scripts/unseen.py) are applied to the same functions for comparison, and counted when the job also has at
least 20 different answers, which they required.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import extract  # noqa: E402
from scripts import unseen  # noqa: E402


PROJECTS: dict = {}  # one per worker, for the checkout it is on


def reason(e: Exception) -> str:
    """The kind of refusal, without the names in it."""
    text = str(e)
    for pattern, kind in ((r"which is not in this", "uses something outside the project"), (r"differently|too much of", "spread over files that clash"), (r"callback|\(\*\)|\(", "takes a callback"), (r"variable arguments", "variable arguments"),
                          (r"does not compile", "does not compile alone"), (r"undefined, or runs", "undefined on most simple inputs"),
                          (r"nearly the same", "too few distinct answers"), (r"outside its arguments", "looks outside its arguments"),
                          (r"union|unnamed", "uses a union"), (r"has type|returns|array type", "needs a type we cannot build")):
        if re.search(pattern, text):
            return kind
    return text[:60]


def survey(task):
    repo, base, path = task
    rows = []
    try:
        if base not in PROJECTS:
            PROJECTS.clear()
            PROJECTS[base] = extract.Project(Path(base))
        source = PROJECTS[base].file(Path(base) / path)
    except (extract.Unsupported, subprocess.TimeoutExpired, RecursionError) as e:
        return [dict(repo=repo, path=str(path), function=None, new=str(e)[:80])]
    typedefs = {k: v for k, v in source.types.items()}
    own = set(re.findall(r"\b([A-Za-z_]\w*)\s*\(", (Path(base) / path).read_text(errors="replace")))
    for name, d in source.bodies.items():
        if name not in own or name in ("main", "target") or name in extract.LIBRARY or name in extract.PROVIDED:
            continue
        tally = collections.Counter()
        unseen.count(d, tally)
        branches = sum(tally[k] for k in ("IfStmt", "ForStmt", "WhileStmt", "DoStmt", "ConditionalOperator", "SwitchStmt"))
        if branches < 2 or not 60 <= sum(tally.values()) <= 4000:
            continue
        try:
            old = not d.get("variadic") and bool(unseen.plan([x for x in d["inner"] if x["kind"] == "ParmVarDecl"], d["type"]["qualType"].split("(")[0], typedefs))
        except Exception:
            old = False
        began, why = time.time(), ""
        try:
            made = extract.make(source, name)
            new = "job"
        except (extract.Unsupported, RecursionError, subprocess.TimeoutExpired) as e:
            new, why = reason(e), str(e)
        except Exception as e:
            new = f"error {type(e).__name__} {str(e)[:60]}"
        rows.append(dict(repo=repo, path=str(path), function=name, nodes=sum(tally.values()), old=old and new == "job" and made["answers"] >= 20, new=new, why=why,
                         seconds=round(time.time() - began, 1), c=made["c"] if new == "job" else None,
                         examples=[[x.hex(), cap] for x, cap in made["examples"]] if new == "job" else None))
    return rows


def report(rows):
    counts = collections.Counter(r["new"] for r in rows)
    print(f"{len(rows):,} functions in {len({r['repo'] for r in rows})} projects: old rules {sum(r['old'] for r in rows):,}, now {counts['job']:,} ({counts['job'] / len(rows):.1%})\n")
    print("| Project | Functions | Old rules | Now |\n|---|---:|---:|---:|")
    for repo, n in collections.Counter(r["repo"] for r in rows).most_common():
        mine = [r for r in rows if r["repo"] == repo]
        now = sum(r["new"] == "job" for r in mine)
        print(f"| {repo} | {n:,} | {sum(r['old'] for r in mine)} | {now} ({now / n:.0%}) |")
    print("\n| Not a job because | Functions |\n|---|---:|")
    for k, n in counts.most_common():
        if k != "job":
            print(f"| {k} | {n:,} |")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("checkouts", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--workers", type=int, default=9)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    if a.checkouts.is_file():
        return report(json.loads(a.checkouts.read_text()))
    tasks = []
    for base in sorted(p for p in a.checkouts.iterdir() if (p / ".git").exists() and (not a.only or p.name in a.only)):
        for f in sorted(base.rglob("*.c")):
            rel = f.relative_to(base)
            if not unseen.SKIP_DIR.search(rel.parent.as_posix()) and not re.search(r"test|fuzz|bench|example|demo", f.name, re.I) and f.stat().st_size < 2**20:
                tasks.append((base.name.replace("_", "/", 1), str(base), rel))
    rows, seen = [], set()
    with ProcessPoolExecutor(a.workers) as pool:
        for k, got in enumerate(pool.map(survey, tasks, chunksize=2)):
            for r in got:
                key = (r["repo"], r["function"], r.get("nodes"))
                if r["function"] and key not in seen:
                    seen.add(key)
                    rows.append(r)
            if k % 100 == 0:
                print(k, "of", len(tasks), "files", len(rows), "functions", sum(r["new"] == "job" for r in rows), "jobs", file=sys.stderr, flush=True)
    report(rows)
    if a.json:
        a.json.write_text(json.dumps(rows))


if __name__ == "__main__":
    main()
