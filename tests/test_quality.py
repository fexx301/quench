import pytest

from quench import quality, round as rnd, rules
from quench.tasks import FAMILIES, make_task

W = rnd.BREAK_WINDOW


@pytest.mark.parametrize("src,n", [
    ("a + b", 3), ("a/*x /* nested */ y*/+b // rest \" '", 3), ("/// docs\n//! more\nx", 1), ("0..n", 4), ("1.5f32", 2),
    ("'a: loop { break 'a }", 7), (r"b'\'' b'\\' '\u{1F600}' '\"'", 4), ('"a // b" x', 3), ('r#"say "hi" // no"# x', 6),
    ("a_descriptive_name", 1), ("r#type", 1), ('"' + "x" * 398 + '"', 100), ("x" * 320, 10), ("0x" + "f" * 30, 8), ("", 0), ("/* open", 0),
])
def test_token_count(src, n):
    assert quality.tokens(src) == n


def test_comments_layout_and_names_are_free():
    assert quality.tokens("let total_bytes_read = 1;\n\n    // why\n") == quality.tokens("let t=1;")


def test_score_is_capped_and_has_a_floor():
    assert quality.score(100, 100, "a b", "a b")["quality"] == 1.0
    assert quality.score(100, 1, "a b c d", "a") == quality.score(100, 100, "a b c d", "a b c d e f")  # no reward for golfing
    assert quality.score(1, 10**12, "a", "b " * 10**5)["quality"] == pytest.approx(quality.FLOOR, abs=1e-3)
    assert quality.FLOOR + quality.SPEED + quality.SIZE == 1


@pytest.mark.parametrize("family", ["calc", "inflate", "siphash", "tar_list"])
def test_reference_outscores_mechanical_output(family):
    task = make_task(family, 77, staged=True)
    got = rnd.evaluate_translations(task, {1: task.render(FAMILIES[family].rust_reference), 2: rules.translate(task.c_src)}, "quality")
    good, poor = got[1].quality["quality"], got[2].quality["quality"]
    assert good > 0.9 and poor < 0.75


def entry(uid, q, wasm=None):
    return {"id": f"1:{uid}", "uid": uid, "age": W, "wasm_sha256": wasm or f"w{uid}", "quality": q}


def test_pay_scales_with_own_quality_only():
    alone, _, _ = rnd.settle([entry(1, 0.5)], {}, [])
    assert alone[1] == pytest.approx(rnd.TRANSLATOR_SHARE * 0.5)  # a lone poor translation no longer takes everything
    for rival in (0.4, 1.0):
        scores, _, _ = rnd.settle([entry(1, 0.8), entry(2, rival)], {}, [])
        assert scores[1] == pytest.approx(rnd.TRANSLATOR_SHARE / 2 * 0.8)
        assert scores[2] <= rnd.TRANSLATOR_SHARE / 2


def test_copies_share_a_slot_and_old_entries_count_in_full():
    scores, _, _ = rnd.settle([entry(1, 1.0, "same"), entry(2, 1.0, "same"), entry(3, 1.0)], {}, [])
    assert scores[1] == scores[2] == pytest.approx(rnd.TRANSLATOR_SHARE / 4) and scores[3] == pytest.approx(rnd.TRANSLATOR_SHARE / 2)
    old = {"id": "1:4", "uid": 4, "age": W, "mean_fuel": 5}
    assert rnd.settle([old], {}, [])[0][4] == pytest.approx(rnd.TRANSLATOR_SHARE)


def test_failed_translations_have_no_quality():
    task = make_task("crc32", 5, staged=True)
    got = rnd.evaluate_translations(task, {1: "#![no_std]\npub fn target(_: &[u8], _: &mut [u8]) -> i32 { -9 }", 2: "fn"}, "quality")
    assert got[1].quality == got[2].quality == {}
