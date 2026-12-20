"""Host-local OpenRouter spend accounting. One durable reservation per HTTP attempt."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from pathlib import Path


class BudgetExceeded(RuntimeError):
    pass


def micros(usd):
    value = Decimal(str(usd))
    if not value.is_finite() or value < 0:
        raise ValueError("invalid USD amount")
    return int((value * 1_000_000).to_integral_value(rounding=ROUND_CEILING))


class Budget:
    def __init__(self, path, daily, total):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.daily, self.total = micros(daily), micros(total)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY, day TEXT, model TEXT,
                reserved INTEGER NOT NULL, actual INTEGER)""")

    @classmethod
    def configured(cls):
        keys = ("QUENCH_LLM_LEDGER", "QUENCH_LLM_DAILY_USD", "QUENCH_LLM_TOTAL_USD")
        if not any(k in os.environ for k in keys):
            return None
        if not all(os.environ.get(k) for k in keys):
            raise ValueError("set all three spend controls: " + ", ".join(keys))
        return cls(*(os.environ[k] for k in keys))

    def reserve(self, model, amount):
        day = datetime.now(timezone.utc).date().isoformat()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            today, total, overrun = db.execute("""
                SELECT COALESCE(SUM(CASE WHEN day=? THEN COALESCE(actual,reserved) END),0),
                       COALESCE(SUM(COALESCE(actual,reserved)),0), MAX(actual > reserved)
                FROM attempts""", (day,)).fetchone()
            if overrun or today + amount > self.daily or total + amount > self.total:
                raise BudgetExceeded("inference spending limit reached or pricing exceeded reservation")
            return db.execute("INSERT INTO attempts(day,model,reserved) VALUES(?,?,?)",
                              (day, model, amount)).lastrowid

    def settle(self, ticket, cost):
        # No receipt, crash or ambiguous network failure leaves the reservation charged.
        if cost is None:
            return
        actual = micros(cost)
        with closing(sqlite3.connect(self.path)) as db, db:
            result = db.execute("UPDATE attempts SET actual=? WHERE id=? AND actual IS NULL", (actual, ticket))
            if result.rowcount != 1:
                raise ValueError("unknown or already settled reservation")


def constrain(body, base):
    """Set provider price ceilings and estimate a conservative text-only token bound."""
    if base != "https://openrouter.ai/api/v1":
        raise ValueError("spending controls require OpenRouter")
    tokens = body.setdefault("max_tokens", 8192)
    if tokens <= 0 or any(not isinstance(m.get("content"), str) for m in body["messages"]):
        raise ValueError("budgeted requests require text messages and a positive output limit")
    prompt, completion = (0.10, 0.50)
    if body["model"] in ("qwen/qwen4-35b-a3b", "deepseek/deepseek-v4-flash-0731"):
        prompt, completion = (0.10, 0.20)
    body["provider"] = {"max_price": {"prompt": prompt, "completion": completion, "request": 0},
                        "allow_fallbacks": False}
    # Charge one token per serialized byte plus template overhead, rounding up to microdollars.
    size = len(json.dumps(body["messages"], ensure_ascii=True)) + 1024 + 128 * len(body["messages"])
    return (size * round(prompt * 100) + tokens * round(completion * 100) + 99) // 100
