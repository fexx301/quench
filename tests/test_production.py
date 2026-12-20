"""Offline checks for translation spend and dashboard reporting."""
import io
import json
import multiprocessing
import os
import time
from unittest.mock import patch

import pytest

from neurons.dashboard import production_summary
from quench import translate


def _worker(directory, ready, calls):
    translate.REC = directory
    os.environ.pop("QUENCH_LLM_REPLAY", None)
    os.environ["QUENCH_LLM_KEY"] = "offline-test"

    def provider(*args, **kwargs):
        with calls.get_lock():
            calls.value += 1
        time.sleep(0.15)
        return io.BytesIO(json.dumps({
            "choices": [{"message": {"content": "test answer"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 12, "cost": 0.001, "other": 10},
        }).encode())

    with patch.object(translate.urllib.request, "urlopen", provider):
        ready.wait(timeout=30)
        assert translate._chat([]) == "test answer"


def test_concurrent_translators_share_one_paid_request(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    ready, calls = ctx.Barrier(2), ctx.Value("i", 0)
    workers = [ctx.Process(target=_worker, args=(tmp_path, ready, calls)) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(45)
        assert worker.exitcode == 0
    assert calls.value == 1
    record, = tmp_path.glob("*.json")
    assert json.loads(record.read_text())["usage"] == {
        "prompt_tokens": 20, "completion_tokens": 12, "cost": 0.001,
    }


def test_failed_call_releases_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(translate, "REC", tmp_path)
    monkeypatch.delenv("QUENCH_LLM_REPLAY", raising=False)
    with patch.object(translate, "_request", side_effect=[TimeoutError, "recovered"]):
        with pytest.raises(TimeoutError):
            translate._chat([])
        assert translate._chat([]) == "recovered"


def test_dashboard_staged_and_expired_rounds():
    neurons = [{"uid": 1, "staged": False}, {"uid": 4, "staged": True}]
    now = 1000000
    good = {"time": now - 8 * 86400, "translations": {"1": {"survived": True}},
            "kills": {}, "matured": []}
    staged = {"time": now - 30, "translations": {"4": {"survived": True}, "1": {"survived": False}},
              "kills": {"canary": {}, "100:4": {}, "100:1": {}}, "matured": ["80:4", "80:1"]}
    rounds = [good, staged, staged]
    assert not production_summary(rounds, neurons, now)["warning"]
    rounds.append(staged)
    result = production_summary(rounds, neurons, now)
    assert result["warning"] and result["last_accepted"] == good["time"]
    assert result["staged_kills"] == 3
    assert result["week"] == {"rounds": 3, "productive_rounds": 0, "submitted": 3,
                              "accepted": 0, "matured": 3}
    rounds.append(dict(good, time=now))
    assert not production_summary(rounds, neurons, now)["warning"]
    assert production_summary(rounds, neurons, now)["week"]["productive_rounds"] == 1


def test_shared_reservations_and_missing_receipt(tmp_path):
    from quench.spend import Budget, BudgetExceeded
    a, b = [Budget(tmp_path / "shared.db", "0.01", "0.02") for _ in range(2)]
    first = a.reserve("a", 8000)
    with pytest.raises(BudgetExceeded):
        b.reserve("b", 2001)
    a.settle(first, "0.0010001")
    second = b.reserve("b", 8999)
    b.settle(second, None)
    with pytest.raises(BudgetExceeded):
        a.reserve("a", 1)
    with pytest.raises(ValueError):
        a.settle(first, 0)


def test_total_limit_and_price_overrun(tmp_path):
    from quench.spend import Budget, BudgetExceeded
    b = Budget(tmp_path / "shared.db", "0.14", "0.01")
    with pytest.raises(BudgetExceeded):
        b.reserve("a", 10001)
    b.settle(b.reserve("a", 2000), 0.003)
    with pytest.raises(BudgetExceeded):
        b.reserve("a", 1)


def test_budget_before_network_and_cache_free(tmp_path, monkeypatch):
    from quench.spend import BudgetExceeded
    monkeypatch.setattr(translate, "REC", tmp_path)
    monkeypatch.delenv("QUENCH_LLM_REPLAY", raising=False)
    monkeypatch.setenv("QUENCH_LLM_LEDGER", str(tmp_path / "test.db"))
    monkeypatch.setenv("QUENCH_LLM_DAILY_USD", "0.005")
    monkeypatch.setenv("QUENCH_LLM_TOTAL_USD", "0.005")
    monkeypatch.setenv("QUENCH_LLM_MODEL", "anthropic/claude-haiku-5.5")
    monkeypatch.setenv("QUENCH_LLM_MAX_TOKENS", "8192")
    reply = io.BytesIO(b'{"usage":{"cost":0.003},"choices":[{"message":{"content":"result"}}]}')
    with patch.object(translate.urllib.request, "urlopen", return_value=reply) as request:
        assert translate._chat([]) == translate._chat([]) == "result"
        with pytest.raises(BudgetExceeded):
            translate._chat([{"role": "user", "content": "second"}])
        assert request.call_count == 1
        body = json.loads(request.call_args.args[0].data)
        assert body["provider"]["max_price"]["request"] == 0


def test_atomic_admission_last_slot(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from quench.spend import Budget, BudgetExceeded
    ledger = tmp_path / "ledger.db"
    def submit(_):
        try:
            return Budget(ledger, "0.001", "0.001").reserve("qwen", 1000)
        except BudgetExceeded:
            return None
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(submit, range(8))).count(None) == 7


def test_direct_mode_has_separate_recording(tmp_path, monkeypatch):
    monkeypatch.setattr(translate, "REC", tmp_path)
    monkeypatch.delenv("QUENCH_LLM_REPLAY", raising=False)
    monkeypatch.setenv("QUENCH_LLM_DIRECT", "1")
    reply = io.BytesIO(b'{"choices":[{"message":{"content":"answer"}}]}')
    with patch.object(translate.urllib.request, "urlopen", return_value=reply) as request:
        assert translate._chat([]) == "answer"
        assert json.loads(request.call_args.args[0].data)["reasoning"] == {"enabled": False}
    monkeypatch.setenv("QUENCH_LLM_REPLAY", "1")
    monkeypatch.delenv("QUENCH_LLM_DIRECT")
    with pytest.raises(RuntimeError, match="no recording"):
        translate._chat([])


def test_unreported_cost_including_timeout_stays_reserved(tmp_path, monkeypatch):
    from quench.spend import BudgetExceeded
    monkeypatch.setattr(translate, "REC", tmp_path)
    monkeypatch.delenv("QUENCH_LLM_REPLAY", raising=False)
    monkeypatch.setenv("QUENCH_LLM_LEDGER", str(tmp_path / "test.db"))
    monkeypatch.setenv("QUENCH_LLM_DAILY_USD", "0.005")
    monkeypatch.setenv("QUENCH_LLM_TOTAL_USD", "0.005")
    monkeypatch.setenv("QUENCH_LLM_MODEL", "anthropic/claude-haiku-5.5")
    monkeypatch.setenv("QUENCH_LLM_MAX_TOKENS", "8192")
    with patch.object(translate.urllib.request, "urlopen", side_effect=TimeoutError) as request:
        with pytest.raises(TimeoutError):
            translate._chat([])
        with pytest.raises(BudgetExceeded):
            translate._chat([])
        assert request.call_count == 1


def test_daily_reset_keeps_lifetime_cost(tmp_path):
    import sqlite3
    from quench.spend import Budget, BudgetExceeded
    path = tmp_path / "spend.db"
    b = Budget(path, "0.1", "0.15")
    b.reserve("a", 100000)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE attempts SET day='2000-01-01'")
    b.reserve("a", 50000)
    with pytest.raises(BudgetExceeded):
        b.reserve("b", 1)


def test_readonly_spend_report(tmp_path):
    import sqlite3
    from quench.spend import Budget
    from scripts.inference_status import report
    path = tmp_path / "cost report.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        report(path, "2026-12-20")
    assert not path.exists()
    b = Budget(path, "0.01", "0.1")
    assert report(path, "2026-12-20")["requests"] == 0
    b.settle(b.reserve("m", 1000), "0.00065")
    b.reserve("m", 500)
    status = report(path, "1900-01-01")
    assert status["unresolved"] == 1 and status["requests"] == 2
    assert status["accounted_usd"] == 0.00115
    assert status["reported_usd"] == 0.00065 and status["today_accounted_usd"] == 0


def test_trial_defaults_to_offline_and_separates_repair(tmp_path, monkeypatch):
    from scripts import model_trial as trial
    monkeypatch.setattr(translate, "REC", tmp_path / "replies")
    monkeypatch.setenv("QUENCH_LLM_REPLAY", "1")
    monkeypatch.setenv("QUENCH_LLM_DIRECT", "1")
    monkeypatch.setenv("QUENCH_LLM_MODEL", "test")
    pair = ("crc32", trial.MODELS[0])
    with patch.object(translate.urllib.request, "urlopen", side_effect=AssertionError):
        assert trial.run((*pair, False))["verdict"] == "MISSING_RECORDING"
        assert trial.run((*pair, True))["verdict"] == "NO_COMPILE_REPAIR"


def test_low_first_keeps_repair_default_and_separates_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(translate, "REC", tmp_path)
    monkeypatch.setenv("QUENCH_LLM_MODEL", "anthropic/claude-haiku-5.5")
    monkeypatch.setenv("QUENCH_LLM_BASE", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("QUENCH_HAIKU_LOW_FIRST", "1")
    monkeypatch.delenv("QUENCH_LLM_DIRECT", raising=False)
    monkeypatch.delenv("QUENCH_LLM_REPLAY", raising=False)
    first = [{"role": "system", "content": "rules"}, {"role": "user", "content": "C"}]
    repair = first + [{"role": "assistant", "content": "rust"}, {"role": "user", "content": "fix"}]
    reply = {"choices": [{"message": {"content": "code"}, "finish_reason": "stop"}],
             "usage": {"completion_tokens_details": {"reasoning_tokens": 23}}}
    with patch.object(translate.urllib.request, "urlopen",
                      side_effect=lambda *a, **kw: io.BytesIO(json.dumps(reply).encode())) as request:
        translate._chat(first)
        translate._chat(first)
        translate._chat(repair)
        monkeypatch.delenv("QUENCH_HAIKU_LOW_FIRST")
        translate._chat(first)
        bodies = [json.loads(c.args[0].data) for c in request.call_args_list]
        assert [b.get("reasoning") for b in bodies] == [{"effort": "low"}, None, None]
    for path in tmp_path.glob("*.json"):
        saved = json.loads(path.read_text())
        assert saved["usage"]["reasoning_tokens"] == 23 and saved["finish_reason"] == "stop"
