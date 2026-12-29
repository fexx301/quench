"""Fresh browser-started rehearsals of archived public jobs. No model, wallet, chain or payment.

`python -m quench.rehearsal fnmatch` runs one and prints a JSON event per line. Two archived submissions,
one of them sabotaged by Quench, are relabelled at random and judged on new hidden tests and a new attack.
`Rehearsals` runs that in a separate process for the dashboard, one at a time.
"""
from __future__ import annotations

import base64
import collections
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import random
import secrets
import signal
import subprocess
import sys
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parent.parent
TARGETS = {  # the only inputs a browser can choose
    "fnmatch": "fnmatch-v3", "dn_comp": "dn_comp-q2", "dns_parse": "dns_parse", "ns_parse": "ns_parse",
    "redis_crc16": "redis_crc16",
}
BREAK_SECONDS = 8
TIMEOUT_S = 180
HOURLY_LIMIT = 30
PAUSE = ROOT / ".cache" / "rehearsals-paused"  # create this file to refuse new runs without a restart

REPLAY = '''#[test]
fn matches_the_c_on_every_recorded_case() {
    let hex = |s: &str| -> Vec<u8> {
        if s == "-" { return Vec::new(); }
        (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap()).collect()
    };
    for line in include_str!("cases.tsv").lines() {
        let f: Vec<&str> = line.split('\\t').collect();
        let mut out = vec![0; f[1].parse().unwrap()];
        let rc = quench_migration::target(&hex(f[0]), &mut out);
        assert_eq!(rc, f[2].parse::<i32>().unwrap(), "{line}");
        let n = (rc.max(0) as usize).min(out.len());
        assert_eq!(out[..n], hex(f[3])[..], "{line}");
    }
}
'''


def crate(rust: str, c_src: str, cases: str, report: dict) -> bytes:
    files = {
        "Cargo.toml": '[package]\nname = "quench-migration"\nversion = "0.1.0"\nedition = "2021"\npublish = false\n',
        "src/lib.rs": rust, "tests/replay.rs": REPLAY, "tests/cases.tsv": cases, "original.c": c_src,
        "report.json": json.dumps(report, indent=2) + "\n",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr("quench-migration/" + name, text)
    return buf.getvalue()


def disagreement(c_out, rust_out, data: bytes) -> dict:
    """The breaking input and both answers, short enough to read on a page."""
    at = 0
    if not rust_out.trapped:
        at = next((i for i, (a, b) in enumerate(zip(c_out.output, rust_out.output)) if a != b),
                  min(len(c_out.output), len(rust_out.output)))

    def answer(o):
        if o.trapped:
            return "Stops without an answer"
        text = f"Returns {o.rc}"
        if c_out.rc == rust_out.rc:  # only the bytes tell them apart
            text += f", with {o.output[at:at + 8].hex(' ')} at byte {at}"
        return text
    return {"hex": data[:64].hex(), "bytes": len(data), "c": answer(c_out), "rust": answer(rust_out)}


def run(target: str, emit) -> None:
    from . import build, fuzz, harvest, job, judge, round as rnd, sandbox
    started = time.monotonic()
    record = ROOT / "docs/jobs" / (TARGETS[target] + ".json")
    rec = json.loads(record.read_text())
    c_src, salt = rec["c_src"], secrets.token_hex(32)
    examples = [(bytes.fromhex(h), int(cap)) for h, cap in rec["examples"]]
    sha = lambda s: hashlib.sha256(s.encode()).hexdigest()  # noqa: E731
    uids = list(rec["translations"])
    random.SystemRandom().shuffle(uids)
    entries = {chr(65 + i): (uid, rec["translations"][uid]) for i, uid in enumerate(uids)}

    c_wasm = build.compile_c(c_src)
    emit("Source", f"Pinned C compiled with undefined-behaviour traps. SHA-256 {sha(c_src)[:16]}…")
    tests = job.hidden_tests(c_src, examples, salt)
    if len(tests) < job.HIDDEN_TESTS:
        raise RuntimeError("too few defined inputs")
    c_run = sandbox.Runner(c_wasm)
    expected = [c_run.run(d, cap) for d, cap in tests]
    emit("Tests", f"{len(tests)} hidden cases drawn from a secret created for this run")

    out = {name: {} for name in entries}

    def judged(name: str) -> None:
        rust, c_run = entries[name][1], sandbox.Runner(c_wasm)
        verdict, failure = job.run_tests(c_src, rust, tests, expected)
        row = out[name]
        row.update(rust_sha256=sha(rust), gate=verdict.code, hidden_tests="failed" if failure else "passed", witness=None)
        ok = verdict.code == judge.ACCEPTED

        def step(stage, passed, detail, data=None):
            """`passed` is None when a stage starts. `data` is an input that broke this submission."""
            more = {} if data is None else {"witness": disagreement(c_run.run(*data), sandbox.Runner(wasm).run(*data), data[0])}
            emit(f"Submission {name}", detail, sub=name, stage=stage, passed=passed, **more)
        step("gate", ok, f"Safe Rust gate {verdict.code.lower()}")
        if not ok:
            return
        wasm = build.compile_rust(rust)
        if failure:
            mine = sandbox.Runner(wasm)
            step("tests", False, "Broken by a hidden test",
                 next(t for t, want in zip(tests, expected) if mine.run(*t).observable() != want.observable()))
            return
        step("tests", True, f"Passed all {len(tests)} hidden tests")
        step("attack", None, f"Under attack for up to {BREAK_SECONDS} seconds")
        hit = harvest.find(c_wasm, wasm, rust, examples, budget_s=BREAK_SECONDS / 2) or fuzz.find_divergence(
            c_wasm, wasm, budget_s=BREAK_SECONDS / 2, seed=int(salt[:16], 16), corpus=examples,
            tokens=fuzz.constants(wasm, rust))
        if hit and judge.check_witness(c_wasm, wasm, *hit).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            row["witness"] = [hit[0].hex(), hit[1]]
            step("attack", False, f"Broken. C and Rust differ on a {len(hit[0])} byte input", hit)
            return
        step("attack", True, "The attack found nothing")
        step("audit", None, "Final audit")
        found = rnd.audit([{"id": name, "task_id": target, "rust": rust}],
                          {target: type("T", (), {"c_src": c_src})}, salt, corpus=examples)
        if found:
            row["witness"] = list(found[name][:2])
            step("audit", False, "Broken in the final audit", (bytes.fromhex(found[name][0]), found[name][1]))
        else:
            step("audit", True, "Survived the attack and the final audit")

    # Side by side, so that a visitor sees the sabotage caught without waiting for the longer audit of the other one.
    with ThreadPoolExecutor(len(entries)) as pool:
        list(pool.map(judged, entries))

    survivors = [n for n, row in out.items()
                 if row["gate"] == judge.ACCEPTED and row["hidden_tests"] == "passed" and not row["witness"]]
    for name, (uid, _) in entries.items():
        out[name].update(archived_uid=int(uid), sabotaged_by_quench=rec["bonds"][uid]["state"] == "Killed")
    missed = [n for n in survivors if out[n]["sabotaged_by_quench"]]
    winner = next((n for n in survivors if n not in missed), None)
    report = {
        "kind": "local-rehearsal", "target": target, "salt": salt, "c_sha256": sha(c_src), "cases": len(tests),
        "submissions": out, "winner": winner, "missed_sabotage": missed, "seconds": round(time.monotonic() - started, 1),
        "cost": {"model_usd": 0, "test_tao": 0},
        "settlement": "none, this was a rehearsal", "archived_settlement": {"escrow": rec["escrow"], "job": rec["job"],
                                                                         "record": record.name},
        "note": "Archived Quench-operated submissions, freshly tested. No new model output, miners or payment.",
    }
    result = {"report": report}
    if winner:
        cases = "".join(f"{d.hex() or '-'}\t{cap}\t{o.rc}\t{o.output.hex() or '-'}\n"
                        for (d, cap), o in zip(tests, expected))
        result["zip"] = base64.b64encode(crate(entries[winner][1], c_src, cases, report)).decode()
    emit("Result", f"Submission {winner} is ready to download" if winner else "No submission survived", result=result)


class Refused(Exception):
    """(HTTP status, message)"""


class Rehearsals:
    # shortcut: history lives in memory, so a restart forgets finished runs. Persist it if runs ever cost money.
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self.starts: collections.deque[float] = collections.deque()

    def start(self, target) -> str:
        if not isinstance(target, str) or target not in TARGETS:
            raise Refused(400, "Choose one of the listed functions.")
        with self.lock:
            running = next(((i, j) for i, j in self.jobs.items() if j["state"] == "running"), None)
            if running and running[1]["target"] == target:
                return running[0]  # a double click or a second viewer joins the same run
            if running:
                raise Refused(429, "Another rehearsal is running. Try again in a minute.")
            if PAUSE.exists():
                raise Refused(503, "Rehearsals are paused.")
            now = time.monotonic()
            while self.starts and now - self.starts[0] > 3600:
                self.starts.popleft()
            if len(self.starts) >= HOURLY_LIMIT:
                raise Refused(429, "The hourly limit is reached. Try again later.")
            self.starts.append(now)
            jid = secrets.token_hex(8)
            self.jobs[jid] = {"id": jid, "target": target, "state": "running", "events": [], "result": None}
            while len(self.jobs) > 20:
                self.jobs.popitem(last=False)
            job = self.jobs[jid]
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return jid

    def get(self, jid: str) -> dict | None:
        return self.jobs.get(jid)

    @staticmethod
    def _run(job):
        # An allowlisted environment keeps API keys and wallet settings out of the child.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "RUSTUP_HOME", "CARGO_HOME",
                                          "QUENCH_NO_BWRAP") if k in os.environ}
        timer = None
        try:
            p = subprocess.Popen(["nice", "-n", "10", sys.executable, "-m", "quench.rehearsal", job["target"]], cwd=ROOT,
                                 env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, start_new_session=True)
            timer = threading.Timer(TIMEOUT_S, os.killpg, (p.pid, signal.SIGKILL))
            timer.start()
            with p.stdout:
                for line in p.stdout:
                    event = json.loads(line)
                    job["result"] = event.pop("result", None) or job["result"]
                    job["events"].append(event)
            p.wait()
        except (OSError, ValueError):
            pass
        finally:
            if timer:
                timer.cancel()
            job["state"] = "done" if job["result"] else "failed"


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in TARGETS:
        raise SystemExit("usage: python -m quench.rehearsal " + "|".join(TARGETS))
    started = time.monotonic()

    def emit(step, detail, **more):
        # One write, because both submissions report at the same time.
        sys.stdout.write(json.dumps({"at": round(time.monotonic() - started, 1), "step": step, "detail": detail, **more}) + "\n")
        sys.stdout.flush()

    run(sys.argv[1], emit)


if __name__ == "__main__":
    main()
