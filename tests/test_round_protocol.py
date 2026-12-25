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
    s, still, matured = rnd.settle([{"id": "1", "uid": 1, "age": 0}], kills, [8, 9])
    assert s[9] == pytest.approx(rnd.BREAKER_SHARE * rnd.CANARY_PART) and s[8] == 0 and s[1] == 0   # not matured yet
    assert still == [{"id": "1", "uid": 1, "age": 1}] and matured == []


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


def test_an_answer_that_drips_ends_on_time():
    """Each byte would start a socket's own timeout again, so one slow miner could hold a validator for ever."""
    import socket
    import time
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def drip(headers_too):
        conn, _ = listener.accept()
        conn.recv(65536)
        try:
            for byte in (b"" if headers_too else b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n",) + (b"H" if headers_too else b"{",) * 200:
                conn.sendall(byte)
                time.sleep(.05)
        except OSError:
            pass
    for headers_too in (False, True):
        threading.Thread(target=drip, args=(headers_too,), daemon=True).start()
        began = time.monotonic()
        with pytest.raises(TimeoutError):
            protocol.call(f"http://127.0.0.1:{listener.getsockname()[1]}", "/proof", {}, _kp("//QuenchValidator"), None, timeout=.6)
        assert time.monotonic() - began < 2
    listener.close()


def test_handler_error_is_logged_not_sent(capsys):
    validator, miner = _kp("//QuenchValidator"), _kp("//QuenchMiner")
    def boom(caller, req):
        raise KeyError("secret detail")
    srv = protocol.serve(0, miner, {"/boom": boom}, allowed=lambda hk: hk == validator.ss58_address, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(Exception) as e:
            protocol.call(f"http://127.0.0.1:{srv.server_address[1]}", "/boom", {}, validator, miner.ss58_address)
        assert "500" in str(e.value) and "secret detail" not in str(e.value)
    finally:
        srv.shutdown()
    out = capsys.readouterr().out
    assert "/boom: internal error" in out and "KeyError: 'secret detail'" in out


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


def test_break_window_pays_survivors_late_and_killers_instead():
    W = rnd.BREAK_WINDOW
    pending = [{"id": "a", "uid": 1, "age": 0, "part": .5}, {"id": "b", "uid": 2, "age": 0, "part": .5, "quality": .8}]
    for _ in range(W):                                    # W quiet rounds: nothing pays yet
        s, pending, matured = rnd.settle(pending, {}, [9])
        assert matured == [] and s[1] == s[2] == 0
    s, pending, matured = rnd.settle(pending, {"b": (9, "00")}, [9])   # b broken in its last round
    assert [m["id"] for m in matured] == ["a"] and pending == []
    assert s[1] == pytest.approx(rnd.TRANSLATOR_SHARE / 2) and s[2] == 0
    assert s[9] == pytest.approx(rnd.TRANSLATOR_SHARE / 2 * .8)   # exactly what uid 2 lost


def test_hiding_a_found_bug_forfeits_it():
    """A breaker who holds a witness past the window earns nothing for it; the translator gets paid."""
    pending = [{"id": "a", "uid": 1, "age": rnd.BREAK_WINDOW}]
    s, _, matured = rnd.settle(pending, {}, [9])          # breaker stayed silent
    assert matured and s[9] == 0 and s[1] > 0
    s, _, matured = rnd.settle(pending, {"a": (9, "00")}, [9])
    assert not matured and s[9] > 0 and s[1] == 0


def test_audit_breaks_a_due_backdoor_and_its_share_goes_to_no_one():
    """A coalition hid the bug for the whole window; the validator's pre-payout audit finds it.
    The honest co-maturing translation still gets only its own half of the maturity split."""
    import random
    from quench import backdoors
    task = make_task("leb128", 70)
    ref = task.render(FAMILIES["leb128"].rust_reference)
    _, guard, _ = backdoors.heldout2(random.Random("audit"))[0]
    W = rnd.BREAK_WINDOW
    pending = [{"id": "bad", "uid": 1, "age": W, "part": .5, "task_id": "t", "rust": backdoors.plant(ref, guard)},
               {"id": "ok", "uid": 2, "age": W, "part": .5, "task_id": "t", "rust": ref}]
    ripe = rnd.due(pending, {}, live=True)
    found = rnd.audit(ripe, {"t": task}, salt="s1")
    assert set(found) == {"bad"} and rnd.audit(ripe, {"t": task}, salt="s1") == found   # same verdict on a rerun
    c, (_, wasm) = build.compile_c(task.c_src), rnd.judge.admit_translation(pending[0]["rust"])
    hx, cap = found["bad"]
    assert rnd.judge.check_witness(c, wasm, bytes.fromhex(hx), cap).code == "SEMANTIC_DIVERGENCE_CAUGHT"
    s, still, matured = rnd.settle(pending, {}, [9], audited=set(found))
    assert [m["id"] for m in matured] == ["ok"] and still == []
    assert s[1] == 0 and s[2] == pytest.approx(rnd.TRANSLATOR_SHARE / 2) and s[9] == 0
    assert rnd.due(pending, {}, live=False) == []         # a round that doesn't count audits nothing


def test_backdoor_passes_hidden_tests_but_dictionary_breaker_finds_it():
    import random
    task = make_task("leb128", 70)
    from quench import backdoors
    _, guard, _ = backdoors.shapes(random.Random(1))[0]
    src = backdoors.plant(task.render(FAMILIES["leb128"].rust_reference), guard)
    _, wasm = rnd.judge.admit_translation(src)
    c = build.compile_c(task.c_src)
    hidden = rnd.hidden_inputs(task, 120, salt="validator")
    assert not any(rnd.judge.check_witness(c, wasm, d, cap).code == "SEMANTIC_DIVERGENCE_CAUGHT" for d, cap in hidden)
    corpus = rnd.hidden_inputs(task, 64, salt="breaker")
    assert fuzz.find_divergence(c, wasm, budget_s=8, seed=1, corpus=corpus, tokens=fuzz.constants(wasm, src))


def test_verify_detects_an_edited_round(tmp_path):
    import hashlib, json, subprocess, sys
    prev = "0" * 64
    for i in range(3):
        body = json.dumps({"task_id": str(i), "prev": prev, "translations": {}}, sort_keys=True)
        (tmp_path / f"{i}.json").write_text(body)
        prev = hashlib.sha256(body.encode()).hexdigest()
    (tmp_path / "HEAD").write_text(prev)
    run = lambda: subprocess.run([sys.executable, "-m", "quench", "verify", str(tmp_path), "--rejudge", "0"],  # noqa: E731
                                 capture_output=True, text=True)
    assert run().returncode == 0
    p = tmp_path / "1.json"
    p.write_text(p.read_text().replace('"1"', '"9"'))
    r = run()
    assert r.returncode == 1 and "FAIL" in r.stdout


def test_symbolic_tier_solves_a_two_byte_guard_and_skips_what_it_cannot_model():
    from quench import harvest
    task = make_task("leb128", 70)
    ref = task.render(FAMILIES["leb128"].rust_reference)
    src = ref.replace("{\n    let (mut i", "{\n    if input.len() > 9 && input[2] ^ input[9] == 201 { return 5921370; }\n    let (mut i", 1)
    assert src != ref
    _, wasm = rnd.judge.admit_translation(src)
    c = build.compile_c(task.c_src)
    hit = harvest.find(c, wasm, src, rnd.hidden_inputs(task, 8, salt="b"))
    assert hit and hit[0][2] ^ hit[0][9] == 201
    assert harvest.candidates("pub fn target(x: &[u8], o: &mut [u8]) -> i32 { if helper(x) == 3 { return 1; } 0 }",
                              [(b"abc", 8)]) == []


def test_symbolic_tier_runs_one_search_at_a_time():
    # two validators query one breaker at once; z3's shared context crashed it until searches were serialised
    from concurrent.futures import ThreadPoolExecutor
    from quench import harvest
    task = make_task("leb128", 70)
    src = task.render(FAMILIES["leb128"].rust_reference).replace(
        "{\n    let (mut i", "{\n    if input.len() > 9 && input[2] ^ input[9] == 201 { return 5921370; }\n    let (mut i", 1)
    _, wasm = rnd.judge.admit_translation(src)
    c, seeds = build.compile_c(task.c_src), rnd.hidden_inputs(task, 8, salt="b")
    with ThreadPoolExecutor(3) as pool:
        hits = list(pool.map(lambda _: harvest.find(c, wasm, src, seeds), range(3)))
    assert all(h and h[0][2] ^ h[0][9] == 201 for h in hits)
    with harvest._Z3:  # a request that can't get the solver in its budget returns, so the caller fuzzes instead
        assert harvest.find(c, wasm, src, seeds, budget_s=0.05) is None


def test_symbolic_tier_follows_loops_into_a_hashed_trigger():
    from quench import harvest
    src = ("pub fn target(x: &[u8], o: &mut [u8]) -> i32 { if x.len() >= 6 { let mut h: u32 = 2166136261; "
           "for &b in &x[..6] { h = (h ^ b as u32).wrapping_mul(16777619); } if h & 0xFFFFF == 854339 { return 7; } } 0 }")
    hits = harvest.candidates(src, [(b"\0" * 8, 8)])
    def fnv(bs):
        h = 2166136261
        for b in bs:
            h = ((h ^ b) * 16777619) & 0xFFFFFFFF
        return h
    assert any(len(d) >= 6 and fnv(d[:6]) & 0xFFFFF == 854339 for d, _ in hits)


def test_copied_answer_from_last_round_fails_the_new_round():
    old, new = make_task("wire_frame", 3), make_task("wire_frame", 104)
    copied = old.render(FAMILIES["wire_frame"].rust_reference)
    assert not rnd.evaluate_translations(new, {1: copied}, hidden_salt="s")[1].survived_hidden
    assert rnd.evaluate_translations(new, {1: new.render(FAMILIES["wire_frame"].rust_reference)}, hidden_salt="s")[1].survived_hidden


def test_commitment_binds_hotkey_task_and_payload():
    c = protocol.commitment("rust", "hkA", "1")
    assert c != protocol.commitment("rust", "hkB", "1")
    assert c != protocol.commitment("rust", "hkA", "2")
    assert c != protocol.commitment("rust2", "hkA", "1")


def test_kill_claim_without_input_is_refused():
    task = make_task("wire_frame", 3)
    _, wasm = rnd.judge.admit_translation(task.render(FAMILIES["wire_frame"].rust_naive))
    kills, invalid = rnd.judge_witnesses(task, {"t": wasm}, [(5, "t", None, 64)])
    assert kills == {} and invalid == {5: 1}


def test_attack_lab_refuses_everything():
    import subprocess, sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    p = subprocess.run([sys.executable, str(root / "scripts/attack_lab.py")], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr


def test_two_validator_processes_score_identically():
    import subprocess, sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    p = subprocess.run([sys.executable, str(root / "scripts/determinism.py"), "2"], capture_output=True, text=True)
    assert p.returncode == 0 and "byte-identical" in p.stdout, p.stdout + p.stderr


def test_dashboard_reads_the_round_log_and_refuses_bad_ids(tmp_path):
    import hashlib, json, sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "neurons"))
    import dashboard
    rec = {"task_id": "100", "family": "crc32", "seed": 1, "params": {}, "translations": {"1": {"verdict": "ACCEPTED", "survived_hidden": True, "rust": "fn x(){}"}},
           "kills": {"canary": [2, "00ff"]}, "canary": "src", "matured": [], "pending": ["100:1"], "scores": {"1": 0.0, "2": 0.4}, "prev": "0" * 64}
    body = json.dumps(rec, sort_keys=True)
    (tmp_path / "100.json").write_text(body)
    digest = hashlib.sha256(body.encode()).hexdigest()
    (tmp_path / "anchors.json").write_text(json.dumps({digest: "0xabc"}))
    log = dashboard.Log(tmp_path)
    s = log.summary()
    assert s["totals"]["rounds"] == 1 and s["totals"]["canary_kills"] == 1 and s["totals"]["anchored"] == 1
    assert "rust" not in json.dumps(s["rounds"][0]["translations"])
    assert log.round("100")["anchor"] == "0xabc" and log.round("999") is None
    r0 = s["rounds"][0]
    assert r0["canary_kind"] == "mutant" and r0["rust_lines"] == 1 and s["interval"] == 600
    assert all(len(tx) == 66 for _, _, tx in s["escrow_job"]["steps"])
    # a later round where a breaker kills translator 1's pending target from round 100
    rec2 = {"task_id": "101", "family": "crc32", "seed": 2, "params": {}, "translations": {"4": {"verdict": "SEMANTIC_DIVERGENCE_CAUGHT", "survived_hidden": False}},
            "kills": {"100:1": [5, "00ff00"]}, "matured": [], "pending": [], "scores": {"5": 1.0}, "prev": digest}
    (tmp_path / "101.json").write_text(json.dumps(rec2, sort_keys=True))
    log.at = 0
    s = log.summary()
    m = s["miners"]
    assert m["1"]["accepted"] == 1 and m["1"]["cracked"] == 1 and m["4"]["rejected"] == 1 and m["5"]["kills"] == 1
    assert m["2"]["canaries"] == 1 and m["5"]["earned"] == 1.0 and m["1"]["recent"][-1] is None and m["5"]["recent"][-1] == "kill"
    assert s["kill_log"] == [{"block": 101, "target_round": "100", "translator": "1", "breaker": 5, "family": "crc32",
                              "age": 1, "bytes": 3, "time": s["kill_log"][0]["time"]}]
    staged = {n["uid"]: n["staged"] for n in s["neurons"]}
    assert staged[1] is False and staged[4] is True and s["roster_live"] is False
    assert dashboard.describe(9, "5Unknown", 2, False) == {"uid": 9, "hotkey": "5Unknown", "role": "breaker", "label": "", "staged": False}
    import re
    assert not re.fullmatch(r"/api/round/(\d{1,12})", "/api/round/../state")
    assert not re.fullmatch(r"/fonts/([A-Za-z0-9-]{1,40}\.woff2)", "/fonts/../../x.woff2")


def test_dictionary_accepts_literals_with_leading_zeros():
    toks = fuzz.constants(b"", 'const D: &[u8] = b"0123456789"; let x = 0x1F; let y = 007;')
    assert isinstance(toks, list)


def test_c_out_of_bounds_index_is_undefined_not_a_break():
    from quench import build, judge
    c = build.compile_c("static uint8_t tab[8];\n"
                        "int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {\n"
                        "    out[0] = n ? tab[in[0]] : 0; return 1; }\n")
    r = build.compile_rust("#![no_std]\npub fn target(_i: &[u8], out: &mut [u8]) -> i32 { out[0] = 0; 1 }\n")
    assert judge.check_witness(c, r, bytes([3])).code == judge.NO_DIVERGENCE
    assert judge.check_witness(c, r, bytes([200])).code == judge.C_UB_OUT_OF_DOMAIN  # tab[200] is past the array


def test_screen_refuses_compile_time_host_access_in_every_spelling():
    import pytest
    from quench import build
    rust_attacks = ['include!("/etc/passwd");', 'const K: &str = include_str!("/x");', "use core::include_bytes as b;",
                    'compile_error!(env!("HOME"));', 'const V: Option<&str> = option_env!("KEY");',
                    'use ::core::env as e;', '#[path = "/etc/passwd"] mod m;', "mod secrets;", "extern crate std;",
                    'r#include!("/x");', '/* include!("/x") */ fn f() {}',  # comments are scanned too
                    # rustc skips a comment between a macro's name and its `!`, and comments nest. An outside review got through with these
                    'const K: &str = include_str/*x*/!("/x");', 'const K: &str = include_str/*a/*b*/c*/!("/x");', 'const K: &str = include_str// x\n!("/x");',
                    'include/*a/*b*/c*/!("/x");', 'include // x\n !("/x");', 'const V: &str = env/**/!("HOME");',
                    # a macro can be handed the name, or the pieces of `mod x;`
                    'macro_rules! m { ($x:ident) => { $x!("/x") }; }\nconst S: &str = m!(include_str);', 'macro_rules! m { ($x:ident) => { $x!("/x"); }; }\nm!(include);',
                    'macro_rules! m { ($a:tt {} $b:tt $c:tt) => { $a $b $c }; }\nm!(mod {} x ;);',
                    '#[/**/path = "/etc/passwd"] mod/**/m;', '#[cfg_attr(all(), path = "/etc/passwd")] mod /*x*/ m;', "mod/**/secrets/**/;", "use core::{mem, include as i};",
                    'core::arch::global_asm!(".incbin \\"/x\\"");',
                    # what looks like the start of a comment or a string to a careless reader must not hide what follows
                    "const Q: char = '\"'; include/**/!(\"/x\");", 'const R: &str = r#"" /* "#; include/**/!("/x");', "fn f<'a>(x: &'a str) {} include/**/!(\"/x\");"]
    for src in rust_attacks:
        with pytest.raises(build.CompileError) as e:
            build.screen("#![no_std]\n" + src, "rust")
        assert e.value.forbidden, src
    with pytest.raises(build.CompileError):  # rustc ignores a first line like this one, so it must not open a comment for us
        build.screen('#!/*\ninclude/**/!("/x");\n', "rust")
    c_attacks = ['#include "/etc/passwd"', '#/**/include "/x"', '%:include "/x"', '#inc\\\nlude "/x"',
                 'static const char k[] = {\n#embed "/x"\n};', '_Pragma("x")', '#if __has_include("/x")\n#endif',
                 'static const char k[] = {\n#em\\ \nbed "/x"\n};', '__asm__(".incbin \\"/x\\"");', 'asm(".incbin \\"/x\\"");', 'void f(void) { __asm volatile(".incbin \\"/x\\""); }']
    for src in c_attacks:
        with pytest.raises(build.CompileError) as e:
            build.screen(src, "c")
        assert e.value.forbidden, src
    build.screen("#![no_std]\nmod inner { pub fn f() {} }\npub fn target(i: &[u8], o: &mut [u8]) -> i32 { 0 }", "rust")
    for fine in ("struct Env { env: u32 } fn f(env: &Env) -> u32 { let env = env.env; env + 1 }", "// include the trailing byte, mod 7;\nfn f(path: usize) -> usize { let path = path; path }",
                 'macro_rules! put { ($o:expr, $b:expr) => { $o[0] = $b } }', "fn f<'env>(x: &'env [u8]) -> char { 'e' }", "#[derive(Clone)] struct P { path: u8 }"):
        build.screen("#![no_std]\n" + fine, "rust")
    build.screen("#define N 4\nint32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) { return 0; }", "c")


def test_published_detail_drops_quoted_source():
    from quench import judge
    log = "error: expected item, found `{`\n --> /secret/path.json:1:1\n  |\n1 | {\"secretSeed\": \"0xS\"}\n  | ^\n"
    assert judge.public_detail(log) == "error: expected item, found `{`"


def test_seed_commitments_are_checked(tmp_path):
    """Record n commits to the secret round n+1 reveals; verify fails a round whose secret was never committed."""
    import hashlib
    import json
    from argparse import Namespace
    from quench.__main__ import cmd_verify
    from quench.tasks import FAMILIES_V1, pick_task, seed_commit

    def write(recs):
        prev = "0" * 64
        for i, r in enumerate(recs):
            body = json.dumps({**r, "prev": prev}, sort_keys=True, default=str)
            prev = hashlib.sha256(body.encode()).hexdigest()
            (tmp_path / f"{i}.json").write_text(body)
        (tmp_path / "HEAD").write_text(prev)

    def rec(i, secret, nxt, legacy=False):
        t = pick_task(secret, f"{i:064x}", FAMILIES_V1 if legacy else None)
        return {"task_id": str(i), "block_hash": f"{i:064x}", "family": t.family, "seed": t.seed, "translations": {},
                "seed_secret": secret, "next_seed_commit": seed_commit(nxt)} | ({} if legacy else {"families": sorted(FAMILIES)})

    a, b, c = "a" * 64, "b" * 64, "c" * 64
    args = Namespace(rounds=str(tmp_path), anchors=0, rejudge=0)
    write([rec(1, a, b), rec(2, b, c)])
    assert cmd_verify(args) == 0
    write([rec(1, a, b, legacy=True), rec(2, b, c)])  # a record from before records named their family list
    assert cmd_verify(args) == 0
    write([rec(1, a, b), rec(2, c, c)])  # round 2 reveals a secret round 1 never committed to
    assert cmd_verify(args) == 1
    assert pick_task(a, "00" * 32).seed >= 2 ** 32 or pick_task(b, "00" * 32).seed >= 2 ** 32  # 64-bit seeds


def test_round_without_a_found_canary_ages_nothing():
    pend = [{"id": "1:1", "uid": 1, "age": rnd.BREAK_WINDOW}, {"id": "2:1", "uid": 1, "age": 3}]
    scores, still, matured = rnd.settle(pend, {}, [2], live=False)
    assert matured == [] and [e["age"] for e in still] == [rnd.BREAK_WINDOW, 3] and scores == {1: 0.0, 2: 0.0}
    scores, still, matured = rnd.settle(pend, {rnd.CANARY_ID: (2, "00")}, [2])
    assert [e["id"] for e in matured] == ["1:1"] and still[0]["age"] == 4


def test_certificate_checks_the_whole_run(tmp_path):
    import hashlib
    import json
    from quench import cert
    from quench.tasks import pick_task, seed_commit
    s1, s2, s3, bh = "a" * 64, "b" * 64, "c" * 64, "ab" * 32
    task = pick_task(s1, bh)
    rust = task.render(FAMILIES[task.family].rust_reference)

    def write(recs):
        prev, digests = "0" * 64, []
        for r in recs:
            body = json.dumps({**r, "prev": prev}, sort_keys=True)
            prev = hashlib.sha256(body.encode()).hexdigest()
            digests.append(prev)
            (tmp_path / f"{r['task_id']}.json").write_text(body)
        (tmp_path / "HEAD").write_text(prev)
        (tmp_path / "anchors.json").write_text(json.dumps({prev: "0xfeed"}))
        return digests

    def recs(kill_mid=False):
        base = {"family": task.family, "seed": task.seed, "staged": True, "block_hash": bh, "hidden_salt": "salt",
                "c_sha256": hashlib.sha256(task.c_src.encode()).hexdigest(), "translations": {}, "kills": {rnd.CANARY_ID: [2, "00"]},
                "matured": [], "pending": ["100:1"], "window_counted": True, "breakers_answered": [2], "families": sorted(FAMILIES)}
        return [{**base, "task_id": "100", "seed_secret": s1, "next_seed_commit": seed_commit(s2),
                 "translations": {"1": {"verdict": "ACCEPTED", "survived_hidden": True, "rust": rust}}},
                {**base, "task_id": "101", "seed_secret": s2, "next_seed_commit": seed_commit(s3),
                 "kills": {"100:1": [2, "00"]} if kill_mid else base["kills"]},
                {**base, "task_id": "102", "seed_secret": s3, "next_seed_commit": seed_commit(s1), "pending": [], "matured": ["100:1"]}]

    write(recs())
    c = cert.build(tmp_path, "100:1")
    assert c["anchor"]["tx"] == "0xfeed" and len(c["records"]) == 3
    res = {n: ok for n, ok, _ in cert.check(c, read_anchor=lambda tx: c["anchor"]["digest"])}
    assert all(res.values()), res
    bad = {**c, "rust": rust.replace("pub fn target", "pub fn target_unused") + "\npub fn target(_i: &[u8], _o: &mut [u8]) -> i32 { 0 }\n"}
    res = {n: ok for n, ok, _ in cert.check(bad)}
    assert not res["first record accepted this exact Rust"] and not res["re-run: safe-Rust gate and 120 hidden tests"]
    write(recs(kill_mid=True))  # a kill inside the window: no longer paid, and the bundle can't hide it
    res = {n: ok for n, ok, _ in cert.check({**c, "records": [(tmp_path / f"{i}.json").read_text() for i in (100, 101, 102)],
                                            "anchor": None})}
    assert not res["never broken"] and not res["anchored on chain"]


def test_break_targets_are_shared_until_the_cap_then_sharded_with_full_coverage():
    back = {f"p{i}": f"{i}:1" for i in range(30)} | {"c": rnd.CANARY_ID}
    pids = list(back)
    small = rnd.assign_targets(pids, back, [2, 5, 6], "salt", per_target=10, round_s=400)
    assert all(s == set(pids) for s in small.values())  # 31 targets x 10 s fits in 400 s: everyone sees everything
    big = rnd.assign_targets(pids, back, [2, 5, 6], "salt", per_target=10, round_s=120)  # 12 slots: canary + 11
    assert all("c" in s and len(s) == 12 for s in big.values())
    assert set().union(*big.values()) == set(pids)  # 3 x 11 >= 30: every target still covered this round
    assert big == rnd.assign_targets(pids, back, [6, 2, 5], "salt", per_target=10, round_s=120)
    assert big != rnd.assign_targets(pids, back, [2, 5, 6], "salt2", per_target=10, round_s=120)


def test_verify_replays_audit_kills(tmp_path):
    """Anyone can confirm an audit kill from the log alone; a witness that doesn't break the recorded translation fails."""
    import hashlib, json, random
    from argparse import Namespace
    from quench import backdoors
    from quench.__main__ import cmd_verify
    task = make_task("leb128", 70)
    bad = backdoors.plant(task.render(FAMILIES["leb128"].rust_reference), backdoors.heldout2(random.Random("audit"))[0][1])
    found = rnd.audit([{"id": "1:1", "task_id": "1", "rust": bad}], {"1": task}, salt="s")

    def write(kills):
        prev = "0" * 64
        recs = [{"task_id": "1", "family": "leb128", "seed": 70, "staged": True, "translations": {"1": {"rust": bad}}},
                {"task_id": "2", "translations": {}, "audit_kills": kills}]
        for i, r in enumerate(recs):
            body = json.dumps({**r, "prev": prev}, sort_keys=True)
            prev = hashlib.sha256(body.encode()).hexdigest()
            (tmp_path / f"{i}.json").write_text(body)
        (tmp_path / "HEAD").write_text(prev)

    args = Namespace(rounds=str(tmp_path), anchors=0, rejudge=0)
    write(found)
    assert found and cmd_verify(args) == 0
    write({"1:1": ["00", 64]})
    assert cmd_verify(args) == 1


@pytest.mark.parametrize("workers", [1, 2])  # 1 runs each search in the request thread, 2 in a forkserver pool
def test_breaker_answers_concurrent_callers(workers):
    """Three callers at once, as when two validators and a customer job hit one breaker (both live breakers
    hung on Dec 13 when each request forked its worker pool from the threaded HTTP server)."""
    import random
    from concurrent.futures import ThreadPoolExecutor
    from quench import backdoors
    from neurons import miner
    task = make_task("leb128", 70)
    _, guard, _ = backdoors.shapes(random.Random(1))[0]
    src = backdoors.plant(task.render(FAMILIES["leb128"].rust_reference), guard)
    brk = miner.breaker_routes(workers)["/break"]
    req = {"jobs": [{"task_id": "t", "c_src": task.c_src, "family": "leb128", "seed": 70,
                     "targets": {"a": src, "b": src}}], "budget_s": 4}
    pool = ThreadPoolExecutor(3)
    futs = [pool.submit(brk, "test", req) for _ in range(3)]
    try:
        outs = [f.result(timeout=120) for f in futs]
    finally:
        pool.shutdown(wait=False)  # a hung call must fail the test, not hang it
    assert all(len(o["witnesses"]) == 2 for o in outs)


def test_validator_slots_stay_apart():
    """Rounds of any length: two validators at offsets 0 and 450 of a 900 s period never start closer than 450 s."""
    import random
    from neurons.validator import until_slot
    rng = random.Random(7)
    for _ in range(200):
        now = rng.uniform(0, 10 ** 7)
        a, b = now + until_slot(900, 0, now), now + until_slot(900, 450, now)
        assert 0 <= a - now < 900 and 0 <= b - now < 900
        assert a % 900 == 0 and (b - 450) % 900 == 0
        assert abs(a - b) == 450


def test_dashboard_escrow_labels_follow_transactions_and_quorum():
    from neurons import dashboard

    jobs = dashboard._load_customer_jobs(dashboard.ROOT / "docs" / "jobs")
    steps = {j["name"]: [tag for tag, _, _ in j["steps"]] for j in jobs}
    assert steps["ns_parse"] == [
        "Posted", "Bonded", "Accept vote", "Accepted", "Kill vote", "Killed",
        "Bonded", "Accept vote", "Accepted", "Closed", "Withdrawn", "Withdrawn",
    ]
    assert steps["fnmatch"][-2:] == ["Killed", "Closed"]
    assert steps["fnmatch-v3"][-3:] == ["Closed", "Withdrawn", "Withdrawn"]
