import base64
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from zipfile import ZipFile

import pytest

from neurons import dashboard as d
from quench import rehearsal

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def server(tmp_path):
    made = []

    def make(rehearsals):
        srv = d._HardenedDashboardServer(("127.0.0.1", 0), d.handler(
            d.Log(tmp_path, 600, d.Roster(None, 692)), ROOT / "dashboard/index.html", rehearsals))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        made.append(srv)

        def call(path="", body=None, kind="application/json"):
            data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/rehearsal{path}", data,
                                         {"Content-Type": kind} if data is not None else {})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                text = e.read()
                return e.code, json.loads(text) if text[:1] == b"{" else text
        return call
    yield make
    for srv in made:
        srv.shutdown()
        srv.server_close()


def test_browser_run_catches_the_sabotage_and_packages_the_survivor(server, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "must-not-reach-the-child")
    seen = {}
    popen = rehearsal.subprocess.Popen
    monkeypatch.setattr(rehearsal.subprocess, "Popen", lambda *a, **k: seen.update(k["env"]) or popen(*a, **k))
    call = server(rehearsal.Rehearsals())
    status, first = call(body={"target": "dns_parse"})
    assert status == 202
    assert call(body={"target": "dns_parse"})[1] == first  # double click
    assert call(body={"target": "fnmatch"})[0] == 429
    deadline = time.monotonic() + 90
    while (run := call("/" + first["id"])[1])["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.2)
    assert run["state"] == "done" and len(run["events"]) >= 6
    assert not [k for k in seen if "KEY" in k or "TOKEN" in k or "SECRET" in k]
    report = run["result"]["report"]
    stages = {n: [(e["stage"], e["passed"]) for e in run["events"] if e.get("sub") == n] for n in "AB"}
    assert stages[report["winner"]] == [("gate", True), ("tests", True), ("attack", None), ("attack", True), ("audit", None), ("audit", True)]
    loser = stages["B" if report["winner"] == "A" else "A"]
    assert [p for _, p in loser].count(False) == 1 and loser[-1][1] is False
    shown = [e["witness"] for e in run["events"] if "witness" in e]
    assert len(shown) == 1 and shown[0]["c"] != shown[0]["rust"] and set(shown[0]) == {"hex", "bytes", "c", "rust"}
    good, bad = (next(v for v in report["submissions"].values() if v["sabotaged_by_quench"] is flag) for flag in (False, True))
    assert not report["missed_sabotage"] and (bad["witness"] or bad["hidden_tests"] == "failed")
    assert good["witness"] is None and report["submissions"][report["winner"]] == good
    with ZipFile(io.BytesIO(base64.b64decode(run["result"]["zip"]))) as z:
        record = json.loads((ROOT / "docs/jobs/dns_parse.json").read_text())
        assert z.read("quench-migration/src/lib.rs").decode() == record["translations"]["1"]
        assert len(z.read("quench-migration/tests/cases.tsv").splitlines()) == report["cases"] == 400


def test_disagreement_is_described_for_every_kind_of_difference():
    from quench.sandbox import Outcome
    def out(rc, data=b"", trapped=False):
        return Outcome(trapped, False, None if trapped else rc, data, 1)
    say = lambda c, r, d=b"ab": rehearsal.disagreement(c, r, d)  # noqa: E731
    assert (say(out(1), out(2))["c"], say(out(1), out(2))["rust"]) == ("Returns 1", "Returns 2")
    assert say(out(1), out(0, trapped=True))["rust"] == "Stops without an answer"
    same_code = say(out(3, b"abc"), out(3, b"abd"))
    assert same_code["c"] == "Returns 3, with 63 at byte 2" and same_code["rust"] == "Returns 3, with 64 at byte 2"
    long = say(out(1), out(2), b"x" * 100)
    assert long["bytes"] == 100 and len(long["hex"]) == 128


def test_refusals(server, monkeypatch, tmp_path):
    runs = rehearsal.Rehearsals()
    monkeypatch.setattr(runs, "_run", lambda job: job.update(state="failed"))
    call = server(runs)
    for body in ({"target": "../secret"}, {"target": ["fnmatch"]}, {}, [], b"not json", b"\xff"):
        assert call(body=body)[0] == 400
    assert call(body=b"{}" + b" " * 1000)[0] == 400
    assert call(body={"target": "fnmatch"}, kind="text/plain")[0] == 400  # what a cross-site form can send
    assert call("/" + "0" * 16)[0] == 404
    monkeypatch.setattr(rehearsal, "PAUSE", tmp_path / "paused")
    (tmp_path / "paused").touch()
    assert call(body={"target": "fnmatch"})[0] == 503
    (tmp_path / "paused").unlink()
    monkeypatch.setattr(rehearsal, "HOURLY_LIMIT", 2)
    codes = []
    for _ in range(3):
        codes.append(call(body={"target": "fnmatch"})[0])
        time.sleep(0.05)
    assert codes == [202, 202, 429]


def test_a_hung_run_is_stopped_and_reported(monkeypatch):
    popen = rehearsal.subprocess.Popen
    monkeypatch.setattr(rehearsal, "TIMEOUT_S", 0.3)
    monkeypatch.setattr(rehearsal.subprocess, "Popen", lambda cmd, **k: popen(["sleep", "30"], **k))
    runs, start = rehearsal.Rehearsals(), time.monotonic()
    job = runs.get(runs.start("fnmatch"))
    while job["state"] == "running" and time.monotonic() - start < 10:
        time.sleep(0.05)
    assert job["state"] == "failed" and time.monotonic() - start < 10
    assert runs.start("dn_comp") != job["id"]


def test_off_by_default(server):
    call = server(None)
    assert call() == (200, {"targets": []})
    assert call(body={"target": "fnmatch"})[0] == 404


def test_the_runner_cannot_reach_a_model_or_chain():
    source = (ROOT / "quench/rehearsal.py").read_text()
    assert not re.search(r"translate\b|escrow_call|urllib|socket|chain\.", source.split('"""', 2)[2])
