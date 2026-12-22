import hashlib
import json
from pathlib import Path

from scripts import unseen

ROOT = Path(__file__).resolve().parents[1]
POOL = [json.loads(x) for x in (unseen.OUT / "pool.jsonl").read_text().splitlines()]


def test_lock_covers_the_translator_selector_and_pool():
    lock = json.loads((unseen.OUT / "lock.json").read_text())
    for name, digest in lock["sha256"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    assert {"quench/rules.py", "scripts/unseen.py", "docs/unseen-v1/pool.jsonl"} <= set(lock["sha256"])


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
