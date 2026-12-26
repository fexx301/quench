"""Live dashboard for a Quench validator: serves dashboard/index.html and a read-only JSON view of
the validator's round log (rounds/*.json, state.json, anchors.json) plus customer job records.

  python neurons/dashboard.py [--host 127.0.0.1] [--port 8080] [--rounds rounds/]

Round files are cached by modification time, so each refresh reads only what changed. Customer job
records (docs/jobs/*.json) and the audit's kills are shown alongside the rounds. Requests time out,
and JSON responses are gzip-compressed when the browser accepts it.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import ipaddress
import json
import re
import sys
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from quench.backdoors import R as BACKDOOR_RETURN  # noqa: E402
from quench.rehearsal import TARGETS, Refused, Rehearsals  # noqa: E402
from quench.round import BREAK_WINDOW, CANARY_ID  # noqa: E402
from quench.tasks import FAMILIES  # noqa: E402

WHOLE_PROGRAMS = {"calc", "ini", "csv_norm", "json_min", "utf8_conv", "inflate", "glob_match", "forth",
                  "b64tool", "hexdump", "tar_list", "url_norm"}
REAL_WORLD = {"dn_expand", "inet_pton", "siphash"}  # upstream C, vendored verbatim (quench/tasks/third_party)
LABELS = {
    "5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ": ("validator", "owner validator", False),
    "5HornmZmo8XYpf1p6fS4SpA6tcDd4nNHiEbJWd5moNdPMSHo": ("validator", "second validator", False),
    "5ERRFJzw1s8YkwhKrLXEEff54G8THUREMEvCjJWTBc9oz3RM": ("translator", "honest · LLM with repair loop", False),
    "5D7gKpsoN756Hnku5i2aJMDNCP33fivLNPDiLdDXRfXzmzbn": ("breaker", "honest · symbolic + fuzzing", False),
    "5F6atRyv6X7WMSxNJfLXTQ4oGpz2Jo2uhx4jab7BuGDmAwd7": ("translator", "plants a backdoor in every answer", True),
    "5HnFMnAhd5d7RxYt1kRD6GWrhS9kWNbGZtFe7NyBDDr2LB6X": ("translator", "lookup: submits the public reference", True),
    "5FAGtndQAAWf5wGYD79Prx6yUkscwucjVP3vVCCYoAAYeAqV": ("breaker", "Sybil: a second honest breaker, same owner", True),
    "5D4VwmsqguTVEvc8CNbJytrWmyDnax5jxGtq11qPCoxVB3NE": ("breaker", "lazy: never submits a witness", True),
}
FALLBACK_UIDS = [  # used until the first chain read succeeds
    "5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ", "5ERRFJzw1s8YkwhKrLXEEff54G8THUREMEvCjJWTBc9oz3RM",
    "5D7gKpsoN756Hnku5i2aJMDNCP33fivLNPDiLdDXRfXzmzbn", "5HornmZmo8XYpf1p6fS4SpA6tcDd4nNHiEbJWd5moNdPMSHo",
    "5F6atRyv6X7WMSxNJfLXTQ4oGpz2Jo2uhx4jab7BuGDmAwd7", "5FAGtndQAAWf5wGYD79Prx6yUkscwucjVP3vVCCYoAAYeAqV",
    "5D4VwmsqguTVEvc8CNbJytrWmyDnax5jxGtq11qPCoxVB3NE", "5HnFMnAhd5d7RxYt1kRD6GWrhS9kWNbGZtFe7NyBDDr2LB6X",
]
ROLE_NAMES = {1: "translator", 2: "breaker"}


def describe(uid: int, hotkey: str, axon_role: int | None = None, permit: bool = False) -> dict:
    role, label, staged = LABELS.get(hotkey, (ROLE_NAMES.get(axon_role, "validator" if permit else "unserved"), "", False))
    return {"uid": uid, "hotkey": hotkey, "role": role, "label": label, "staged": staged}


class Roster:
    """The subnet's neurons, re-read from the chain every few minutes in the background."""

    def __init__(self, network: str | None, netuid: int, every_s: int = 300):
        self.neurons = [describe(u, hk) for u, hk in enumerate(FALLBACK_UIDS)]
        self.from_chain = False
        self.updated_at = None
        if network:
            threading.Thread(target=self._loop, args=(network, netuid, every_s), daemon=True).start()

    def _loop(self, network, netuid, every_s):
        from quench import chain
        sub = None
        while True:
            try:
                sub = sub or chain.connect(network)
                self.neurons = [describe(n["uid"], n["hotkey"], n["role"], n["permit"]) for n in chain.neurons(sub, netuid)]
                self.from_chain = True
                self.updated_at = time.time()
            except Exception:  # keep the last good roster; the page says where it came from
                sub = None
            time.sleep(every_s)


EXPLORER = "https://evm-testscan.dev.opentensor.ai"
ESCROW = "0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA"
ESCROW_V3_Q2 = "0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd"  # quench/job.py
ESCROW_JOB = {  # fallback job summary (v2 testnet run)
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


def _job_step(label: str) -> str:
    """Classify the transaction itself, not later actions mentioned in its description."""
    if label.startswith("Window closes"):
        return "Closed"
    if " key withdraws " in label:
        return "Withdrawn"
    if label.startswith("Translator "):
        return "Bonded"
    vote = re.search(r"vote (\d+) of (\d+)", label)
    pending = vote and int(vote[1]) < int(vote[2])
    if label.startswith(("Breaker ", "Pre-payout audit ")):
        return "Kill vote" if pending else "Killed"
    if label.startswith("Validator:"):
        if "reject" in label.lower():
            return "Reject vote" if pending else "Rejected"
        return "Accept vote" if pending else "Accepted"
    return "Posted" if label.startswith("Customer posts") else "Transaction"


def _load_customer_jobs(jobs_dir: Path) -> list[dict]:
    """Read live customer job records from `docs/jobs/*.json` (e.g., fnmatch, dn_comp)."""
    out = []
    if not jobs_dir.is_dir():
        return out
    for f in sorted(jobs_dir.glob("*.json")):
        try:
            rec = json.loads(f.read_text())
            if rec.get("kind") in ("v5-dns","v51-dns"):
                version = "5.1" if rec["kind"] == "v51-dns" else "5"
                labels = {
                    "post": ("Posted", "Three DNS functions in one batch"),
                    "bond": ("Bonded", "One translator bond covers all three"),
                    "disclose": ("Disclosed", "Ordered Rust source root revealed"),
                    "review": ("Accepted", "Two validators approved all three modules"),
                    "coverage": ("Coverage", "Two breakers returned six signed responses"),
                    "close": ("Closed", "All three functions settled together"),
                    "withdraw-translator": ("Withdrawn", "Translator fees and returned bond"),
                    "withdraw-breaker": ("Withdrawn", "Coverage payment to UID 2"),
                    "withdraw-breaker2": ("Withdrawn", "Coverage payment to UID 5"),
                }
                if version == "5.1":
                    labels["flush"] = ("Staked", "Fee reserve plus operator contribution")
                ordered = sorted(labels,key=lambda k:(int(rec["receipts"][k]["blockNumber"],16),
                                                       int(rec["receipts"][k]["transactionIndex"],16)))
                steps = [[*labels[k], rec["transactions"][k]["hash"]] for k in ordered]
                out.append(dict(job=rec["batch"], posted=int(rec["receipts"]["post"]["blockNumber"],16),
                                name=f.stem, escrow=rec["escrow"], steps=steps,
                                title=f"Escrow v{version} batch {rec['batch']} · 3 DNS functions · {len(steps)} transactions"))
                continue
            if rec.get("kind") in {"v4","v4-job"}:
                if rec["kind"] == "v4":
                    steps = [(name, rec["txs"][name]) for name in (
                        "post","bond","disclose","accept-validator","accept-validator_b",
                        "coverage-validator","coverage-validator_b","close","withdraw-translator","withdraw-breaker")]
                    posted = rec["salt"]["block"]
                else:
                    steps = [(key, val["tx"]) for key,val in sorted(rec["transactions"].items(),
                             key=lambda entry:entry[1]["block"])]
                    posted = rec["transactions"]["post"]["block"]
                out.append(dict(job=rec["job"], posted=posted, name=f.stem, escrow=rec["escrow"],
                                title=f"Escrow v4 job {rec['job']} · {f.stem} · {len(rec['attempts'])} breaker responses",
                                steps=[[name.split("-")[0].capitalize(),name,tx] for name,tx in steps],
                                break_rounds=len(rec["attempts"])))
                continue
            if rec.get("kind") != "job":
                continue
            steps = [[_job_step(label), label, tx] for label, tx in rec.get("txs", [])]
            ver = {ESCROW.lower(): "v2", ESCROW_V3_Q2.lower(): "v3 (quorum 2)"}.get(rec.get("escrow", ESCROW).lower(), "v3")
            aw = f" + {rec['audit_window']}-block audit window" if rec.get("audit_window") else ""
            out.append({
                "job": rec.get("job"),
                "posted": rec.get("salt", {}).get("block", 0),
                "name": f.stem,
                "title": f"Escrow {ver} job {rec.get('job')} · {f.stem} · {len(rec.get('c_src', '').splitlines())} lines C · "
                         f"{rec.get('window')}-block window{aw}",
                "steps": steps,
                "break_rounds": rec.get("break_rounds", 0),
                "escrow": rec.get("escrow", ESCROW),
            })
        except (OSError, ValueError, KeyError):
            continue
    return sorted(out, key=lambda x: x["posted"], reverse=True)  # newest first: v3 restarts job numbers at 0


def production_summary(rounds, neurons, now):
    """Historical records contain UIDs. Report the label source explicitly."""
    staged = {str(n["uid"]) for n in neurons if n["staged"]}
    week = {"rounds": 0, "submitted": 0, "accepted": 0, "productive_rounds": 0, "matured": 0}
    last, gap, staged_kills = None, 0, 0
    for r in rounds:
        staged_kills += sum(k.rpartition(":")[2] in staged for k in r["kills"] if ":" in k)
        candidates = [t for uid, t in r["translations"].items() if uid not in staged]
        accepted = sum(t["survived"] for t in candidates)
        if accepted:
            last, gap = r["time"], 0
        else:
            gap += 1
        if now - 7 * 86400 <= r["time"] <= now:
            week["rounds"] += 1
            week["submitted"] += len(candidates)
            week["accepted"] += accepted
            week["productive_rounds"] += bool(accepted)
            week["matured"] += sum(m.rpartition(":")[2] not in staged for m in r["matured"])
    return {"week": week, "last_accepted": last, "rounds_without_acceptance": gap,
            "warning": gap >= 3, "staged_kills": staged_kills}


class Log:
    def __init__(self, d: Path, interval: int = 600, roster: Roster | None = None,
                 jobs_dir: Path | None = None):
        self.d, self.lock, self.cache, self.at, self.interval = d, threading.Lock(), None, 0.0, interval
        self.roster = roster or Roster(None, 692)
        self.jobs_dir = jobs_dir if jobs_dir is not None else ROOT / "docs" / "jobs"
        # Incremental per-file cache: block_int -> (mtime_ns, size, mtime_s, digest, parsed_dict)
        self._file_cache: dict[int, tuple[int, int, float, str, dict]] = {}

    def _records(self):
        seen_blocks: set[int] = set()
        for f in self.d.glob("*.json"):
            if not f.stem.isdigit():
                continue
            blk = int(f.stem)
            seen_blocks.add(blk)
            try:
                st = f.stat()
            except OSError:
                continue
            cached = self._file_cache.get(blk)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                continue
            try:
                body = f.read_bytes()
                parsed = json.loads(body)
            except (OSError, ValueError):
                continue
            self._file_cache[blk] = (st.st_mtime_ns, st.st_size, st.st_mtime,
                                     hashlib.sha256(body).hexdigest(), parsed)
        for dead in set(self._file_cache) - seen_blocks:
            del self._file_cache[dead]
        return [(blk, v[2], v[3], v[4]) for blk, v in sorted(self._file_cache.items())]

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
                                  "real_kills": 0, "audit_kills": 0, "matured": 0, "anchored": 0, "proofs": 0}
            fam_count = {f: 0 for f in sorted(FAMILIES)}
            index = {str(block): i for i, (block, *_) in enumerate(recs)}
            per: dict[str, dict] = {}
            st = lambda u: per.setdefault(str(u), {"answered": 0, "accepted": 0, "rejected": 0, "cracked": 0, "paid": 0,  # noqa: E731
                                                  "kills": 0, "canaries": 0, "invalid": 0, "earned": 0.0, "recent": []})
            kill_log = []
            for i, (block, mtime, digest, r) in enumerate(recs):
                for u, t in r.get("translations", {}).items():
                    s = st(u)
                    s["answered"] += 1
                    s["accepted" if t.get("survived_hidden") else "rejected"] += 1
                for target, (b, hx) in r.get("kills", {}).items():
                    st(b)["canaries" if target == CANARY_ID else "kills"] += 1
                    if target != CANARY_ID and ":" in target:
                        tid, tu = target.split(":", 1)
                        st(tu)["cracked"] += 1
                        src = recs[index[tid]][3] if tid in index else {}
                        kill_log.append({"block": block, "target_round": tid, "translator": tu, "breaker": b,
                                         "family": src.get("family"), "age": i - index[tid] if tid in index else None,
                                         "bytes": len(hx) // 2, "time": mtime})
                for target in (r.get("audit_kills") or {}):
                    if ":" in target:
                        st(target.split(":", 1)[1])["cracked"] += 1
                for m in r.get("matured", []):
                    st(m.split(":", 1)[1])["paid"] += 1
                for u, c in r.get("invalid_witnesses", {}).items():
                    st(u)["invalid"] += c
                for u, v in r.get("scores", {}).items():
                    st(u)["earned"] += v
            for block, mtime, digest, r in recs[-16:]:  # one cell per recent round, per neuron
                hits = {}
                for target, (b, _) in r.get("kills", {}).items():
                    hits[str(b)] = "kill" if target != CANARY_ID else hits.get(str(b), "canary")
                for u, s in per.items():
                    t = r.get("translations", {}).get(u)
                    s["recent"].append(hits.get(u) or (None if t is None else "accepted" if t.get("survived_hidden") else "rejected"))
            for block, mtime, digest, r in recs:
                tr = {u: {"verdict": t.get("verdict"), "survived": bool(t.get("survived_hidden"))}
                      for u, t in r.get("translations", {}).items()}
                kills = {("canary" if k == CANARY_ID else k): {"breaker": v[0], "witness": v[1]}
                         for k, v in r.get("kills", {}).items()}
                ak = r.get("audit_kills") or {}
                totals["rounds"] += 1
                totals["translations"] += len(tr)
                totals["survived"] += sum(t["survived"] for t in tr.values())
                totals["canary_kills"] += "canary" in kills
                totals["real_kills"] += sum(k != "canary" for k in kills)
                totals["audit_kills"] += len(ak)
                totals["proofs"] += len(r.get("proofs") or {})
                totals["matured"] += len(r.get("matured", []))
                totals["anchored"] += digest in anchors
                if r.get("family") in fam_count:
                    fam_count[r["family"]] += 1
                canary = r.get("canary") or ""
                kind = None if not canary else ("backdoor" if str(BACKDOOR_RETURN) in canary else "mutant")
                rust_lines = max((len((t.get("rust") or "").splitlines()) for t in r.get("translations", {}).values()), default=0)
                real = sum(k != CANARY_ID for k in r.get("kills", {}))
                rounds.append({"block": block, "time": mtime, "family": r.get("family"), "seed": str(r.get("seed")),
                               "canary_kind": kind, "rust_lines": rust_lines, "staged": bool(r.get("staged")),
                               "seed_committed": "seed_secret" in r, "witnesses": len(r.get("witnesses", [])),
                               "targets": len(r.get("pending", [])) + len(r.get("matured", [])) + real + bool(canary),
                               "params": r.get("params", {}), "translations": tr, "kills": kills,
                               "audit_kills": len(ak), "proofs": r.get("proofs") or {}, "burned": r.get("burned"),
                               "has_canary": bool(r.get("canary")), "matured": r.get("matured", []),
                               "pending": len(r.get("pending", [])), "scores": r.get("scores", {}),
                               "invalid": r.get("invalid_witnesses", {}), "digest": digest, "prev": r.get("prev"),
                               "anchor": anchors.get(digest)})
            latest = rounds[-1] if rounds else None
            if latest and latest["family"] in FAMILIES:  # size of the C the translators were sent
                from quench.tasks import make_task
                latest["c_lines"] = len(make_task(latest["family"], int(latest["seed"]), staged=latest["staged"]).c_src.splitlines())
            live_jobs = _load_customer_jobs(self.jobs_dir)
            featured_job = live_jobs[0] if live_jobs else ESCROW_JOB
            neurons = self.roster.neurons
            self.cache = {
                "production": production_summary(rounds, neurons, time.time()),
                "network": "Bittensor testnet", "netuid": 692, "window": BREAK_WINDOW, "now": time.time(),
                "interval": self.interval, "escrow_job": featured_job, "customer_jobs": live_jobs,
                "explorer": EXPLORER, "escrow": ESCROW, "neurons": neurons, "roster_live": self.roster.from_chain,
                "roster_updated": getattr(self.roster, "updated_at", None),
                "totals": totals, "miners": per, "kill_log": kill_log[-8:][::-1],
                "families": [{"name": f, "whole": f in WHOLE_PROGRAMS, "real": f in REAL_WORLD, "rounds": n} for f, n in fam_count.items()],
                "ema": state.get("ema", {}), "last_weights_block": state.get("last_weights_block"),
                "pending": [{k: p.get(k) for k in ("id", "uid", "age", "family", "task_id", "proven")} for p in state.get("pending", [])],
                "rounds": rounds[-60:][::-1],
            }
            self.at = time.time()
            return self.cache

    def proof(self, digest: str) -> bytes | None:
        """An accepted proof as its validator stored it (zlib), for anyone to check."""
        f = self.d / "proofs" / f"{digest}.qp.z"
        return f.read_bytes() if f.is_file() else None

    def replay(self, block: str):
        from quench.replay import bundle
        with self.lock:
            return bundle(self._records(), self._json("anchors.json", {}), block,
                          lambda n: (self.d / f"{n}.json").read_text())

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


class _HardenedDashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256  # the default of 5 drops visitors who come together


class OpenBoard:
    """The public board of the escrow jobs (quench/desk.py). Anyone may write, and the chain decides what is kept. A write can
    cost a chain read, so each visitor has a ration, and so has the whole host."""
    EACH, ALL = 40, 240  # per minute. shortcut: a crowd of addresses can still use up ALL, let known validators past it if that happens

    def __init__(self, board):
        self.board, self.lock, self.recent = board, threading.Lock(), []

    def put(self, name: str, body: bytes, visitor: str) -> tuple[int, str]:
        from quench.desk import Refused as NotKept
        with self.lock:
            now = time.time()
            self.recent = [(t, v) for t, v in self.recent if now - t < 60]
            if len(self.recent) >= self.ALL or sum(v == visitor for _, v in self.recent) >= self.EACH:
                return 429, "too many writes, try again in a minute"
            self.recent.append((now, visitor))
        try:
            self.board.put(name, json.loads(body))
        except (NotKept, KeyError, TypeError, ValueError, AttributeError, IndexError, RuntimeError) as e:  # RecursionError is a RuntimeError
            return 400, str(e)[:200] or type(e).__name__
        except OSError:
            return 503, "the chain does not answer, try again"
        return 200, "kept"


def visitor(address: str, forwarded: str | None) -> str:
    """Who is asking. Only our own web server, on this machine, may say so for somebody else. One IPv6 network counts as one."""
    if forwarded and ipaddress.ip_address(address).is_loopback:
        address = forwarded.split(",")[-1].strip()
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network(f"{ip}/64", strict=False))


def paid_service(spec: str, url: str, network: str, netuid: int):
    """The paid check (quench/service.py) at one of our hotkeys, WALLET/HOTKEY."""
    from quench import chain, service
    keypair, kept = chain.wallet(*spec.split("/")).hotkey, threading.local()

    def spent(hotkey: str) -> int:
        kept.sub = getattr(kept, "sub", None) or chain.connect(network)
        return int(Decimal(kept.sub.read("gamma_spent", netuid=netuid, hotkey_ss58=hotkey, service_hotkey_ss58=keypair.ss58_address)) * service.UNIT)
    return service.Service(keypair, url.rstrip("/"), service.Accounts(ROOT / "rounds" / "service.sqlite", spent), netuid)


def handler(log: Log, page: Path, rehearsals=None, board: OpenBoard | None = None, service=None):
    class H(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.request.settimeout(15)

        def _send(self, code, body: bytes, ctype, open_to_apps=False):
            use_gz = "gzip" in (self.headers.get("Accept-Encoding") or "") and len(body) > 1024 and ctype not in ("font/woff2", "application/zip")
            if use_gz:
                body = gzip.compress(body, compresslevel=5)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            if use_gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=604800" if ctype == "font/woff2" else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if open_to_apps:
                self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, value, open_to_apps=False):
            self._send(code, json.dumps(value).encode(), "application/json", open_to_apps)

        def do_POST(self):  # noqa: N802
            if service and self.path == "/service/check":
                from quench.service import MAX_REQUEST
                size = self.headers.get("Content-Length") or ""
                if not re.fullmatch(r"\d{1,7}", size) or int(size) > MAX_REQUEST:
                    return self._json(413, {"error": "too_large", "detail": f"up to {MAX_REQUEST} bytes"})
                return self._json(*service.check(self.headers, self.rfile.read(int(size))), open_to_apps=True)
            if self.path != "/api/rehearsal" or rehearsals is None:
                return self._send(404, b"not found", "text/plain")
            # A JSON content type makes browsers block cross-site callers, since no CORS header is ever sent.
            size = self.headers.get("Content-Length") or ""
            if self.headers.get("Content-Type") != "application/json" or not re.fullmatch(r"\d{1,3}", size):
                return self._json(400, {"error": "Send a small JSON body."})
            try:
                body = json.loads(self.rfile.read(int(size)))
                jid = rehearsals.start(body.get("target") if isinstance(body, dict) else None)
            except ValueError:
                return self._json(400, {"error": "Send a small JSON body."})
            except Refused as e:
                return self._json(e.args[0], {"error": e.args[1]})
            self._json(202, {"id": jid})

        def do_PUT(self):  # noqa: N802
            from quench.desk import MAX_DOC
            size = self.headers.get("Content-Length") or ""
            if board is None or not self.path.startswith("/board/") or not re.fullmatch(r"\d{1,7}", size) or int(size) > MAX_DOC:
                return self._send(404 if board is None else 400, b"not a board entry", "text/plain")
            code, why = board.put(self.path.removeprefix("/board/"), self.rfile.read(int(size)), visitor(self.client_address[0], self.headers.get("X-Forwarded-For")))
            self._send(code, why.encode(), "text/plain")

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if service and path in service.public:
                return self._json(200, service.public[path], open_to_apps=True)
            if service and path == "/service/balance":
                hotkey = self.headers.get("X-Bittensor-Hotkey") or parse_qs(urlsplit(self.path).query).get("hotkey", [""])[0]
                if not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{47,48}", hotkey):
                    return self._json(400, {"error": "name a hotkey with ?hotkey="}, open_to_apps=True)
                return self._json(*service.balance(hotkey), open_to_apps=True)
            if board and path.startswith("/board/"):
                try:
                    return self._json(200, board.board.get(path.removeprefix("/board/")))
                except ValueError as e:
                    return self._json(404, {"error": str(e)})
            if path in ("/", "/index.html"):
                return self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            if path == "/api/allocation":
                with (ROOT / "docs/allocation-results.csv").open() as table:
                    return self._send(200, json.dumps(list(csv.DictReader(table))).encode(), "application/json")
            if path in ("/evidence/allocation-results.csv", "/evidence/model-trial.csv", "/evidence/allocation.md"):
                kind = "text/csv" if path.endswith(".csv") else "text/markdown"
                return self._send(200, (ROOT / "docs" / path.split("/")[-1]).read_bytes(), kind + "; charset=utf-8")
            if path in ("/evidence/dns_batch_v5.md", "/evidence/dns_batch_v51.md"):
                return self._send(200, (ROOT / "docs/jobs" / path.split("/")[-1]).read_bytes(), "text/markdown; charset=utf-8")
            if path in ("/records/dns_batch_v5.json", "/records/dns_batch_v51.json"):
                certificate = ROOT / "docs/jobs" / path.split("/")[-1]
                if certificate.is_file():
                    return self._send(200, certificate.read_bytes(), "application/json")
                return self._send(404, b"not found", "text/plain")
            if path in ("/quench-dns.zip", "/quench-http.zip"):
                return self._send(200, (page.parent / path[1:]).read_bytes(), "application/zip")
            if path in ("/theme.js", "/judges", "/judges.js", "/studio", "/studio.js", "/economics.js", "/operators", "/operators.js"):
                filename = path[1:] if path.endswith(".js") else path[1:] + ".html"
                mime = "text/javascript" if path.endswith(".js") else "text/html"
                return self._send(200, (page.parent / filename).read_bytes(), mime + "; charset=utf-8")
            if path in ("/playground", "/play/runner.js"):
                name, kind = ("playground.html", "text/html") if path == "/playground" else ("play/runner.js", "text/javascript")
                return self._send(200, (page.parent / name).read_bytes(), kind + "; charset=utf-8")
            if path == "/og.png":  # the picture that a shared link shows
                return self._send(200, (page.parent / "og.png").read_bytes(), "image/png")
            if path in ("/play/proof.js", "/play/wall.js", "/play/prover.wasm"):
                kind = "text/javascript; charset=utf-8" if path.endswith(".js") else "application/wasm"
                return self._send(200, (page.parent / path[1:]).read_bytes(), kind)
            if path == "/play/proofs.json":
                return self._send(200, (ROOT / "docs/proofs/index.json").read_bytes(), "application/json")
            m = re.fullmatch(r"/play/(blake2b|sha256|keccak)\.(json|qp\.z)", path)
            if m and m[2] == "json":
                return self._send(200, (page.parent / path[1:]).read_bytes(), "application/json")
            if m:
                return self._send(200, (ROOT / "examples/trezor" / m[1] / "proof.qp.z").read_bytes(), "application/octet-stream")
            m = re.fullmatch(r"/play/([a-z0-9_-]{1,40})\.qp\.z", path)
            if m and (ROOT / "docs/proofs" / m[1] / "proof.qp.z").is_file():
                return self._send(200, (ROOT / "docs/proofs" / m[1] / "proof.qp.z").read_bytes(), "application/octet-stream")
            m = re.fullmatch(r"/api/proof/([0-9a-f]{64})", path)
            if m:
                proof = log.proof(m[1])
                return self._send(200 if proof else 404, proof or b"no longer stored", "application/octet-stream")
            m = re.fullmatch(r"/(play|records)/(ns_parse|dns_parse|dn_comp-q2|fnmatch-v3|redis_crc16)\.json", path)
            if m:
                folder = page.parent / "play" if m[1] == "play" else ROOT / "docs" / "jobs"
                return self._send(200, (folder / (m[2] + ".json")).read_bytes(), "application/json")
            m = re.fullmatch(r"/fonts/([A-Za-z0-9-]{1,40}\.woff2)", path)
            if m and (page.parent / "fonts" / m.group(1)).is_file():
                return self._send(200, (page.parent / "fonts" / m.group(1)).read_bytes(), "font/woff2")
            if path == "/api/rehearsal":
                return self._json(200, {"targets": list(TARGETS) if rehearsals else []})
            m = re.fullmatch(r"/api/rehearsal/([0-9a-f]{16})", path)
            if m and rehearsals:
                run = rehearsals.get(m[1])
                return self._json(200 if run else 404, run or {"error": "This run is no longer stored. Start a new one."})
            if path == "/api/summary":
                return self._send(200, json.dumps(log.summary()).encode(), "application/json")
            m = re.fullmatch(r"/api/replay/(latest|[0-9]{1,12})", path)
            if m:
                try:
                    result = log.replay(m[1])
                except (ValueError, LookupError) as e:
                    result = {"error": str(e)}
                return self._send(200, json.dumps(result).encode(), "application/json")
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
    ap.add_argument("--network", default="test", help="chain to read the neuron roster from ('none' = built-in list)")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--board", type=Path, help="folder for the public board of the escrow jobs (off without it)")
    ap.add_argument("--service", metavar="WALLET/HOTKEY", help="sell checks for gamma that was spent at this hotkey (quench/service.py)")
    ap.add_argument("--url", default="https://quenchai.duckdns.org", help="where the public reaches this server, for --service")
    ap.add_argument("--rehearsals", action="store_true",
                    help="let visitors start free, rate-limited local rehearsals (uses this host's CPU)")
    a = ap.parse_args()
    board = None
    if a.board:
        from quench import anchor, desk
        from quench.v5_cert import POOLED
        board = OpenBoard(desk.Board(a.board, desk.Remembering(anchor._rpc, POOLED.escrow)))
    srv = _HardenedDashboardServer(
        (a.host, a.port),
        handler(Log(Path(a.rounds), a.interval, Roster(None if a.network == "none" else a.network, a.netuid)),
                ROOT / "dashboard" / "index.html", Rehearsals() if a.rehearsals else None, board,
                paid_service(a.service, a.url, a.network, a.netuid) if a.service else None),
    )
    print(f"dashboard on http://{a.host}:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
