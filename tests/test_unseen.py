import hashlib
import json
from pathlib import Path

from scripts import unseen

ROOT = Path(__file__).resolve().parents[1]
POOL = [json.loads(x) for x in (unseen.OUT / "pool.jsonl").read_text().splitlines()]


def test_lock_covers_the_translator_selector_and_pool():
    lock = json.loads((unseen.OUT / "lock.json").read_text())
    for name in ("quench/rules.py", "scripts/unseen.py", "docs/unseen-v1/pool.jsonl", "docs/unseen-v1/README.md"):
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == lock["sha256"][name], name


def test_selector_does_not_use_a_translator():
    source = (ROOT / "scripts/unseen.py").read_text()
    assert "import rules" not in source and "translate(" not in source and "from quench import build, job, sandbox" in source


def test_pool_is_consistent():
    assert len(POOL) == len({r["c_sha256"] for r in POOL}) == 152
    for r in POOL:
        assert hashlib.sha256(r["c"].encode()).hexdigest() == r["c_sha256"]
        assert (unseen.OUT / "licenses" / (r["repo"].split("/")[1] + ".txt")).is_file()
        assert not any(unseen.DEVELOPED.search(x) for x in r["closure"])


def test_draw_follows_its_rules_for_any_seed():
    a, b = unseen.draw("0x01"), unseen.draw("0x02")
    assert a == unseen.draw("0x01") and a["functions"] != b["functions"]
    for chosen in (a["functions"], b["functions"]):
        repos, thirds = ([f[k] for f in chosen] for k in ("repo", "third"))
        assert len(chosen) == 48 and max(map(repos.count, repos)) <= 6
        assert all(thirds.count(t) == 16 for t in ("small", "medium", "large"))


def test_junk_memory_check_notices_a_read_outside_the_buffer():
    from quench import build, sandbox
    c = unseen.harness("f", [("in", "const uint8_t *"), ("int", "uint32_t", 4)], True)
    c = "static int f(const uint8_t *p, uint32_t i) { return p[i]; }\n" + c
    plain, junk = (sandbox.Runner(build.compile_c(x)) for x in (c, unseen.twin(c)))
    inside, outside = b"\2AB" + (1).to_bytes(4, "little"), b"\2AB" + (5000).to_bytes(4, "little")
    assert plain.run(inside).observable() == junk.run(inside).observable()
    assert plain.run(outside).observable() != junk.run(outside).observable()


def test_selection_matches_the_locked_block():
    path = unseen.OUT / "selection.json"
    if path.exists():
        got = json.loads(path.read_text())
        assert got == unseen.draw(got["seed"])


def test_grader_accepts_the_locked_translation_and_catches_a_wrong_one(monkeypatch):
    from quench import rules
    from scripts import unseen_eval
    monkeypatch.setattr(unseen_eval, "FUZZ_SECONDS", 1)
    source = next(r for r in POOL if r["function"] == "parse_hex4")
    examples = [(bytes.fromhex(h), cap) for h, cap in source["examples"]]
    rust = rules.translate(source["c"])
    assert unseen_eval.grade(source["c"], examples, rust, "test")["outcome"] == "solved"
    at = rust.index("fn c_parse_hex4(")  # the locked version orders functions differently from run to run
    wrong = rust[:at] + rust[at:].replace("wrapping_shl", "wrapping_shr", 1)
    assert wrong != rust and unseen_eval.grade(source["c"], examples, wrong, "test")["outcome"] == "hidden test"
    assert unseen_eval.grade(source["c"], examples, "fn", "test")["outcome"] == "rejected"


def test_published_results_cover_the_selection_and_match_the_report():
    chosen = json.loads((unseen.OUT / "selection.json").read_text())["functions"]
    solved = {}
    for arm in ("rules", "haiku"):
        rows = [json.loads(x) for x in (unseen.OUT / f"results-{arm}.jsonl").read_text().splitlines()]
        assert [r["c_sha256"] for r in rows] == [f["c_sha256"] for f in chosen]
        solved[arm] = {r["c_sha256"] for r in rows if r["outcome"] == "solved"}
    assert [len(solved["rules"]), len(solved["haiku"]), len(solved["rules"] | solved["haiku"])] == [39, 43, 46]


def test_haiku_failures_reproduce():
    from quench import build, judge
    source = {r["c_sha256"]: r["c"] for r in POOL}
    rows = [json.loads(x) for x in (unseen.OUT / "results-haiku.jsonl").read_text().splitlines()]
    wrong = [r for r in rows if "witness" in r]
    assert len(wrong) == 3
    for r in wrong:
        data, cap = bytes.fromhex(r["witness"][0]), r["witness"][1]
        assert judge.check_witness(build.compile_c(source[r["c_sha256"]]), build.compile_rust(r["rust"]), data, cap).code \
            == judge.SEMANTIC_DIVERGENCE_CAUGHT
