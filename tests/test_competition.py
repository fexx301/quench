import csv
from collections import Counter

from scripts.competition import ROOT, TEAMS, summarize, targets


def test_equal_search_allowances_and_coverage():
    expected = {name for name, _, _ in targets()}
    assert len(expected) == 67
    for name in ("competition", "competition-short"):
        with (ROOT / f"docs/{name}.csv").open() as f:
            rows = list(csv.DictReader(f))
        assert Counter((r["team"], r["trial"], r["target"]) for r in rows) == Counter(
            (team, str(t), key) for team in TEAMS for t in range(3) for key in expected)
        assert len({r["allowance"] for r in rows}) == 1
        for row in rows:
            if row["winner"]:
                assert row["winner"] in TEAMS[row["team"]]
                assert float(row["seconds"]) <= float(row["allowance"]) / len(TEAMS[row["team"]])
            else:
                assert not row["seconds"] and not row["witness"]
        assert all(result["attempts"] == 201 for result in summarize(rows).values())
