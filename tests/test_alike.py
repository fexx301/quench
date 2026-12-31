"""What translations have in common is paid once, however many uids hand it in. Strangers are left alone."""
import hashlib

import pytest

from quench import alike, build, job, prove, quality, round as rnd, sandbox
from quench.tasks import FAMILIES, hidden_inputs, make_task
from scripts.copy_lab import ROOT, SHORT, copies, paid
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


@pytest.mark.parametrize("family, disguise, before, after", [
    ("siphash", "brackets everywhere, then statements", 2, 1.25), ("siphash", "padding that runs every time", 0, 1.25), ("siphash", "hidden numbers", 0, 1.25),
    ("wire_frame", "free tricks, brackets, through memory", 2, 1.4)])
def test_useless_code_does_not_hide_a_copy(family, disguise, before, after):
    """Scoring version 5 paid several shares for one short translation under six keys. Since version 6, only code that the hidden tests need counts,
    and a value that takes a detour through memory is not work either."""
    task = make_task(family, SHORT[family])
    c, tests = (task.c_src, build.compile_c(task.c_src)), hidden_inputs(task, 120, "test")
    made, _ = copies(disguise, (ROOT / f"scripts/short/{family}.rs").read_text(), task.c_src, tests)
    works = dict(enumerate(made))
    assert paid(works, [1] * 6, task.c_src, None) > before
    assert paid(works, [1] * 6, task.c_src, tests) < after
    rust = task.render(FAMILIES[family].rust_reference)
    assert rnd.parts(works | {9: (rust, build.compile_rust(rust))}, c, tests)[9] > .42      # half is ideal, and an equal split leaves one seventh


def test_what_was_computed_from_what_survives_another_order():
    """The same sums with the sides swapped, a value kept in memory meanwhile, and another order of lines: other operations in a row, the same origins."""
    one = "let a = (x ^ 77).wrapping_mul(31); let b = (y | 9).wrapping_add(x); let c = a ^ (b >> 3); let d = b.wrapping_mul(c | 1);"
    two = "let b = x.wrapping_add(9 | y); KEEP.store(b, Relaxed); let a = 31u32.wrapping_mul(77 ^ x); let b = KEEP.load(Relaxed); let c = (b >> 3) ^ a; let d = (1 | c).wrapping_mul(b);"
    three = "let a = (x & 77).wrapping_sub(y); let b = (a << 9) | y; let c = b.wrapping_add(x >> 3); let d = (c ^ y) & a.wrapping_mul(c);"
    frame = """#![no_std]
use core::sync::atomic::{AtomicU32, Ordering::Relaxed};
#[allow(dead_code)] static KEEP: AtomicU32 = AtomicU32::new(0);
pub fn target(i: &[u8], o: &mut [u8]) -> i32 {
    if i.len() < 8 || o.len() < 4 { return -1; }
    let (x, y) = (u32::from_le_bytes([i[0], i[1], i[2], i[3]]), u32::from_le_bytes([i[4], i[5], i[6], i[7]]));
    BODY
    let e = (c ^ d).wrapping_mul(d | 1) ^ (a >> 5);
    let f = (e ^ a).wrapping_add(b & c) ^ (d >> 7);
    o[..4].copy_from_slice(&(e ^ f.wrapping_mul(77)).to_le_bytes());
    4
}
"""
    tests = [(random.Random(k).randbytes(8), 8) for k in range(60)]
    read = []
    for body in (one, two, three):
        rust = frame.replace("BODY", body)
        run = sandbox.Runner(build.compile_rust(rust))
        # each is judged by what it does itself: the C only has to agree with it
        table = ",".join("{" + ",".join(map(str, d + run.run(d, 8).output[:4])) + "}" for d, _ in tests)
        c = f"""#include <stdint.h>
static const uint8_t t[{len(tests)}][12] = {{{table}}};
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {{
    if (n < 8 || cap < 4) return -1;
    for (int k = 0; k < {len(tests)}; k++) {{ int same = 1; for (int j = 0; j < 8; j++) same &= t[k][j] == in[j]; if (same) {{ for (int j = 0; j < 4; j++) out[j] = t[k][8 + j]; return 4; }} }}
    return -2;
}}"""
        read.append(alike.needed(rust, build.compile_c(c), tests)[1])
    part = lambda a, b: (a & b).total() / min(a.total(), b.total())  # noqa: E731
    assert part(read[0], read[1]) > .9
    assert part(read[0], read[2]) < .7


def test_strangers_keep_their_shares_when_only_needed_code_counts(work):
    for (a, b), c in zip(work[0][:3], work[2]):
        tests = job.hidden_tests(c[0], [(b"", 4096), (b"\x05abcde", 4096), (bytes(range(40)), 64)], "strangers")
        assert rnd.parts({1: a, 2: b}, c, tests) == {1: .5, 2: .5}


@pytest.mark.parametrize("family", ["calc", "inflate", "siphash", "tar_list", "utf8_conv", "vm"])
def test_the_reader_ends_every_test_like_the_sandbox(family):
    task = make_task(family, 5)
    c, tests = build.compile_c(task.c_src), hidden_inputs(task, 60, "reader")
    for level in ("z", "plain"):
        read = prove.needed(c, build.compile_rust(task.render(FAMILIES[family].rust_reference), level), alike._library(level), tests)
        assert read["tests"] == sum(not sandbox.Runner(c).run(*t).trapped for t in tests)
        assert sum(map(len, read["needed"])) > 30 and len(read["origins"]) > 25


@pytest.mark.parametrize("family, digest", [("siphash", "0f5d05e3fa236db2"), ("tar_list", "0ddef9d8a7c8778d")])
def test_every_machine_finds_the_same_code_needed(family, digest):
    """Validators and replays have to agree to the last operation. These were written down on a Mac, and the CI runs Linux."""
    task = make_task(family, 5)
    runs = alike.needed(task.render(FAMILIES[family].rust_reference), build.compile_c(task.c_src), hidden_inputs(task, 60, "every machine"))
    assert hashlib.sha256(repr([sorted(r.items()) for r in runs]).encode()).hexdigest()[:16] == digest


def test_the_reader_knows_floating_point():
    c = """#include <stdint.h>
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (n < 4 || cap < 5) return -1;
    double a = (in[0] - 100) * 1.5 + in[1], b = in[2] / 7.0 - in[3]; float f = (float)(a * b); if (f < 0) f = -f;
    uint32_t v = (uint32_t)(f * 3.25f); out[0] = v; out[1] = v >> 8; out[2] = v >> 16; out[3] = v >> 24; out[4] = a > b;
    return 5;
}"""
    rust = """#![no_std]
pub fn target(i: &[u8], o: &mut [u8]) -> i32 {
    if i.len() < 4 || o.len() < 5 { return -1; }
    let (a, b) = ((i[0] as f64 - 100.0) * 1.5 + i[1] as f64, i[2] as f64 / 7.0 - i[3] as f64);
    let f = (a * b) as f32;
    let f = if f < 0.0 { -f } else { f };
    o[..4].copy_from_slice(&((f * 3.25) as u32).to_le_bytes());
    o[4] = (a > b) as u8;
    5
}
"""
    tests = [(bytes([a, b, 3 * a % 256, 7 * b % 256]), 8) for a in range(0, 256, 17) for b in range(0, 256, 51)]
    read = prove.needed(build.compile_c(c), build.compile_rust(rust), alike._library("2"), tests)
    assert read["tests"] == len(tests) and any(0xa0 <= op <= 0xa3 for f in read["needed"] for op in f)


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
    # The reader of scoring version 6 refuses it, so nobody can hide behind it, and it is paid nothing.
    plain, c = "#![no_std]\npub fn target(i: &[u8], _: &mut [u8]) -> i32 { i.len() as i32 }\n", "#include <stdint.h>\nint32_t target(const uint8_t *i, uint32_t n, uint8_t *o, uint32_t cap) { return n; }"
    works = {1: (rust, wasm), 2: (plain, build.compile_rust(plain))}
    assert rnd.parts(works, (c, build.compile_c(c)), [(b"abc", 9)]) == {1: 0, 2: 1}
