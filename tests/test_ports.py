"""scripts/ports.py: the comparison itself, without a download. The results of the real packages are in docs/ports.json."""
import json

import pytest

from scripts import ports

DOUBLE_C = "    uint8_t v = (uint8_t)(in[0] * 2);\n    return put(out, cap, 0, &v, 1);"


@pytest.fixture
def pair(monkeypatch):
    """A test whose Rust needs no package."""
    def make(rust):
        test = ports.Test("smaz", "double a byte", "", DOUBLE_C, rust, (b"\1", b"\2"), 1, (1,), True)
        monkeypatch.setattr(ports, "NEEDS", {})
        monkeypatch.setattr(ports, "compile_into", lambda folder, *_: ports.rustc(*ports.RUSTC, "--crate-type=rlib", "--crate-name=smaz", str(empty), "-o", f"{folder}/libsmaz.rlib"))
        ports.library.cache_clear()
        return ports.build_c(test), ports.build_rust(test)
    empty = ports.STAND_INS / "rand.rs"  # any small library will do
    yield make
    ports.library.cache_clear()


def test_same_answers_are_proven(pair):
    result = ports.compare(*pair("    put(out, 0, &[i[0].wrapping_mul(2)])"), [b"\1", b"\2"], (1,), attack=1)
    assert (result["result"], result["proved_bytes"], result["examples_that_differ"]) == ("same", 1, 0)


def test_a_difference_is_found_by_the_attack_and_by_an_example(pair):
    wrong = pair("    put(out, 0, &[if i[0] == 0xc8 { 0 } else { i[0].wrapping_mul(2) }])")
    result = ports.compare(*wrong, [b"\1", b"\2"], (1,), attack=10)
    assert (result["result"], result["input"][:2], result["c"], result["rust"]) == ("differs", "c8", "2 0090", "2 0000")
    assert result["found_by"] in ("attack", "prover")
    assert ports.compare(*wrong, [b"\1", b"\xc8"])["found_by"] == "example"


def test_a_changed_download_is_refused():
    with pytest.raises(ValueError, match="checksum"):
        ports.verify("https://example.org/a.c", b"changed", ports.ORIGINALS["smaz.c"][1])


def test_the_page_tells_what_the_run_found():
    rows, page = json.loads(ports.RESULTS.read_text()), (ports.ROOT / "docs" / "ports.md").read_text()
    differ = {r["package"] for r in rows if r["result"] == "differs"}
    assert {r["package"] for r in rows} == ports.PACKAGES.keys()
    assert len(differ) == 8 and "**Eight of the 19" in page
    assert all(f"`{p}`" in page for p in ports.PACKAGES)
    assert f"{len(rows)} tests" in page and f"**{sum(r.get('every_input', False) for r in rows)} functions are proven" in page
