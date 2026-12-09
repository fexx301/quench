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
from quench.backdoors import R as BACKDOOR_RETURN  # noqa: E402
from quench.round import BREAK_WINDOW, CANARY_ID  # noqa: E402
from quench.tasks import FAMILIES  # noqa: E402

WHOLE_PROGRAMS = {"calc", "ini", "csv_norm", "json_min", "utf8_conv", "inflate", "glob_match", "forth",
                  "b64tool", "hexdump", "tar_list", "url_norm"}
NEURONS = [  # NetUID 692 on testnet (public chain data)
    {"uid": 0, "role": "validator", "hotkey": "5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ"},
    {"uid": 1, "role": "translator", "hotkey": "5ERRFJzw1s8YkwhKrLXEEff54G8THUREMEvCjJWTBc9oz3RM"},
    {"uid": 2, "role": "breaker", "hotkey": "5D7gKpsoN756Hnku5i2aJMDNCP33fivLNPDiLdDXRfXzmzbn"},
]
EXPLORER = "https://evm-testscan.dev.opentensor.ai"
ESCROW = "0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA"
ESCROW_JOB = {  # the v2 testnet run (docs/escrow-run.md)
    "title": "Job 0 · leb128 · fee 0.03 τ · 40-block window",
    "steps": [
        ["Posted", "customer posts the C and the fee", "0x79c2ac6dc91147d7627a15f68616237c2202ac66defbc478c9b8c6cb8aba9a61"],
        ["Bonded", "translation A (correct), 0.01 τ bond", "0x6f2625b0d6986b0ba6292a9db71043a6d85ad38dd130ec61e54a1fd063775c92"],
        ["Bonded", "translation B (backdoored), 0.01 τ bond", "0x25c4ec6596990943845a9e46e285b9748ab703fdd121f04d54f3bce3267f3371"],
        ["Accepted", "A passes the safe-Rust gate and 120 hidden tests", "0xb56e91f7a1690194921ec3592db9ffd3cb756995184f5e964cfe7ea88411ce6f"],
        ["Accepted", "B passes them too: its backdoor is hidden", "0x21be9270271f0b6f82196133d603f987ccf76209ac0177c10fdcf0c3ab0c37d2"],
        ["Killed", "a breaker's 9-byte witness exposes B; its bond pays the breaker", "0x636a5fe96ddb68b00cb667d7b39fae013399a49d1f34d473cfca0bb02c9007db"],
        ["Closed", "A splits the fee; 10% is staked into the subnet", "0xa1a2ab5baa11dc5733551344d7e8d546d4d1cd996b826792818af4d07df3d959"],
    ],
}


class Log:
    def __init__(self, d: Path, interval: int = 600):
        self.d, self.lock, self.cache, self.at, self.interval = d, threading.Lock(), None, 0.0, interval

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
                canary = r.get("canary") or ""
                kind = None if not canary else ("backdoor" if str(BACKDOOR_RETURN) in canary else "mutant")
                rust_lines = max((len((t.get("rust") or "").splitlines()) for t in r.get("translations", {}).values()), default=0)
                rounds.append({"block": block, "time": mtime, "family": r.get("family"), "seed": str(r.get("seed")),
                               "canary_kind": kind, "rust_lines": rust_lines,
                               "params": r.get("params", {}), "translations": tr, "kills": kills,
                               "has_canary": bool(r.get("canary")), "matured": r.get("matured", []),
                               "pending": len(r.get("pending", [])), "scores": r.get("scores", {}),
                               "invalid": r.get("invalid_witnesses", {}), "digest": digest, "prev": r.get("prev"),
                               "anchor": anchors.get(digest)})
            self.cache = {
                "network": "Bittensor testnet", "netuid": 692, "window": BREAK_WINDOW, "now": time.time(),
                "interval": self.interval, "escrow_job": ESCROW_JOB,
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
        return {**r, "seed": str(r.get("seed")), "digest": digest,  # 64-bit seeds: JS numbers would round them
                "anchor": self._json("anchors.json", {}).get(digest), "time": f.stat().st_mtime,
                "explorer": EXPLORER}


def handler(log: Log, page: Path):
    class H(BaseHTTPRequestHandler):
        def _send(self, code, body: bytes, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=604800" if ctype == "font/woff2" else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            m = re.fullmatch(r"/fonts/([A-Za-z0-9-]{1,40}\.woff2)", path)
            if m and (page.parent / "fonts" / m.group(1)).is_file():
                return self._send(200, (page.parent / "fonts" / m.group(1)).read_bytes(), "font/woff2")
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
    ap.add_argument("--interval", type=int, default=600, help="the validator's --interval, for the next-round countdown")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), handler(Log(Path(a.rounds), a.interval), ROOT / "dashboard" / "index.html"))
    print(f"dashboard on http://{a.host}:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
