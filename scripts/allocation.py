"""Replay inference routing under equal per-family ceilings. This script has no network path."""
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, judge, sandbox
from quench.round import evaluate_translations, HIDDEN_TESTS
from quench.tasks import FAMILIES, hidden_inputs, make_task

DOCS = ROOT / "docs"
REPAIRABLE = {judge.COMPILE_FAILED, judge.UNSAFE_RUST_REJECTED}
COMPILED = {judge.ACCEPTED, judge.SEMANTIC_DIVERGENCE_CAUGHT}


def load(plan):
    """Check that the input includes every trial outcome, including missing responses."""
    trials = defaultdict(dict)
    with (DOCS / plan["csv"]).open() as stream:
        for item in csv.DictReader(stream):
            family = item["family"]
            label = plan["models"].index(item["model"])
            if label in trials[family]:
                raise ValueError("duplicate trial")
            trials[family][label] = item
    if set(trials) != set(FAMILIES) or any(set(items) != {0, 1} for items in trials.values()):
        raise ValueError("incomplete family panel")
    attempts = defaultdict(dict)
    for line in (DOCS / "allocation-attempts.jsonl").read_text().splitlines():
        row = json.loads(line)
        family = row["family"]
        model = plan["models"].index(row["model"])
        key = (model, row["phase"])
        status = row["verdict"]
        if key in attempts[family] or trials[family][key[0]][key[1]] != status:
            raise ValueError("duplicate or mismatched attempt")
        if type(row["reserved"]) is not int or row["reserved"] <= 0:
            raise ValueError("invalid reservation")
        if status == "HTTP_429":
            if row["reported"] is not None:
                raise ValueError("unexpected charge")
        elif type(row["reported"]) is not int or not 0 <= row["reported"] <= row["reserved"]:
            raise ValueError("missing or out-of-bounds charge")
        if (status == judge.ACCEPTED) != ("rust" in row):
            raise ValueError("missing or unexpected candidate")
        attempts[family][key] = row
    for family, trial in trials.items():
        expected = {(i, "first") for i in trial}
        expected.update((i, "compile_repair") for i, item in trial.items() if item["first"] in REPAIRABLE)
        if set(attempts[family]) != expected:
            raise ValueError("missing request or ineligible repair")
    return attempts


def review(family, row, plan):
    """Grade the recorded admission on additional cases that routing cannot see."""
    rust = row["rust"]
    if hashlib.sha256(rust.encode()).hexdigest() != row["rust_sha256"]:
        raise ValueError("candidate source digest mismatch")
    task = make_task(family, plan["seed"], staged=True)
    admission = evaluate_translations(task, {1: rust}, plan["admission_salt"])[1]
    if not admission.survived_hidden:
        raise ValueError(f"original admission no longer replays for {family}")
    original = set(hidden_inputs(task, HIDDEN_TESTS, salt=plan["admission_salt"]))
    cases = hidden_inputs(task, plan["additional_cases"], salt=plan["additional_salt"])
    c = sandbox.Runner(build.compile_c(task.c_src))
    r = sandbox.Runner(admission.wasm)
    comparable, mismatches, fresh = 0, 0, set()
    for data, cap in cases:
        ref = c.run(data, cap)
        if ref.trapped:
            continue
        comparable += 1
        if (data, cap) not in original:
            fresh.add((data, cap))
        mismatches += ref.observable() != r.run(data, cap).observable()
    return dict(family=family, model=row["model"], comparable=comparable,
                distinct_new=len(fresh), mismatches=mismatches,
                passed=bool(fresh) and mismatches == 0)


def route(attempts, policy, ceiling, calls):
    """Decisions use only preauthorization, billing, and whether compilation succeeded."""
    taken = []
    remaining = ceiling
    denied = 0

    def wave(keys):
        nonlocal remaining, denied
        if not keys:
            return []
        if len(taken) + len(keys) > calls or sum(attempts[k]["reserved"] for k in keys) > remaining:
            denied += len(keys)
            return []
        for key in keys:
            item = attempts[key]
            remaining -= item["reserved"] if item["reported"] is None else item["reported"]
            taken.append(key)
        return keys

    def serial(model, repair):
        first = (model, "first")
        if not wave([first]):
            return False
        status = attempts[first]["verdict"]
        if status in REPAIRABLE and repair:
            follow = (model, "compile_repair")
            if wave([follow]):
                status = attempts[follow]["verdict"]
        return status in COMPILED

    if policy in ("central_pair", "miner_pair"):
        # The centralized control gets exactly the same two strategies and schedule.
        initial = wave([(0, "first"), (1, "first")])
        wave([(k[0], "compile_repair") for k in initial if attempts[k]["verdict"] in REPAIRABLE])
    elif policy in ("qwen_then_deepseek", "deepseek_then_qwen"):
        primary = int(policy.startswith("deepseek"))
        if not serial(primary, True):
            serial(1 - primary, True)
    elif policy in ("qwen_first", "deepseek_first", "qwen_repair", "deepseek_repair"):
        serial(int(policy.startswith("deepseek")), policy.endswith("repair"))
    else:
        raise ValueError(f"unknown policy {policy}")
    return taken, ceiling - remaining, denied


def simulate(panel, grades, families, policy, ceiling, calls, pooled=False):
    available = ceiling * len(families)
    charged = reported = requests = blocked = unanswered = attempted = 0
    accepted, passed = [], []
    for family in families:
        attempts = panel[family]
        limit = available if pooled else ceiling
        taken, cost, denied = route(attempts, policy, limit, calls)
        available -= cost
        requests += len(taken)
        charged += cost
        attempted += bool(taken)
        blocked += bool(denied)
        reported += sum(attempts[k]["reported"] or 0 for k in taken)
        unanswered += sum(attempts[k]["reported"] is None for k in taken)
        matches = [grades[family, k] for k in taken if (family, k) in grades]
        if matches:
            accepted.append(family)
        if any(result["passed"] for result in matches):
            passed.append(family)
    return dict(attempted=attempted, blocked_families=blocked, requests=requests,
                unresolved=unanswered, reported=reported, accounted=charged,
                admitted=len(accepted), passed=len(passed), passed_families=" ".join(passed))


def replay(plan):
    panel = load(plan)
    grades = {(family, key): review(family, attempt, plan)
              for family, attempts in panel.items() for key, attempt in attempts.items()
              if attempt["verdict"] == judge.ACCEPTED}
    summary = []
    for cohort, excluded in [("evaluation", plan["prompt_development"]), ("all", [])]:
        families = sorted(set(panel) - set(excluded))
        for ceiling in plan["ceilings_micro_usd_per_family"]:
            for calls in plan["call_ceilings"]:
                for policy in plan["policies"]:
                    for mode in ("fixed", "pooled"):
                        result = simulate(panel, grades, families, policy, ceiling, calls, mode == "pooled")
                        summary.append(dict(cohort=cohort, families=len(families), ceiling=ceiling,
                                            max_calls=calls, policy=policy, mode=mode, **result))
    return list(grades.values()), summary


if __name__ == "__main__":
    reviews, rows = replay(json.loads((DOCS / "allocation-v1.json").read_text()))
    for result in reviews:
        print(json.dumps(result, sort_keys=True), file=sys.stderr)
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
