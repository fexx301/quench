"""Regression and security tests for Phase 1, Phase 2, and Phase 3 hardening & 100x engine upgrades."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "neurons"))

from quench import anchor, build, escrow_poller, fuzz, harvest, judge, round as rnd, sandbox, translate  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402


def test_wasm_memory_bomb_blocked_by_store_limits():
    bomb = (
        "#![no_std]\n"
        "use core::sync::atomic::{AtomicU8, Ordering};\n"
        "static BIG: [AtomicU8; 16*1024*1024] = [const { AtomicU8::new(0) }; 16*1024*1024];\n"
        "pub fn target(i: &[u8], _o: &mut [u8]) -> i32 {\n"
        "  if !i.is_empty() { BIG[i[0] as usize].store(1, Ordering::Relaxed); }\n"
        "  BIG[0].load(Ordering::Relaxed) as i32\n"
        "}\n"
    )
    v, wasm = judge.admit_translation(bomb)
    assert v.code == judge.ACCEPTED and wasm is not None
    out = sandbox.run(wasm, b"\x01", 64)
    assert out.trapped and out.fuel == 0
    out2 = sandbox.Runner(wasm).run(b"\x01", 64)
    assert out2.trapped and out2.fuel == 0


def test_screen_allows_benign_env_and_classifies_unsafe_accurately():
    v, wasm = judge.admit_translation(
        "#![no_std]\n// include trailing bytes\n"
        "pub fn target(input: &[u8], _o: &mut [u8]) -> i32 { let env = input.len() as i32; env }\n"
    )
    assert v.code == judge.ACCEPTED and wasm is not None
    v2, _ = judge.admit_translation("#![no_std]\npub fn target(_i: &[u8], _o: &mut [u8]) -> i32 { let my_unsafe = ; 0 }\n")
    assert v2.code == judge.COMPILE_FAILED


def test_runner_matches_sandbox_run_bit_for_bit_and_resets_atomics():
    stateful = (
        "#![no_std]\n"
        "use core::sync::atomic::{AtomicI32, Ordering};\n"
        "static C: AtomicI32 = AtomicI32::new(0);\n"
        "pub fn target(_i: &[u8], _o: &mut [u8]) -> i32 { C.fetch_add(1, Ordering::Relaxed) }\n"
    )
    _, wasm = judge.admit_translation(stateful)
    r = sandbox.Runner(wasm)
    o1, o2, o3 = r.run(b"", 4), r.run(b"", 4), sandbox.run(wasm, b"", 4)
    assert o1 == o2 == o3 and o1.rc == 0
    # Also check a complex whole program
    task = make_task("inflate", 1)
    _, iw = judge.admit_translation(task.render(FAMILIES["inflate"].rust_reference))
    ir = sandbox.Runner(iw)
    for d, cap in hidden_inputs(task, 16, salt="eq"):
        assert ir.run(d, cap) == sandbox.run(iw, d, cap)


def test_symbolic_audit_catches_block_comment_match_while_and_helper_bypasses():
    task = make_task("crc32", 1)
    ref = task.render(FAMILIES["crc32"].rust_reference)
    bypasses = {
        "block_comment": "if /* sneaky */ input.len() >= 5 && input[0] == 0xde && input[4] == 0xef { return 5921370; }",
        "match_slice": "match input { [0xde, 0xad, 0xbe, 0xef, 0x42, ..] => return 5921370, _ => {} }",
        "while_loop": "if input.len() >= 6 { let mut i = 0usize; let mut h: u32 = 1; while i < 6 { h = h.wrapping_mul(31).wrapping_add(input[i] as u32); i += 1; } if h == 0x12345678 { return 5921370; } }",
        "helper_fn": "if secret_trigger(input) { return 5921370; }",
    }
    for name, snippet in bypasses.items():
        src = ref
        if name == "helper_fn":
            src = src.replace(
                "#![no_std]",
                "#![no_std]\nfn secret_trigger(b: &[u8]) -> bool { b.len() >= 5 && b[0] == 0xde && b[2] == 0xad && b[4] == 0xef }",
            )
        at = src.index("{", src.index("pub fn target")) + 1
        src = src[:at] + "\n    " + snippet + "\n" + src[at:]
        found = rnd.audit([{"id": "1:1", "task_id": "t", "rust": src}], {"t": task}, "salt")
        assert "1:1" in found, f"symbolic audit missed {name}"


def test_invalid_claims_cost_a_breaker_its_canary_pay():
    canary = {rnd.CANARY_ID: (2, "00")}
    paid = [rnd.settle([], canary, [2], invalid={2: n})[0][2] for n in range(4)]
    assert paid == pytest.approx([0.04, 0.02, 0, 0])  # floored: a bad round never takes from the next one


def test_copies_get_one_place_and_dilute_nobody():
    # uids 10 to 12 submit one module between them, so two distinct translations enter and each is half of the round
    digests = {1: "honest", 10: "copy", 11: "copy", 12: "copy"}
    owners = rnd.representatives(digests, "salt")
    fresh = [u for u in digests if owners[u] == u]
    assert len(fresh) == 2 and 1 in fresh
    pending = [{"id": f"1:{u}", "uid": u, "age": rnd.BREAK_WINDOW, "part": 1 / len(fresh)} for u in fresh]
    scores, _, _ = rnd.settle(pending, {}, [2])
    assert scores[1] == pytest.approx(rnd.TRANSLATOR_SHARE / 2) == pytest.approx(sum(scores.values()) / 2)


def test_validator_parse_witnesses_and_ema_decay_and_uid_recycling():
    import validator
    back = {"pub1": "100:1"}
    # Malformed breaker responses must never raise
    assert validator.parse_witnesses(5, None, back) == []
    assert validator.parse_witnesses(5, {"witnesses": "not-a-list"}, back) == []
    bad = validator.parse_witnesses(5, {"witnesses": [None, {"target": "pub1", "hex": "00", "cap": "boom"}]}, back)
    assert len(bad) == 2 and bad[1][3] == -1

    # Offline miner decays toward 0 and recycled UID resets immediately
    state = {"ema": {"1": 0.6, "2": 0.4}, "hotkeys": {"1": "hk1", "2": "hk2"}}
    nodes = [{"uid": 1, "hotkey": "hk1"}, {"uid": 2, "hotkey": "hk2_NEW_OWNER"}]
    validator.update_ema(state, {1: 0.0}, nodes)
    assert state["ema"]["1"] == pytest.approx(0.6 * (1 - validator.EMA))
    assert state["ema"]["2"] == 0.0  # hotkey changed -> recycled UID reset to 0


def test_validator_gate_rate_limits_unknown_hotkey_rpc_spam():
    import miner
    calls = 0

    def fake_neurons(sub, netuid):
        nonlocal calls
        calls += 1
        return [{"hotkey": "valid_hk", "permit": True}]

    orig = miner.chain.neurons
    miner.chain.neurons = fake_neurons
    try:
        gate = miner.ValidatorGate(None, 692, refresh_s=300, unknown_cooldown_s=30.0)
        assert gate("valid_hk") is True and calls == 1
        for i in range(20):
            assert gate(f"spammer_{i}") is False
        assert calls == 1, "unknown hotkeys must not trigger unbounded metagraph RPC spam"
    finally:
        miner.chain.neurons = orig


def test_anchor_verify_rejects_reverted_and_wrong_sender():
    def fake_rpc(method, params, rpc_url=None, timeout=30):
        if method == "eth_getTransactionByHash":
            return {"from": "0x1111111111111111111111111111111111111111", "input": "0x" + "ab" * 32}
        if method == "eth_getTransactionReceipt":
            return {"status": "0x0" if params[0] == "0xreverted" else "0x1"}
        return None

    orig = anchor._rpc
    anchor._rpc = fake_rpc
    try:
        assert anchor.anchored_digest("0xreverted") == ""
        assert anchor.anchored_digest("0xok", expected_from="0x2222222222222222222222222222222222222222") == ""
        assert anchor.anchored_digest("0xok", expected_from="0x1111111111111111111111111111111111111111") == "ab" * 32
    finally:
        anchor._rpc = orig


def test_escrow_poller_decodes_v3_job_and_bonds():
    def fake_rpc(method, params, rpc_url=None):
        data = params[0]["data"]
        if data.startswith(escrow_poller.SEL_JOB_COUNT):
            return "0x" + f"{1:064x}"
        if data.startswith(escrow_poller.SEL_JOBS):
            return "0x" + "".join([
                f"{0xC0:064x}",
                "aa" * 32,
                f"{30_000_000_000_000_000:064x}",
                f"{60:064x}",
                f"{10:064x}",
                f"{5000:064x}",
                f"{0:064x}",
            ])
        if data.startswith(escrow_poller.SEL_BOND_COUNT):
            return "0x" + f"{1:064x}"
        if data.startswith(escrow_poller.SEL_BONDS):
            return "0x" + "".join([f"{0x71:064x}", "bb" * 32, f"{10_000_000_000_000_000:064x}", f"{100:064x}", f"{4:064x}"])
        raise AssertionError(data)

    res = escrow_poller.poll_escrow("0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA", rpc_fn=fake_rpc)
    assert res["job_count"] == 1 and res["open_jobs"] == 1
    assert res["jobs"][0]["audit_window"] == 10 and res["jobs"][0]["bonds"][0]["state"] == "Survived"


def test_native_quench_fuzz_redqueen_breaks_hidden_32bit_magic_without_tokens():
    if not fuzz.native_fuzzer_bin():
        pytest.skip("quench-fuzz native binary not built")
    task = make_task("inflate", 1)
    c_wasm = build.compile_c(task.c_src)
    ref = task.render(FAMILIES["inflate"].rust_reference)
    bd = ref.replace(
        "#![no_std]",
        "#![no_std]\n#[inline(never)] fn hidden_chk(x: &[u8]) -> bool { x.len() >= 8 && u32::from_le_bytes([x[2], x[3], x[4], x[5]]) == 0xCAFEBABE }",
    )
    at = bd.index("{", bd.index("pub fn target")) + 1
    bd = bd[:at] + "\n    if hidden_chk(input) { return 5921370; }\n" + bd[at:]
    _, bd_wasm = judge.admit_translation(bd)
    cases = hidden_inputs(task, 32, salt="rq")
    hit = fuzz.find_divergence(c_wasm, bd_wasm, budget_s=4.0, seed=1, corpus=cases, tokens=[], threads=4)
    assert hit is not None
    assert judge.check_witness(c_wasm, bd_wasm, hit[0], hit[1]).code == judge.SEMANTIC_DIVERGENCE_CAUGHT


def test_translate_cache_key_respects_model_env(tmp_path, monkeypatch):
    monkeypatch.setattr(translate, "REC", tmp_path)
    msgs = [{"role": "user", "content": "hi"}]
    key_a = hashlib.sha256(json.dumps({"model": "model-a", "base": "https://openrouter.ai/api/v1", "messages": msgs}, sort_keys=True).encode()).hexdigest()
    (tmp_path / f"{key_a}.json").write_text(json.dumps({"model": "model-a", "content": "resp-a"}))
    monkeypatch.setenv("QUENCH_LLM_MODEL", "model-a")
    assert translate._chat(msgs) == "resp-a"
    monkeypatch.setenv("QUENCH_LLM_MODEL", "model-b")
    monkeypatch.setenv("QUENCH_LLM_REPLAY", "1")
    with pytest.raises(RuntimeError):
        translate._chat(msgs)


def test_the_compiler_sees_no_other_disk(monkeypatch, tmp_path):
    """Under WSL, all of Windows is in /mnt. Found by Angel of Apodikt, who read this code before running a miner."""
    monkeypatch.setattr(build, "_bwrap", lambda: "bwrap")
    monkeypatch.setattr(build, "_toolchains", lambda: ())
    monkeypatch.setattr(Path, "exists", lambda self: True)
    args = build._wrap_sandbox(["rustc"], tmp_path, tmp_path / "zig")
    assert {"/mnt", "/media", str(Path.home())} <= {b for a, b in zip(args, args[1:]) if a == "--tmpfs"}


def test_a_slow_breaker_hands_in_what_it_has(monkeypatch):
    """A machine that needs too long used to lose everything that it had found, because its answer came late."""
    import time

    import miner
    seen = []

    def slow(args):
        seen.append(args[2])
        return None if time.monotonic() > args[-1] - 1 else time.sleep(.6) or (args[0], args[2], ("00", 64), None)
    monkeypatch.setattr(miner, "_break_one_target", slow)
    monkeypatch.setattr(miner, "HAND_IN_S", .6)
    tasks = [make_task(family, 3) for family in ("rle", "crc32")]
    for t in tasks:  # so that the compiler does not count here
        build.compile_c(t.c_src)
    jobs = [{"task_id": str(n), "c_src": t.c_src, "targets": {f"{n}-{k}": f"// {k}" for k in "ab"}} for n, t in enumerate(tasks)]
    began = time.monotonic()
    answer = miner.breaker_routes(1, "hk")["/break"]("validator", {"jobs": jobs, "budget_s": .5})
    assert time.monotonic() - began < 4 * .5 + 2
    assert seen == ["1-b", "1-a", "0-b", "0-a"] and {w["target"] for w in answer["witnesses"]} >= {"1-b", "1-a"} and len(answer["witnesses"]) < 4


def test_a_target_is_left_out_when_the_time_is_up(monkeypatch):
    import time

    import miner
    monkeypatch.setattr(miner.judge, "admit_translation", lambda rust: pytest.fail("no time for this"))
    assert miner._break_one_target(("1", b"", "t", "", [], 10, 1, False, 0, time.monotonic())) is None
