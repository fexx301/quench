"""Breaker statistics from the live validator's round log.

  python scripts/round_stats.py [rounds/]
"""
import json
import statistics
import sys
from pathlib import Path

d = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "rounds")
recs = [json.loads(f.read_text()) for f in sorted(d.glob("*.json")) if f.stem.isdigit()]
recs = [r for r in recs if r.get("canary")]
canary_kills = sum("canary" in r.get("kills", {}) for r in recs)
real = [(t, v) for r in recs for t, v in r.get("kills", {}).items() if t != "canary"]
sizes = [len(v[1]) // 2 for r in recs for v in r.get("kills", {}).values()]
matured = sum(len(r.get("matured", [])) for r in recs)
print(f"rounds with a canary: {len(recs)}")
print(f"canary kill rate: {canary_kills}/{len(recs)} ({100 * canary_kills / max(1, len(recs)):.0f}%)")
print(f"kills of real translations: {len(real)}; translations that matured unbroken: {matured}")
if sizes:
    print(f"witness size: median {statistics.median(sizes):g} bytes, max {max(sizes)} bytes")
