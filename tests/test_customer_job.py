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
