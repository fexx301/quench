import csv
import json
from io import StringIO

import pytest

from scripts import allocation as a


def attempt(verdict, reserved=10, reported=3):
    return dict(verdict=verdict, reserved=reserved, reported=reported)


def test_pre_authorization_and_refunds():
    attempts = {(0, "first"): attempt("COMPILE_FAILED"),
                (0, "compile_repair"): attempt("ACCEPTED")}
    assert a.route(attempts, "qwen_repair", 9, 2) == ([], 0, 1)
    assert a.route(attempts, "qwen_repair", 12, 2) == ([(0, "first")], 3, 1)
    assert a.route(attempts, "qwen_repair", 13, 1) == ([(0, "first")], 3, 1)
    assert a.route(attempts, "qwen_repair", 13, 2) == (list(attempts), 6, 0)


def test_fallback_cannot_peek_at_hidden_outcomes():
    attempts = {(0, "first"): attempt("SEMANTIC_DIVERGENCE_CAUGHT"),
                (1, "first"): attempt("ACCEPTED")}
    assert a.route(attempts, "qwen_then_deepseek", 100, 4) == ([(0, "first")], 3, 0)
    attempts[0, "first"] = attempt("HTTP_429", reported=None)
    assert a.route(attempts, "qwen_then_deepseek", 19, 4) == ([(0, "first")], 10, 1)
    assert a.route(attempts, "qwen_then_deepseek", 20, 4) == (list(attempts), 13, 0)


def test_concurrent_wave_reserves_all_and_does_not_partially_start():
    attempts = {(0, "first"): attempt("ACCEPTED"), (1, "first"): attempt("ACCEPTED")}
    for policy in ("central_pair", "miner_pair"):
        assert a.route(attempts, policy, 19, 4) == ([], 0, 2)
        assert a.route(attempts, policy, 20, 1) == ([], 0, 2)
        assert a.route(attempts, policy, 20, 2) == (list(attempts), 6, 0)
    with pytest.raises(ValueError):
        a.route(attempts, "missing", 100, 4)


def test_pooled_costs_carry_and_duplicates_count_once():
    attempts = {(0, "first"): attempt("ACCEPTED"), (1, "first"): attempt("ACCEPTED")}
    panel = dict(a=attempts, b=attempts)
    grades = {(f, k): {"passed": True} for f in panel for k in attempts}
    fixed = a.simulate(panel, grades, list(panel), "miner_pair", 10, 2)
    pooled = a.simulate(panel, grades, list(panel), "miner_pair", 10, 2, True)
    assert fixed["passed"] == 0
    assert pooled["passed"] == 1 and pooled["accounted"] == 6 and pooled["blocked_families"] == 1


def test_every_budget_cell_and_recorded_candidate_replays():
    plan = json.loads((a.DOCS / "allocation-v1.json").read_text())
    reviews, rows = a.replay(plan)
    assert len(reviews) == 4 and sum(r["comparable"] for r in reviews) == 1600
    assert sum(r["distinct_new"] for r in reviews) == 1570
    assert all(r["passed"] for r in reviews)
    assert len(rows) == 384
    controls = {}
    for row in rows:
        assert 0 <= row["reported"] <= row["accounted"] <= row["ceiling"] * row["families"]
        assert row["requests"] <= row["max_calls"] * row["families"]
        assert row["passed"] <= row["admitted"] <= row["attempted"] <= row["families"]
        key = tuple(row[k] for k in ("mode", "cohort", "ceiling", "max_calls"))
        if row["policy"] == "central_pair":
            controls[key] = row
        if row["policy"] == "miner_pair":
            assert row == dict(controls[key], policy="miner_pair")
    buffer = StringIO()
    out = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    assert buffer.getvalue() == (a.DOCS / "allocation-results.csv").read_text()
