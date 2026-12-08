"""Live dashboard for a Quench validator: serves dashboard/index.html and a read-only JSON view of
the validator's round log (rounds/*.json, state.json, anchors.json).

  python neurons/dashboard.py [--host 127.0.0.1] [--port 8080] [--rounds rounds/]

GET only, no writes, no directory listing. Round ids are digits only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from quench.round import BREAK_WINDOW, CANARY_ID  # noqa: E402
from quench.tasks import FAMILIES  # noqa: E402

WHOLE_PROGRAMS = {"calc", "ini", "csv_norm", "json_min", "utf8_conv", "inflate", "glob_match", "forth"}
NEURONS = [  # NetUID 692 on testnet (public chain data)
    {"uid": 0, "role": "validator", "hotkey": "5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ"},
    {"uid": 1, "role": "translator", "hotkey": "5ERRFJzw1s8YkwhKrLXEEff54G8THUREMEvCjJWTBc9oz3RM"},
    {"uid": 2, "role": "breaker", "hotkey": "5D7gKpsoN756Hnku5i2aJMDNCP33fivLNPDiLdDXRfXzmzbn"},
]
EXPLORER = "https://evm-testscan.dev.opentensor.ai"
ESCROW = "0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA"


class Log:
    def __init__(self, d: Path):
        self.d, self.lock, self.cache, self.at = d, threading.Lock(), None, 0.0

    def _records(self):
        out = []
        for f in self.d.glob("*.json"):
            if not f.stem.isdigit():
                continue
            body = f.read_bytes()
            out.append((int(f.stem), f.stat().st_mtime, hashlib.sha256(body).hexdigest(), json.loads(body)))
        return sorted(out)

    def _json(self, name, default):
        f = self.d / name
        try:
            return json.loads(f.read_text())
        except (OSError, ValueError):
            return default

    def summary(self):
        with self.lock:
            if self.cache and time.time() - self.at < 5:
                return self.cache
            recs, anchors = self._records(), self._json("anchors.json", {})
            state = self._json("state.json", {})
            rounds, totals = [], {"rounds": 0, "translations": 0, "survived": 0, "canary_kills": 0,
                                  "real_kills": 0, "matured": 0, "anchored": 0}
            fam_count = {f: 0 for f in sorted(FAMILIES)}
            for block, mtime, digest, r in recs:
                tr = {u: {"verdict": t.get("verdict"), "survived": bool(t.get("survived_hidden"))}
                      for u, t in r.get("translations", {}).items()}
                kills = {("canary" if k == CANARY_ID else k): {"breaker": v[0], "witness": v[1]}
                         for k, v in r.get("kills", {}).items()}
                totals["rounds"] += 1
                totals["translations"] += len(tr)
                totals["survived"] += sum(t["survived"] for t in tr.values())
                totals["canary_kills"] += "canary" in kills
                totals["real_kills"] += sum(k != "canary" for k in kills)
                totals["matured"] += len(r.get("matured", []))
                totals["anchored"] += digest in anchors
                if r.get("family") in fam_count:
                    fam_count[r["family"]] += 1
                rounds.append({"block": block, "time": mtime, "family": r.get("family"), "seed": r.get("seed"),
                               "params": r.get("params", {}), "translations": tr, "kills": kills,
                               "has_canary": bool(r.get("canary")), "matured": r.get("matured", []),
                               "pending": len(r.get("pending", [])), "scores": r.get("scores", {}),
                               "invalid": r.get("invalid_witnesses", {}), "digest": digest, "prev": r.get("prev"),
                               "anchor": anchors.get(digest)})
            self.cache = {
                "network": "Bittensor testnet", "netuid": 692, "window": BREAK_WINDOW, "now": time.time(),
                "explorer": EXPLORER, "escrow": ESCROW, "neurons": NEURONS, "totals": totals,
                "families": [{"name": f, "whole": f in WHOLE_PROGRAMS, "rounds": n} for f, n in fam_count.items()],
                "ema": state.get("ema", {}), "last_weights_block": state.get("last_weights_block"),
                "pending": [{k: p.get(k) for k in ("id", "uid", "age", "family", "task_id")} for p in state.get("pending", [])],
                "rounds": rounds[-60:][::-1],
            }
            self.at = time.time()
            return self.cache

    def round(self, block: str):
        f = self.d / f"{block}.json"
        if not f.exists():
            return None
        body = f.read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        r = json.loads(body)
        return {**r, "digest": digest, "anchor": self._json("anchors.json", {}).get(digest), "time": f.stat().st_mtime,
                "explorer": EXPLORER}


def handler(log: Log, page: Path):
    class H(BaseHTTPRequestHandler):
        def _send(self, code, body: bytes, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            if path == "/api/summary":
                return self._send(200, json.dumps(log.summary()).encode(), "application/json")
            m = re.fullmatch(r"/api/round/(\d{1,12})", path)
            if m:
                r = log.round(m.group(1))
                return self._send(200 if r else 404, json.dumps(r or {"error": "no such round"}).encode(), "application/json")
            self._send(404, b"not found", "text/plain")

        def log_message(self, *a):
            pass

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--rounds", default=str(ROOT / "rounds"))
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), handler(Log(Path(a.rounds)), ROOT / "dashboard" / "index.html"))
    print(f"dashboard on http://{a.host}:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
