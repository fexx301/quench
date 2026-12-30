"""Proofs: the prover never claims what is false, the checker accepts nothing else, and each fact is paid once."""
import hashlib
import json
import os
import random
import threading
import time
import zlib
from types import SimpleNamespace

import pytest

from quench import build, judge, protocol, prove, replay, round as rnd, rules
from quench.tasks import FAMILIES, hidden_inputs, make_task


def wasm(rust):
    return judge.admit_translation(rust)[1]


@pytest.fixture(scope="module")
def leb():
    task = make_task("leb128", 70)
    ref = task.render(FAMILIES["leb128"].rust_reference)
    return SimpleNamespace(task=task, ref=ref, c=build.compile_c(task.c_src), rust=wasm(ref), examples=hidden_inputs(task, 64))


@pytest.fixture(scope="module")
def proof(leb):
    return prove.search(leb.c, leb.rust, 4, examples=leb.examples)["proof"]


def test_a_correct_translation_is_proven_and_a_wrong_one_is_broken(leb, proof):
    assert prove.check(leb.c, leb.rust, proof)["bytes"] == 4
    task = make_task("wire_frame", 11)
    c, naive = build.compile_c(task.c_src), wasm(task.render(FAMILIES["wire_frame"].rust_naive))
    got = prove.climb(c, naive, rnd.RUNGS)[1]
    assert got and judge.check_witness(c, naive, *got).code == judge.SEMANTIC_DIVERGENCE_CAUGHT


def test_a_planted_backdoor_cannot_be_proven_past_its_trigger(leb):
    """The magic bytes sit at offsets 0 to 3, so the bug is out of reach for 3 bytes and inevitable from 4 on."""
    src = leb.ref.replace("{\n    let (mut i", "{\n    if input.len() >= 4 && input[..4] == [201, 17, 90, 3] { return 77; }\n    let (mut i", 1)
    assert src != leb.ref
    best, hit = prove.climb(leb.c, wasm(src), (1, 2, 3, 4), examples=leb.examples)
    assert best["bytes"] == 3 and hit[0][:4] == bytes([201, 17, 90, 3])  # found by reasoning: no test has these bytes


def test_a_proof_is_about_two_exact_programs(leb, proof):
    other = make_task("leb128", 71)
    for c, r in ((build.compile_c(other.c_src), leb.rust), (leb.c, wasm(other.render(FAMILIES["leb128"].rust_reference))), (leb.rust, leb.c)):
        with pytest.raises(ValueError, match="different programs"):
            prove.check(c, r, proof)


def test_a_proof_made_on_one_machine_holds_on_another(leb, proof, tmp_path, monkeypatch):
    """Compiling again elsewhere must give the same programs, and names or debug data must not matter."""
    monkeypatch.setattr(build, "CACHE", tmp_path / "a")
    c, r = build.compile_c(leb.task.c_src), wasm(leb.ref)
    assert (c, r) == (leb.c, leb.rust) and b"/tmp" not in c and str(tmp_path).encode() not in c + r
    note = b"\x00\x06\x04noteX"  # a custom section
    assert prove.check(leb.c + note, leb.rust + note, proof)["bytes"] == 4


def test_the_checker_refuses_damaged_proofs(leb, proof):
    """Flip bytes, cut the end, claim more. Nothing may pass that says anything new, and nothing may hang."""
    rng, accepted = random.Random(5), 0
    head = 8 + 64  # magic and the two module hashes
    cases = [proof[:-1], proof + b"\0", proof[:head] + bytes([5]) + proof[head + 1:], b"", proof[:head]]
    for _ in range(60):
        b = bytearray(proof)
        for _ in range(rng.randint(1, 3)):
            b[rng.randrange(head, len(b))] ^= 1 << rng.randrange(8)
        cases.append(bytes(b))
    for bad in cases:
        try:
            accepted += prove.check(leb.c, leb.rust, bad)["bytes"] != 4
        except ValueError:
            pass
    assert accepted == 0


def test_a_stretch_of_a_real_example_can_be_anything():
    """Long inputs: one stretch unknown, the rest fixed. A bug anywhere in reach is found, and the claim names its input."""
    import json
    from pathlib import Path
    record = json.loads((Path(__file__).parents[1] / "docs/jobs/redis_crc16.json").read_text())
    rust = (Path(__file__).parents[1] / "docs/jobs/redis_crc16.rs").read_text()
    c, good = build.compile_c(record["c_src"]), wasm(rust)
    example = [(b"The quick brown fox jumps over the lazy dog", 4096)]
    got = prove.sweep(c, good, example)
    assert got["result"] == "swept" and got["proved"] == 11 and got["stopped"] == got["skipped"] == 0
    rows = prove.check_all(c, good, got["proofs"])
    assert len(rows) == 11 and bytes.fromhex(rows[0]["around"]) == example[0][0] and (rows[3]["from"], rows[3]["to"]) == (12, 16)
    at = rust.index("{", rust.index("pub fn target")) + 1
    arg = rust[rust.index("pub fn target"):].split("(")[1].split(":")[0].strip()
    bad = wasm(rust[:at] + f" if {arg}.len() == 43 && {arg}[20] == 7 && {arg}[22] == 250 {{ return 1; }}" + rust[at:])
    hit = prove.sweep(c, bad, example)
    assert hit["result"] == "broken" and judge.check_witness(c, bad, bytes.fromhex(hit["hex"]), hit["cap"]).code == judge.SEMANTIC_DIVERGENCE_CAUGHT


def test_climbing_steps_over_one_hard_length(monkeypatch):
    tried = []

    def search(c, r, n, **_):
        tried.append(n)
        return {"result": "proved" if n in (1, 4, 8) else "stopped", "bytes": n}
    monkeypatch.setattr(prove, "search", search)
    assert prove.climb(b"", b"", rnd.RUNGS)[0]["bytes"] == 8 and tried == [1, 2, 4, 8, 12, 16]


def test_the_prover_is_built_when_missing_or_out_of_date(tmp_path, monkeypatch):
    crate, tools = tmp_path / "prover", tmp_path / "bin"
    (crate / "src").mkdir(parents=True)
    tools.mkdir()
    for f in ("Cargo.toml", "Cargo.lock", "src/lib.rs"):
        (crate / f).write_text("")
    cargo = tools / "cargo"
    cargo.write_text(f'#!/bin/sh\necho built >> {tmp_path}/log\nmkdir -p {crate}/target/release\n: > {crate}/target/release/quench-prove\n')
    cargo.chmod(0o755)
    monkeypatch.setattr(prove, "CRATE", crate)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")

    def builds():
        prove.binary.cache_clear()
        prove.binary()
        return len((tmp_path / "log").read_text().split())
    try:
        assert [builds(), builds()] == [1, 1]
        later = time.time() + 5
        os.utime(crate / "src/lib.rs", (later, later))
        assert builds() == 2
        cargo.write_text("#!/bin/sh\necho no such toolchain >&2\nexit 1\n")
        os.utime(crate / "src/lib.rs", (later + 5, later + 5))
        with pytest.raises(FileNotFoundError, match="no such toolchain"):
            builds()
        assert not prove.built()
    finally:
        prove.binary.cache_clear()


def test_unpack_bounds_what_a_miner_sends():
    import base64
    assert prove.unpack(prove.pack(b"abc" * 1000)) == b"abc" * 1000
    bomb = base64.b64encode(zlib.compress(b"\0" * (prove.MAX_PROOF_BYTES + 1), 9)).decode()
    with pytest.raises(ValueError, match="too large"):
        prove.unpack(bomb)


def test_effort_gives_the_same_answer_twice(leb):
    a, b = ([(r["result"], r.get("proof"), r["steps"]) for r in (prove.search(leb.c, leb.rust, n, seconds=600, effort=60) for n in (2, 12))] for _ in range(2))
    assert a == b and a[0][0] == "proved" and a[1][0] == "stopped"


def test_claims_are_checked_longest_first_and_false_ones_cost(leb, proof):
    digest = hashlib.sha256(proof).hexdigest()
    files, asked = {(7, digest): proof, (8, digest): proof, (9, "f" * 64): b"junk", (6, digest): proof}, []

    def fetch(uid, d):
        asked.append(uid)
        return files[uid, d]
    targets = dict(c_wasm={"t": leb.c}, targets={"t": leb.rust}, fetch=fetch, salt="s")
    ok, bad = rnd.judge_proofs(proven={"t": 0}, claims=[(7, "t", 4, digest), (9, "t", 64, "f" * 64), (6, "t", 32, digest)], **targets)
    assert ok["t"]["uid"] == 7 and ok["t"]["bytes"] == 4 and bad == {9: 1, 6: 1}  # 6 sent a real proof for less than it claimed
    assert asked == [9, 6, 7]
    asked.clear()
    assert rnd.judge_proofs(proven={"t": 4}, claims=[(7, "t", 4, digest)], **targets) == ({}, {}) and not asked  # already paid
    assert rnd.judge_proofs(proven={}, claims=[(9, "t", 64, "f" * 64)], seconds=-1, **targets) == ({}, {}) and not asked  # out of time
    ok, bad = rnd.judge_proofs(proven={}, claims=[(9, "t", 64, "f" * 64), (7, "t", 4, digest)], last={9}, **targets)
    assert ok["t"]["uid"] == 7 and asked == [7] and not bad  # whoever sent a false one before is asked after everybody else
    winners = {rnd.judge_proofs(proven={}, claims=[(7, "t", 4, digest), (8, "t", 4, digest)], **{**targets, "salt": str(i)})[0]["t"]["uid"]
               for i in range(20)}
    assert winners == {7, 8}  # equal proofs: a lottery, not the lower uid


def test_a_crowd_of_new_keys_cannot_use_up_the_time_for_checking(leb, proof, monkeypatch):
    """A false proof costs a key without a score nothing. An outside review pointed this out on December 30, 2026."""
    digest, now, asked = hashlib.sha256(proof).hexdigest(), [0.0], []

    def fetch(uid, d):
        asked.append(uid)
        now[0] += 60
        return proof if uid in (7, 8) else b"junk"
    monkeypatch.setattr(rnd.time, "monotonic", lambda: now[0])
    crowd = [(u, "t", 64, "f" * 64) for u in range(20, 40)]
    at = dict(c_wasm={"t": leb.c}, targets={"t": leb.rust}, proven={}, fetch=fetch, salt="s", seconds=300)
    ok, _ = rnd.judge_proofs(claims=crowd + [(7, "t", 4, digest)], **at)
    assert not ok and len(asked) == 6                                             # without a record of who has proven something before
    asked.clear()
    ok, bad = rnd.judge_proofs(claims=crowd + [(7, "t", 4, digest)], known={7}, **at)
    assert ok["t"]["uid"] == 7 and asked[-1] == 7 and len(asked) == 4 and 7 not in bad
    asked.clear()
    ok, _ = rnd.judge_proofs(claims=crowd[:2] + [(8, "t", 4, digest)], known={7}, **at)
    assert ok["t"]["uid"] == 8                                                    # new keys still get their turn


def test_every_fact_is_paid_once():
    """Whoever ends up with a translation gets the same amount, so planting a bug or hiding one never adds anything."""
    W, e = rnd.BREAK_WINDOW, {"id": "t:1", "uid": 1, "age": 0, "part": .5, "quality": .8, "proven": 0}
    price = rnd.price(e)

    def run(kill_at=None, killer=2, audit=False, rungs=()):
        """Pay per uid over a translation's life. `rungs` = [(round, uid, bytes)]."""
        pending, pay = [dict(e)], {}
        for r in range(W + 2):
            proofs = {"t:1": {"uid": u, "bytes": n} for at, u, n in rungs if at == r}
            kills = {"t:1": (killer, "00")} if r == kill_at else {}
            ripe = rnd.due(pending, kills, True)
            s, pending, _ = rnd.settle(pending, kills, [2, 3], audited={x["id"] for x in ripe} if audit else set(), proofs=proofs)
            for u, v in s.items():
                pay[u] = pay.get(u, 0) + v
        return pay

    assert run()[1] == pytest.approx(price)
    for at in range(W + 1):  # its own breaker reports the planted bug, at any time: never more than an honest translation
        assert run(kill_at=at)[2] == pytest.approx(price) and run(kill_at=at)[1] == 0
    assert sum(run(kill_at=5, killer=3).values()) == pytest.approx(price)  # or an outsider does
    assert sum(run(audit=True).values()) == 0                              # or the validator does
    rung = rnd.BREAKER_SHARE * (1 - rnd.CANARY_PART) / len(rnd.RUNGS) * .5
    at_once, later = run(kill_at=1, rungs=[(1, 2, 64)]), run(kill_at=2, rungs=[(1, 2, 64)])
    assert at_once == pytest.approx(later) and at_once[2] == pytest.approx(price + 10 * rung)  # who finds a bug gains nothing by waiting for the proofs
    once = run(rungs=[(1, 2, 8)])
    assert once[2] == pytest.approx(4 * rung) and once[1] == pytest.approx(price)
    many = run(rungs=[(1, 2, 4), (2, 3, 8), (3, 2, 8), (4, 3, 6), (5, 2, 64), (6, 3, 4096)])
    assert many[2] + many[3] == pytest.approx(len(rnd.RUNGS) * rung)       # however it is divided up


def test_what_nobody_earned_is_burned():
    s, _, _ = rnd.settle([{"id": "a", "uid": 1, "age": rnd.BREAK_WINDOW, "quality": .7}], {rnd.CANARY_ID: (2, "00")}, [2])
    burned = rnd.burn(s, 0)
    assert sum(burned.values()) == pytest.approx(1) and burned[0] == pytest.approx(1 - .42 - .04) and burned[1] == s[1]
    crowd = [{"id": str(i), "uid": i, "age": rnd.BREAK_WINDOW} for i in range(1, 4)]  # three rounds' worth maturing at once
    s, _, _ = rnd.settle(crowd, {}, [])
    assert sum(s.values()) == pytest.approx(1) and rnd.burn(s, 0)[0] == pytest.approx(0)


def test_claims_from_a_breaker_are_untrusted():
    from neurons.validator import parse_claims
    good = {"target": "123456789012", "bytes": 8, "sha256": "a" * 64}
    odd = [None, 7, {}, {**good, "bytes": True}, {**good, "bytes": "8"}, {**good, "bytes": 5000}, {**good, "bytes": -1}, {**good, "sha256": "A" * 64},
           {**good, "sha256": None}, {**good, "target": ["x"]}, {**good, "target": "other"}, {**good, "target": None}]
    back = {"123456789012": "500:1"}
    want = (4, "500:1", 8, "a" * 64)
    assert parse_claims(4, {"proofs": [*odd, good, {**good, "target": 123456789012}]}, back) == [want, want]
    assert [parse_claims(4, r, back) for r in (None, [], {}, {"proofs": 3}, {"proofs": {"a": 1}})] == [[]] * 5


def test_a_claimed_proof_stays_until_it_is_fetched(proof):
    """The worker may replace it with a longer one before the validator asks, and that must not look like a false claim."""
    from neurons.miner import Proofs
    store = Proofs()
    t = store.see("k", b"", "", [], 0)
    assert store.claim("x", t) is None and store.next() == (t, 1)
    store.add(t, 4, proof)
    claim = store.claim("x", t)
    store.add(t, 8, b"a longer one")
    assert claim["bytes"] == 4 and prove.unpack(store.claimed[claim["sha256"]]) == proof
    assert store.see("k", b"", "", [], 16) is t and store.claim("x", t) is None  # somebody else was paid up to 16
    assert store.next() == (t, 24)
    t["tries"] = 1
    assert store.next() == (t, 32)  # one failure at 24, so the length above gets a try
    t["tries"] = 2
    assert store.next() == (t, 24)
    store.KEEP = 1
    store.add(t, 32, b"longer still")
    store.claim("x", t)
    assert len(store.claimed) == 1


def test_a_breaker_without_the_prover_still_breaks(leb, monkeypatch, capsys):
    from neurons import miner
    monkeypatch.setattr(prove, "built", lambda: False)
    monkeypatch.setattr(prove, "climb", None)  # would raise if called
    at = leb.ref.index("{", leb.ref.index("pub fn target")) + 1
    bad = leb.ref[:at] + " if input.len() == 3 && input[0] == 201 { return 5; }" + leb.ref[at:]
    brk = miner.breaker_routes(1, idle=True)["/break"]
    out = brk("v", {"jobs": [{"task_id": "t", "c_src": leb.task.c_src, "family": "leb128", "seed": 70, "targets": {"a": bad}}], "budget_s": 6})
    assert len(out["witnesses"]) == 1 and out["proofs"] == [] and "not proving" in capsys.readouterr().out


def test_a_proof_counts_once_everybody_has_had_a_round():
    """The author's own breaker could begin before the translation was shown to anybody else."""
    pending = [dict(id="held back", age=-1), dict(id="new", age=0), dict(id="shown before", age=1), dict(id="old", age=19), dict(id="broken", age=3)]
    assert rnd.provable(pending) == {"shown before", "old", "broken"}


def test_a_whole_round_offline(tmp_path, monkeypatch):
    """Two honest translators, a backdoored one and a real breaker, over signed HTTP, with only the chain faked."""
    from bittensor_core import Keypair
    from neurons import miner, validator
    key = {n: Keypair.create_from_uri(f"//Quench{n}") for n in ("Owner", "A", "B", "Bad", "Breaker")}
    task = make_task("leb128", 70, staged=True)
    ref = task.render(FAMILIES["leb128"].rust_reference)
    other = rules.translate(task.c_src)
    at = ref.index("{", ref.index("pub fn target")) + 1
    bad = ref[:at] + " if input.len() == 3 && input[0] == 201 && input[2] == 77 { return 5; }" + ref[at:]
    assert len({wasm(ref), wasm(other), wasm(bad)}) == 3
    servers, nodes = [], [dict(uid=0, hotkey=key["Owner"].ss58_address, ip=None, port=0, role=0, owner=True)]
    roles = {n: (1, miner.translator_routes(key[n].ss58_address, lambda *_, s=s: s)) for n, s in (("A", ref), ("B", other), ("Bad", bad))}
    roles["Breaker"] = (2, miner.breaker_routes(2, key["Breaker"].ss58_address))
    for uid, (name, (role, routes)) in enumerate(roles.items(), 1):
        srv = protocol.serve(0, key[name], routes, lambda hk: hk == key["Owner"].ss58_address, host="127.0.0.1")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        nodes.append(dict(uid=uid, hotkey=key[name].ss58_address, ip="127.0.0.1", port=srv.server_address[1], role=role))
    chain = validator.chain
    blocks = iter((500, 510, 520))
    for name, fake in dict(neurons=lambda *_: nodes, block_hash=lambda *_: (next(blocks), "0x" + "ab" * 32),
                           wait_next_block=lambda _, n: (n + 1, f"0x{n:064x}"), lan_ip=lambda: "10.0.0.1").items():
        monkeypatch.setattr(chain, name, fake)
    monkeypatch.setattr(validator, "pick_task", lambda *_: task)
    monkeypatch.setattr(validator, "ROUNDS", tmp_path)
    logs, pending, w = [], [], SimpleNamespace(hotkey=key["Owner"])
    try:
        # the canary's original is held back in the first round and served in the second
        first, second, record = (validator.run_round(SimpleNamespace(block=0), w, 692, 60, 6, logs.append, pending, "s", "s", 40)[1] for _ in range(3))
    finally:
        for srv in servers:
            srv.shutdown()
    text = "\n".join(logs)
    assert first["held_back"] in {"500:1", "500:2", "500:3"} and "ALARM" not in text
    assert "canary" in first["kills"] and first["window_counted"], text
    assert "500:3" in first["kills"] | second["kills"], text  # its trigger is three bytes long, so the prover meets it on the way up
    assert not first["proofs"] and first["held_back"] not in second["proofs"], text  # nobody is paid in the first round that shows a translation
    proofs = second["proofs"] | record["proofs"]
    assert proofs["500:1"]["bytes"] >= 2 and "500:3" not in proofs, text
    for p in proofs.values():
        packed = (tmp_path / "proofs" / f"{p['sha256']}.qp.z").read_bytes()
        assert p["uid"] == 4 and hashlib.sha256(zlib.decompress(packed)).hexdigest() == p["sha256"]
    assert next(e for e in pending if e["id"] == "500:1")["proven"] == proofs["500:1"]["bytes"]
    for r in (first, second, record):
        assert sum(r["scores"].values()) == pytest.approx(1) and r["burned"] == pytest.approx(r["scores"][0]) and r["burned"] > 0
        assert r["scores"][4] > 0 and r["scoring"] == rnd.SCORING
    # Anybody can work the last round out again from the records alone, shares of the translations included.
    monkeypatch.setattr(replay, "pick_task", lambda *_: task)
    for r in (first, second, record):
        validator.append_record(r)
    bodies = [(tmp_path / f"{n}.json").read_text() for n in (500, 510, 520)]

    def again(*bodies):
        return replay.check({"records": bodies, "tx": "0x" + "0" * 64, "block": 520}, 520, lambda *_, **__: hashlib.sha256(bodies[-1].encode()).hexdigest(),
                            lambda sha: zlib.decompress((tmp_path / "proofs" / f"{sha}.qp.z").read_bytes()))
    assert any("verdicts match" in line for line in again(*bodies))
    forged = json.loads(bodies[2])
    forged["parts"] = {u: p / 2 for u, p in forged["parts"].items()}
    with pytest.raises(ValueError, match="shares mismatch"):
        again(*bodies[:2], json.dumps(forged))
