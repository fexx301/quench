"""What translations have in common is paid once, however many uids hand it in. Strangers are left alone."""
import pytest

from quench import alike, build, quality, round as rnd
from scripts.near_copies import CHEATS, LADDERS, PADDED, compiled, faces, programs, random, stuffed, together, tricks


@pytest.fixture(scope="module")
def work():
    model, ruled, others, c = programs()
    return [(compiled(a), compiled(b)) for a, b in zip(model[:6], ruled[:6])], others, [(c[a], build.compile_c(c[a])) for a in model[:6]]


def shares(c, *works):
    return list(rnd.parts(dict(enumerate(works)), c).values())


def test_strangers_do_not_count_against_each_other(work):
    for (a, b), c in zip(work[0], work[2]):
        for need in (alike.needs(c), (None, None)):
            assert alike.counts_against(a, b, need) == alike.counts_against(b, a, need) == 0
            assert alike.counts_against(a, a, need) == 1
        assert shares(c, a, b) == shares(None, a, b) == [.5, .5]


@pytest.mark.parametrize("cheat", CHEATS)
def test_ten_faces_of_one_translation_leave_a_stranger_its_share(work, cheat):
    pairs, others, c = work
    mine, stranger = pairs[0]
    made = faces(mine[0], cheat, others)
    assert len(made) >= 8
    assert shares(c[0], stranger, *made)[0] > .48      # half is ideal, and an equal split leaves one tenth
    assert shares(None, stranger, *made)[0] > (.37 if "same size" in cheat else .45)      # as in rounds of scoring version 3


@pytest.mark.parametrize("cheat", PADDED | LADDERS)
def test_padding_does_not_hide_a_copy(work, cheat):
    """Six uids got up to six shares for one translation in version 3, each with useless code of another kind around it."""
    pairs, others, c = work
    for (mine, stranger), original in list(zip(pairs, c))[:2]:
        made = faces(mine[0], cheat, others, 6)
        assert len(made) >= 4
        assert together(made) > 2                                  # rounds of version 3 are still judged by its rule
        assert together(made, alike.needs(original)) < 1.15
        assert shares(original, stranger, *made)[0] > .45


def test_each_free_trick_alone_gains_nothing(work):
    mine, stranger = work[0][0]
    made = {name: compiled(text) for name, text in tricks(mine[0]).items()}
    assert sum(m is not None for m in made.values()) >= 6
    for name, m in made.items():
        assert m is None or shares(work[2][0], stranger, mine, m)[0] > .45, name


def test_a_giant_with_everything_inside_does_not_count_against_strangers(work):
    pairs, others, c = work
    honest, base = pairs[1]
    giant = compiled(stuffed(1.0, 20)(base[0], random.Random(1), others, 0))
    assert alike.counts_against(honest, giant, alike.needs(c[1])) == 0
    assert shares(c[1], honest, giant)[0] >= .5


def test_code_hidden_in_a_macro_is_seen_after_compiling(work):
    rust, wasm = work[0][0][0]
    head, body = rust.split("\n", 1)
    other = head + "\nmacro_rules! hide { ($($t:tt)*) => { $($t)* } }\nhide! {\n" + body.replace(";", ";;") + "\n}\npub fn pad(x: u8) -> u8 { x ^ 90 }\n"
    made = compiled(other) or compiled(other.replace(";;", ";"))
    assert alike.counts_against((rust, wasm), made) == 1


def test_a_megabyte_out_of_a_small_macro_costs_quality():
    c, rust = "int f(int a) { return a + 1; }" * 20, "fn f(a: i32) -> i32 { a + 1 }" * 20
    honest, blown = (quality.score(100, 100, c, rust, 2000, code) for code in (9000, 900_000))
    assert honest["quality"] == 1.0 and blown["size"] < .02 and blown["quality"] < .71
    assert quality.score(100, 100, c, rust)["quality"] == 1.0


def test_instructions_the_reader_does_not_know_cannot_stall_a_round():
    rust = """#![no_std]
use core::arch::wasm32::*;
#[target_feature(enable = "simd128")]
fn odd(a: u32, b: u32) -> u32 {
    let v = u32x4_mul(u32x4_splat(a), u32x4(b, 0xffff_ffff, 0x0e0e_0e0e, b));
    u32x4_extract_lane::<2>(v) ^ u32x4_extract_lane::<0>(i8x16_shuffle::<0, 17, 2, 19, 4, 21, 6, 23, 8, 25, 10, 27, 12, 29, 14, 31>(v, v))
}
pub fn target(input: &[u8], out: &mut [u8]) -> i32 { odd(input.len() as u32, input[0] as u32) as i32 & 0xff }
"""
    wasm = build.compile_rust(rust)
    assert b"\xfd" in wasm and sum(map(len, alike._operations(wasm))) <= len(wasm)
    assert alike.counts_against((rust, wasm), (rust, wasm)) == 1
