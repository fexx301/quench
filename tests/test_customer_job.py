import runpy
from pathlib import Path

from quench import build, job, sandbox

JOB = Path(__file__).resolve().parent.parent / "examples" / "jobs" / "fnmatch"


def test_fnmatch_job_is_vendored_musl_plus_glue_and_examples_match_the_hand_worked_results():
    m = runpy.run_path(str(JOB / "make.py"))
    assert m["job_c"]() == (JOB / "job.c").read_text()          # job.c is derived, not hand-edited
    ex = job.load_examples((JOB / "examples.txt").read_text())
    assert [d for d, _ in ex] == [m["encode"](f, p, s) for f, p, s, _ in m["EXAMPLES"]]
    c = build.compile_c((JOB / "job.c").read_text())
    assert [sandbox.run(c, d, cap).observable() for d, cap in ex] == [(1, bytes([w])) for *_, w in m["EXAMPLES"]]


def test_job_hidden_tests_are_a_function_of_the_salt_and_stay_in_cs_domain():
    c_src = (JOB / "job.c").read_text()
    ex = job.load_examples((JOB / "examples.txt").read_text())
    a, b = job.hidden_tests(c_src, ex, "s1"), job.hidden_tests(c_src, ex, "s2")
    assert a == job.hidden_tests(c_src, ex, "s1") and a != b and len(a) == job.HIDDEN_TESTS
    c = build.compile_c(c_src)
    assert a[:len(ex)] == ex and not any(sandbox.run(c, d, cap).trapped for d, cap in a)


def test_job_record_check_reruns_tests_and_audit_and_catches_an_edited_translation():
    import hashlib
    from quench.tasks import FAMILIES, hidden_inputs, make_task
    task = make_task("leb128", 70)                     # any C with one target(); its reference Rust is the translation
    rust = task.render(FAMILIES["leb128"].rust_reference)
    ex = hidden_inputs(task, 16, salt="customer")
    rec = {"kind": "job", "job": 9, "escrow": "0x0", "code": "abc", "c_src": task.c_src, "salt": {"block": 1, "hash": "0x01"},
           "examples": [[d.hex(), cap] for d, cap in ex], "translations": {"1": rust},
           "bonds": {"1": {"idx": 0, "rust_sha256": hashlib.sha256(rust.encode()).hexdigest(), "state": "Survived"}}}
    assert all(ok for _, ok, _ in job.check(rec))
    rec["translations"]["1"] = rust.replace("pub fn target", "pub fn target ", 1)   # edited after bonding
    assert not all(ok for _, ok, _ in job.check(rec))


def test_dn_comp_job_is_vendored_musl_plus_glue_and_matches_the_hand_worked_messages():
    d = JOB.parent / "dn_comp"
    m = runpy.run_path(str(d / "make.py"))
    assert m["job_c"]() == (d / "job.c").read_text()
    ex = job.load_examples((d / "examples.txt").read_text())
    hand = m["EXAMPLES"]
    assert [x for x, _ in ex[:len(hand)]] == [m["encode"](h, names) for h, names, *_ in hand]
    c = build.compile_c((d / "job.c").read_text())
    assert [sandbox.run(c, x, cap).observable() for x, cap in ex[:len(hand)]] == \
        [(rc, msg if rc >= 0 else b"") for *_, rc, msg in hand]


def test_dns_parse_job_is_vendored_musl_plus_harness_and_matches_hand_worked_packets():
    d = JOB.parent / "dns_parse"
    m = runpy.run_path(str(d / "make.py"))
    assert m["job_c"]() == (d / "job.c").read_text()
    ex = job.load_examples((d / "examples.txt").read_text())
    hand = m["EXAMPLES"]
    assert [x for x, _ in ex[:len(hand)]] == [pkt for pkt, *_ in hand]
    c = build.compile_c((d / "job.c").read_text())
    assert [sandbox.run(c, x, cap).observable() for x, cap in ex[:len(hand)]] == \
        [(rc, msg if rc >= 0 else b"") for *_, rc, msg in hand]


def test_ns_parse_job_is_vendored_musl_plus_harness_and_matches_hand_worked_packets():
    d = JOB.parent / "ns_parse"
    m = runpy.run_path(str(d / "make.py"))
    assert m["job_c"]() == (d / "job.c").read_text()
    ex = job.load_examples((d / "examples.txt").read_text())
    hand = m["EXAMPLES"]
    assert [x for x, _ in ex[:len(hand)]] == [pkt for pkt, *_ in hand]
    c = build.compile_c((d / "job.c").read_text())
    assert [sandbox.run(c, x, cap).observable() for x, cap in ex[:len(hand)]] == \
        [(rc, msg if rc >= 0 else b"") for *_, rc, msg in hand]


def test_salt_requires_a_strictly_later_block(monkeypatch):
    import pytest
    from quench import chain

    monkeypatch.setattr(chain, "block_hash", lambda sub: (8, "old"))
    with pytest.raises(TimeoutError):
        chain.wait_next_block(None, 8, timeout_s=0)
    assert chain.wait_next_block(None, 7, timeout_s=0) == (8, "old")


def test_kill_replay_rejects_missing_or_wrong_witness():
    import json
    rec = json.loads((JOB.parents[2] / "docs/jobs/ns_parse.json").read_text())
    kill = rec["bonds"]["4"]["killed"]
    c, rust = rec["c_src"], rec["translations"]["4"]
    assert job._replay_kill(c, rust, kill)
    assert not job._replay_kill(c, rec["translations"]["1"], kill)
    for bad in [None, {}, dict(kill, hex="xx"), dict(kill, cap=-1), dict(kill, hex="00")]:
        assert not job._replay_kill(c, rust, bad)
