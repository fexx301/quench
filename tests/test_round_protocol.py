"""Round scoring and the signed HTTP protocol, offline (no chain)."""
import threading

import pytest

from quench import build, fuzz, protocol, round as rnd
from quench.tasks import FAMILIES, make_task


def _kp(uri):
    from bittensor_core import Keypair
    return Keypair.create_from_uri(uri)


def test_round_scores_reference_and_canary():
    task = make_task("wire_frame", 11)
    fam = FAMILIES["wire_frame"]
    subs = {1: task.render(fam.rust_reference), 2: task.render(fam.rust_naive), 3: "not rust"}
    res = rnd.evaluate_translations(task, subs, hidden_salt="block-hash-x")
    assert res[1].survived_hidden and res[3].verdict == "COMPILE_FAILED"
    targets = {"1": res[1].wasm, rnd.CANARY_ID: rnd.canary(task, "block-hash-x")[1]}
    c_wasm = build.compile_c(task.c_src)
    hit = fuzz.find_divergence(c_wasm, targets[rnd.CANARY_ID], budget_s=10)
    assert hit, "breaker fuzzer should break the canary"
    bad_ub = ((0x7FFFFFFF).to_bytes(4, "little") + bytes([0, 255])).hex()
    witnesses = [(9, "1", bad_ub, 64), (9, rnd.CANARY_ID, hit[0].hex(), hit[1]), (8, rnd.CANARY_ID, hit[0].hex(), hit[1])]
    kills, invalid = rnd.judge_witnesses(task, targets, witnesses)
    assert kills == {rnd.CANARY_ID: (9, hit[0].hex())}      # earliest valid witness wins
    assert invalid == {9: 1}                                  # UB input is not a break
    s = rnd.score(res, kills, [8, 9])
    assert s[1] == pytest.approx(rnd.TRANSLATOR_SHARE) and s[9] == pytest.approx(rnd.BREAKER_SHARE) and s[8] == 0


def test_fuzzer_finds_nothing_on_reference():
    task = make_task("leb128", 5)
    _, wasm = rnd.judge.admit_translation(task.render(FAMILIES["leb128"].rust_reference))
    assert fuzz.find_divergence(build.compile_c(task.c_src), wasm, budget_s=3) is None


def test_signed_protocol_roundtrip_and_rejections():
    validator, miner, stranger = _kp("//QuenchValidator"), _kp("//QuenchMiner"), _kp("//Stranger")
    srv = protocol.serve(0, miner, {"/echo": lambda caller, req: {"caller": caller, "x": req["x"]}},
                         allowed=lambda hk: hk == validator.ss58_address, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        r = protocol.call(url, "/echo", {"x": 7}, validator, miner.ss58_address)
        assert r == {"caller": validator.ss58_address, "x": 7}
        with pytest.raises(Exception):                       # not a permitted caller
            protocol.call(url, "/echo", {"x": 1}, stranger, miner.ss58_address)
        with pytest.raises(ValueError):                      # response not from the expected miner
            protocol.call(url, "/echo", {"x": 1}, validator, stranger.ss58_address)
    finally:
        srv.shutdown()


def test_commitment_binds_payload_hotkey_task():
    c = protocol.commitment("fn x", "5Abc", "100")
    assert c != protocol.commitment("fn y", "5Abc", "100") != protocol.commitment("fn x", "5Abd", "100")


def test_canary_is_fresh_breakable_and_blinded():
    task = make_task("vm", 3)
    c_wasm = build.compile_c(task.c_src)
    src_a, wasm_a = rnd.canary(task, "salt-a")
    src_b, _ = rnd.canary(task, "salt-b")
    assert src_a != src_b, "canary should change with the round salt"
    assert src_a != task.render(FAMILIES["vm"].rust_naive), "canary should not be the public fixed bug"
    probe = rnd.hidden_inputs(task, 600, salt="salt-a:probe")
    assert any(rnd.judge.check_witness(c_wasm, wasm_a, d, cap).code == "SEMANTIC_DIVERGENCE_CAUGHT" for d, cap in probe)
    public, back = rnd.blind({"1": "fn a", "2": "fn b", rnd.CANARY_ID: src_a}, "salt-a")
    assert rnd.CANARY_ID not in public and set(back.values()) == {"1", "2", rnd.CANARY_ID}
    assert list(public) == sorted(public) and all(len(k) == 12 for k in public)
    assert rnd.blind({"x": "s"}, "salt-a")[0] != rnd.blind({"x": "s"}, "salt-b")[0]
