"""Inspect shared inference charges without loading credentials or changing the ledger."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def report(path: Path, today: str) -> dict:
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute("""
            SELECT day, model, COUNT(*), SUM(actual IS NULL), COALESCE(SUM(actual),0),
                   SUM(COALESCE(actual,reserved)), SUM(CASE WHEN actual > reserved THEN 1 ELSE 0 END)
            FROM attempts GROUP BY day,model ORDER BY day,model
        """).fetchall()
    return {
        "utc_day": today,
        "requests": sum(r[2] for r in rows),
        "unresolved": sum(r[3] for r in rows),
        "overruns": sum(r[6] for r in rows),
        "reported_usd": sum(r[4] for r in rows) / 1e6,
        "accounted_usd": sum(r[5] for r in rows) / 1e6,
        "today_accounted_usd": sum(r[5] for r in rows if r[0] == today) / 1e6,
        "daily": [dict(day=day, model=model, requests=count, unresolved=missing,
                       reported_usd=actual / 1e6, accounted_usd=charged / 1e6, overruns=over)
                  for day, model, count, missing, actual, charged, over in rows],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    print(json.dumps(report(args.ledger, datetime.now(timezone.utc).date().isoformat()), indent=2))
