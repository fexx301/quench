"""Stage 1 gate: compile, refuse, check witnesses, stay deterministic, across every task family."""
import pytest

from quench import build, judge, sandbox
from quench.tasks import FAMILIES, hidden_inputs, make_task

SEEDS = [1, 2, 3]
UNSAFE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let p = input.as_ptr();
    unsafe { *p as i32 }
}
"""


def diverging(task, rust_wasm, n=400):
    c_wasm = build.compile_c(task.c_src)
    hits, valid = [], 0
    for data, cap in hidden_inputs(task, n):
        v = judge.check_witness(c_wasm, rust_wasm, data, cap)
        if v.code != judge.C_UB_OUT_OF_DOMAIN:
            valid += 1
        if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            hits.append((data, cap))
    return hits, valid


def test_unsafe_rust_rejected():
    v, wasm = judge.admit_translation(UNSAFE)
    assert v.code == judge.UNSAFE_RUST_REJECTED and wasm is None


def test_allow_unsafe_cannot_override_forbid():
    v, _ = judge.admit_translation("#![allow(unsafe_code)]\n" + UNSAFE)
    assert v.code in (judge.UNSAFE_RUST_REJECTED, judge.COMPILE_FAILED)


def test_compile_error_is_not_unsafe():
    v, _ = judge.admit_translation("#![no_std]\npub fn target(")
    assert v.code == judge.COMPILE_FAILED


@pytest.mark.parametrize("family", sorted(FAMILIES))
@pytest.mark.parametrize("seed", SEEDS)
def test_reference_translation_survives(family, seed):
    task = make_task(family, seed)
    v, wasm = judge.admit_translation(task.render(FAMILIES[family].rust_reference))
    assert v.code == judge.ACCEPTED, v.detail
    hits, valid = diverging(task, wasm)
    assert not hits, hits[:3]
    assert valid >= 100  # enough in-domain cases to mean something


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_naive_translation_is_broken(family):
    task = make_task(family, 1)
    v, wasm = judge.admit_translation(task.render(FAMILIES[family].rust_naive))
    assert v.code == judge.ACCEPTED, v.detail
    hits, _ = diverging(task, wasm)
    assert hits, "the plausible bug was never caught"


def test_ub_witness_is_out_of_domain():
    task = make_task("wire_frame", 1)
    c_wasm = build.compile_c(task.c_src)
    _, rust = judge.admit_translation(task.render(FAMILIES["wire_frame"].rust_naive))
    # header at INT32_MAX, then a rising step: acc + step*MULT overflows in C (UB)
    data = (0x7FFFFFFF).to_bytes(4, "little") + bytes([0, 255])
    assert judge.check_witness(c_wasm, rust, data, 64).code == judge.C_UB_OUT_OF_DOMAIN


def test_tasks_deterministic_and_vary_by_seed():
    a, b, c = make_task("crc32", 7), make_task("crc32", 7), make_task("crc32", 8)
    assert (a.c_src, a.params) == (b.c_src, b.params) and a.c_src != c.c_src  # stage holds closures: compare text


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_fuel_and_output_deterministic(family):
    task = make_task(family, 2)
    _, wasm = judge.admit_translation(task.render(FAMILIES[family].rust_reference))
    for data, cap in hidden_inputs(task, 5):
        runs = {sandbox.run(wasm, data, cap) for _ in range(3)}
        assert len(runs) == 1


def test_fuel_limit_stops_runaway():
    loop = "#![no_std]\npub fn target(i: &[u8], o: &mut [u8]) -> i32 { let mut x = 0i32; loop { x = x.wrapping_add(i.len() as i32); if x == 7 && o.len() == 99999 { return x; } } }"
    _, wasm = judge.admit_translation(loop)
    r = sandbox.run(wasm, b"\x01", 4, fuel=100_000)
    assert r.trapped and r.out_of_fuel
