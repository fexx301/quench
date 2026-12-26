"""Escrow jobs that run themselves: every role alone, on a local chain, with no script in charge."""
import json
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from quench import build, desk, job, judge, protocol

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (shutil.which("anvil") or (Path.home() / ".foundry/bin/anvil").exists()), reason="needs Foundry")
FEE = 10**16


def source(name):
    from scripts.prove_jobs import paid
    c, rust, examples = paid(name)
    return {"c": c, "examples": [[d.hex(), cap] for d, cap in examples[:40]]}, rust


@pytest.fixture
def world(tmp_path):
    """A chain that makes a block on its own, the board, and accounts registered as one of each role."""
    from bittensor_core import Keypair
    from eth_account import Account
    from neurons import miner
    from scripts.settlement_gas import Bench
    from scripts.v4_rehearse import anvil
    Account.enable_unaudited_hdwallet_features()
    keys = [Account.from_mnemonic("test test test test test test test test test test test junk", account_path=f"m/44'/60'/0'/0/{i}") for i in range(6)]
    customer, translator, b1, b2, v1, v2 = keys
    with anvil() as rpc:
        bench = Bench(rpc, 51, stake_key=(1).to_bytes(32, "big"), floor_rao=10**6)
        assert [bench.owner.lower(), bench.miner.lower()] == [customer.address.lower(), translator.address.lower()]
        stop = threading.Event()
        pace = SimpleNamespace(seconds=.25)

        def tick():
            while not stop.wait(pace.seconds):
                rpc("anvil_mine", ["0x1"])
        threading.Thread(target=tick, daemon=True).start()
        servers, breakers = [], []
        caller = {n: Keypair.create_from_uri(f"//Desk{n}") for n in ("V1", "V2", "B1", "B2")}
        for uid, name, account in ((2, "B1", b1), (3, "B2", b2)):
            srv = protocol.serve(0, caller[name], miner.breaker_routes(1, name, payee=account.address), lambda hk: True, host="127.0.0.1")
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            servers.append(srv)
            breakers.append(dict(uid=uid, hotkey=caller[name].ss58_address, url=f"http://127.0.0.1:{srv.server_address[1]}"))
        view = lambda account=None: desk.Escrow(rpc, bench.escrow, account)  # noqa: E731
        try:
            yield SimpleNamespace(rpc=rpc, escrow=bench.escrow, view=view, board=desk.Board(tmp_path / "board", view()), breakers=breakers, hotkeys=caller, pace=pace,
                                  customer=customer, translator=translator, b1=b1, b2=b2, v1=v1, v2=v2, folder=tmp_path)
        finally:
            stop.set()
            for srv in servers:
                srv.shutdown()


def crew(w, translate, budget=2):
    return [desk.Translator(w.view(w.translator), w.board, translate, w.folder / "t"),
            desk.Breaker(w.view(w.b1), w.board), desk.Breaker(w.view(w.b2), w.board),
            desk.Validator(w.view(w.v1), w.board, lambda: w.breakers, w.hotkeys["V1"], turn=0, budget_s=budget),
            desk.Validator(w.view(w.v2), w.board, lambda: w.breakers, w.hotkeys["V2"], turn=1, budget_s=budget)]


def live(agents, until, seconds=150):
    """Each agent on its own thread, looking again and again, until the chain says it is over."""
    stop, did = threading.Event(), []

    def loop(a):
        while not stop.wait(.3):
            try:
                did.extend((type(a).__name__, d) for d in a.step())
            except Exception as e:  # as desk.run does
                print(type(a).__name__, type(e).__name__, e)
    threads = [threading.Thread(target=loop, args=(a,), daemon=True) for a in agents]
    for t in threads:
        t.start()
    end = time.time() + seconds
    try:
        while not until() and time.time() < end:
            time.sleep(.3)
        assert until(), did
        time.sleep(3)  # withdrawals
    finally:
        stop.set()
        for t in threads:
            t.join(60)
    return did


def test_a_job_settles_with_nobody_in_charge(world):
    (crc, crc_rust), (dns, dns_rust) = source("redis_crc16"), source("dns_parse")
    before = {k: int(world.rpc("eth_getBalance", [getattr(world, k).address, "latest"]), 16) for k in ("v1", "v2")}
    batch = desk.post(world.view(world.customer), world.board, [crc, dns], FEE, ttl=20, window=120, audit=60)  # long enough for a second search on a slow machine
    rust = {crc["c"]: crc_rust, dns["c"]: dns_rust}
    did = live(crew(world, lambda c, examples: rust[c]), lambda: world.view().batch(batch).closed == 3)
    b = world.view().batch(batch)
    bond = world.view().bond(batch, 0)
    assert bond.live == 3 and b.covered == 3, did                                   # both accepted, searched, paid for
    said = {who: [d for w, d in did if w == who] for who, _ in did}
    assert any("closed it" in d for d in said["Translator"]) and any("coverage" in d for d in said["Breaker"])
    owed = lambda a: world.view().read("claimable(address)", a.address)  # noqa: E731
    assert owed(world.translator) == owed(world.b1) == owed(world.b2) == 0           # each withdrew by itself
    assert {k: int(world.rpc("eth_getBalance", [getattr(world, k).address, "latest"]), 16) for k in before} == before  # validators spent nothing
    assert world.board.get(f"{batch}/0/rust")["sources"] == [crc_rust, dns_rust]
    assert len({v["proof"]["block"] for v in world.board.get(f"{batch}/0/votes") if v["proof"]}) >= 2  # searched more than once
    said = []                                                                        # and a stranger without a key finds the same
    assert desk.recheck(world.view(), world.board, lambda: world.breakers, batch, said.append), said
    assert any("repeat the review: 2 of 2 pass" in x for x in said) and "settled: the chain has closed 2 of 2" in said[-1]
    path = world.board.path(f"{batch}/0/rust")
    path.write_bytes(desk.canonical({"sources": [crc_rust + "// one more remark", dns_rust]}))
    assert not desk.recheck(world.view(), world.board, lambda: world.breakers, batch, said.append)


def test_a_wrong_translation_loses_its_bond_to_a_breaker(world):
    (crc, good) = source("redis_crc16")
    at = good.index("{", good.index("pub fn target")) + 1
    arg = good[good.index("pub fn target"):].split("(")[1].split(":")[0].strip()
    bad = good[:at] + f" if {arg}.len() == 3 && {arg}[1] == 0x5b && {arg}[2] == 0xc7 {{ return 1; }}" + good[at:]
    assert job.run_tests(crc["c"], bad, job.hidden_tests(crc["c"], desk.examples_of(crc), "x"))[1] is None  # tests do not see it
    start = {k: int(world.rpc("eth_getBalance", [getattr(world, k).address, "latest"]), 16) for k in ("b1", "b2")}
    batch = desk.post(world.view(world.customer), world.board, [crc], FEE, ttl=20, window=60, audit=40)
    did = live(crew(world, lambda c, e: bad, budget=6), lambda: world.view().batch(batch).closed == 1)
    assert world.view().bond(batch, 0).live == 0 and any("kill" in d for w, d in did if w == "Breaker"), did
    gained = [int(world.rpc("eth_getBalance", [getattr(world, k).address, "latest"]), 16) - start[k] for k in ("b1", "b2")]
    assert max(gained) > 5 * 10**15                                                 # a bond of 0.01 less gas
    assert world.view().read("claimable(address)", world.customer.address) == FEE   # nothing survived: the whole fee goes back
    assert desk.recheck(world.view(), world.board, lambda: world.breakers, batch, print)


def test_the_second_validator_steps_in_and_covers_for_a_silent_breaker(world):
    """Validator 0 never asks anyone. Breaker 2 is offline. The job still settles, and only the one who searched is paid."""
    crc, rust = source("redis_crc16")
    lazy = crew(world, lambda c, e: rust)
    lazy[3].search = lambda *_: iter(())
    world.breakers[1]["url"] = "http://127.0.0.1:9"
    batch = desk.post(world.view(world.customer), world.board, [crc], FEE, ttl=20, window=90, audit=60)
    did = live(lazy, lambda: world.view().batch(batch).closed == 1)
    votes = [v for v in world.board.get(f"{batch}/0/votes") if v["stage"] == "coverage"]
    assert world.view().batch(batch).covered == 1 and votes[0]["args"]["payees"] == [world.b1.address], did


def test_a_control_is_new_for_every_search_and_wrong():
    """One fixed control could be recognised without any search."""
    (crc, rust), c = source("redis_crc16"), source("redis_crc16")[0]["c"]
    examples = tuple(desk.examples_of(crc))
    a, same, b = (desk.control(c, examples, rust, seed) for seed in ("0x1|0", "0x1|0", "0x2|0"))
    assert a == same != b and rust not in (a, b) and desk.CONTROL not in (a, b)
    for wrong in (a, b):  # a small slip in the paid code, that some input shows
        assert sum(x != y for x, y in zip(rust.splitlines(), wrong.splitlines())) == 1
        assert job.run_tests(c, wrong, job.hidden_tests(c, list(examples), "x", 2000))[1]


def test_a_translator_cannot_keep_back_the_review_that_rejects_it(world):
    """The contract returns the bond of a translation that nobody reviewed, and only the translator had a reason to send a review."""
    crc, rust = source("redis_crc16")
    wrong = "#![no_std]\npub fn target(_i: &[u8], out: &mut [u8]) -> i32 { if out.len() > 1 { out[0] = 7; } 2 }\n"
    agents = crew(world, lambda c, e: wrong)
    keep = agents[0].decision
    agents[0].decision = lambda batch, idx, stage, *a: None if stage == "review" else keep(batch, idx, stage, *a)
    batch = desk.post(world.view(world.customer), world.board, [crc], FEE, ttl=20, window=30, audit=20)
    did = live(agents, lambda: world.view().bond(batch, 0).reviewed == 1)
    assert any("kept back" in d for w, d in did if w == "Validator"), did
    assert world.view().bond(batch, 0).live == 0 and world.view().read("claimable(address)", world.customer.address) == 10**16  # the bond


def test_breakers_are_paid_for_the_rest_when_the_audit_breaks_one(world, monkeypatch):
    (crc, crc_rust), (dns, dns_rust) = source("redis_crc16"), source("dns_parse")
    monkeypatch.setattr(desk.rnd, "audit", lambda entries, tasks, salt, corpus=(): {"x": ("00", 64)} if tasks["t"].c_src == crc["c"] else {})
    batch = desk.post(world.view(world.customer), world.board, [crc, dns], FEE, ttl=20, window=60, audit=80)
    rust = {crc["c"]: crc_rust, dns["c"]: dns_rust}
    did = live(crew(world, lambda c, e: rust[c]), lambda: world.view().batch(batch).closed == 3)
    assert world.view().bond(batch, 0).live == 2 and world.view().batch(batch).covered == 2, did


def test_nonsense_from_a_breaker_or_a_validator_stops_nobody(world):
    """Breaker 2 signs an answer that makes no sense. Validator 1 publishes votes with made-up evidence before anyone has searched, one
    of them a copy of what an honest vote would say. The job settles all the same, and the honest breaker is paid."""
    crc, rust = source("redis_crc16")
    liar = protocol.serve(0, world.hotkeys["B2"], {"/break": lambda caller, req: {"witnesses": [{"x": []}, {"target": []}], "payee": world.b2.address}},
                          lambda hk: True, host="127.0.0.1")
    threading.Thread(target=liar.serve_forever, daemon=True).start()
    world.breakers[1]["url"] = f"http://127.0.0.1:{liar.server_address[1]}"
    batch = desk.post(world.view(world.customer), world.board, [crc], FEE, ttl=20, window=60, audit=60)
    bad = desk.Validator(world.view(world.v2), world.board, lambda: world.breakers, None)
    for stage, args in (("coverage", dict(mask=1, evidence="00" * 32, payees=[world.b2.address])), ("kill", dict(item=0, breaker=world.b2.address, witness="00", cap=4)),
                        ("coverage", dict(mask=1, evidence="ff" * 32, payees=[world.b1.address]))):
        assert bad.vote(batch, 0, stage, args, {"made": "up"}, [])
    try:
        did = live(crew(world, lambda c, e: rust), lambda: world.view().batch(batch).closed == 1)
    finally:
        liar.shutdown()
    paid = [v["args"]["payees"] for v in world.board.get(f"{batch}/0/votes") if v["stage"] == "coverage" and v["proof"] != {"made": "up"}]
    assert world.view().batch(batch).covered == 1 and len(paid) >= 2 and all(p == [world.b1.address] for p in paid), did


def test_the_board_keeps_only_what_the_chain_or_a_validator_vouches_for(world):
    crc, rust = source("redis_crc16")
    world.pace.seconds = 5
    batch = desk.post(world.view(world.customer), desk.Board(world.folder / "elsewhere", world.view()), [crc], FEE, ttl=50)
    other = {"c": crc["c"] + " ", "examples": crc["examples"]}
    action = desk.v5.review_action(b"\1" * 32, b"\2" * 32, 1, [b"\3" * 32]).hex()
    args = dict(c_root="01" * 32, rust_root="02" * 32, mask=1, modules=["03" * 32])

    def signed(account, signer=None, stage="review", args=args, action=action):
        from eth_account.messages import encode_typed_data
        message = desk.ballot(world.view(), batch, 0, action, world.v1.address)
        return dict(stage=stage, args=args, action=action, signer=(signer or account).address,
                    signature=bytes(account.sign_message(encode_typed_data(full_message=message)).signature).hex(), proof=None)
    vote = lambda a: f"{batch}/0/votes/{action}/{a.address.lower()}"  # noqa: E731
    for name, doc in ((f"{batch}/job", {"items": [other]}), (f"{batch}/job", {"items": [crc, crc]}), (f"{batch}/job", {"items": [{**crc, "x": 1}]}),
                      (f"{batch}/0/rust", {"sources": [rust]}), (f"{batch + 1}/job", {"items": [crc]}), ("../../etc/passwd", {}), (f"{batch}/job/../job", {}),
                      (vote(world.b1), signed(world.b1)), (vote(world.v1), signed(world.b1, world.v1)),
                      (vote(world.v1), signed(world.v1, args={**args, "mask": 1, "modules": ["04" * 32]})), (vote(world.v2), signed(world.v1))):
        with pytest.raises((desk.Refused, KeyError)):
            world.board.put(name, doc)
    assert world.board.get(f"{batch}/job") is None
    world.board.put(f"{batch}/job", {"items": [crc]})
    world.board.put(vote(world.v1), signed(world.v1))
    assert world.board.get(f"{batch}/job")["items"] == [crc] and len(world.board.get(f"{batch}/0/votes")) == 1
    with pytest.raises(desk.Refused, match="undefined"):
        desk.post(world.view(world.customer), world.board, [{"c": "int32_t target(const uint8_t *in, uint32_t n, uint8_t *o, uint32_t c) { int32_t x = 0x7fffffff; return x + 1 + (int32_t)n; }",
                                                             "examples": [["00", 4]]}], FEE)


def test_the_public_board_rations_writes_and_never_leaves_its_folder(tmp_path):
    import urllib.error
    import urllib.request
    from neurons.dashboard import Log, OpenBoard, _HardenedDashboardServer, handler

    class Picky(desk.Board):
        def put(self, name, doc):
            self.path(name)
            desk.require(doc == {"fine": 1}, "not on chain")
            self.path(name).parent.mkdir(exist_ok=True)
            self.path(name).write_text(json.dumps(doc))
    board = OpenBoard(Picky(tmp_path / "board", None))
    srv = _HardenedDashboardServer(("127.0.0.1", 0), handler(Log(tmp_path), ROOT / "dashboard/index.html", board=board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/board/"
    remote = desk.RemoteBoard(url)
    try:
        assert remote.get("0/job") is None
        remote.put("0/job", {"fine": 1})
        assert remote.get("0/job") == {"fine": 1}
        for name, doc in (("0/job2", {"fine": 1}), ("..%2f..%2fx", {"fine": 1}), ("1/job", {"fine": 2})):
            with pytest.raises(desk.Refused):
                remote.put(name, doc)
        with pytest.raises(urllib.error.HTTPError) as e:
            remote.get("../state")
        assert e.value.code == 404
        with pytest.raises(desk.Refused, match="400"):  # too large is refused before it is read
            try:
                urllib.request.urlopen(urllib.request.Request(url + "2/job", data=b"x", method="PUT", headers={"Content-Length": str(desk.MAX_DOC + 1)}), timeout=5)
            except urllib.error.HTTPError as big:
                raise desk.Refused(str(big.code)) from None
        def put(name, visitor):
            urllib.request.urlopen(urllib.request.Request(url + name, data=b'{"fine": 1}', method="PUT", headers={"X-Forwarded-For": visitor}), timeout=5).close()
        board.recent = [(time.time(), "192.0.2.1")] * board.EACH            # one visitor has used up its ration
        with pytest.raises(urllib.error.HTTPError, match="429"):
            put("3/job", "198.51.100.7, 192.0.2.1")
        put("3/job", "192.0.2.2")                                            # and nobody else's
        board.recent = [(time.time(), str(i)) for i in range(board.ALL)]
        with pytest.raises(desk.Refused, match="too many writes"):
            remote.put("4/job", {"fine": 1})
    finally:
        srv.shutdown()
    assert sorted(p.name for p in (tmp_path / "board").iterdir()) == ["0-job.json", "3-job.json"]


def test_who_a_visitor_is():
    from neurons.dashboard import visitor
    assert visitor("127.0.0.1", "203.0.113.9") == "203.0.113.9"              # our own web server says so
    assert visitor("203.0.113.9", "192.0.2.1") == "203.0.113.9"              # a stranger who connects directly cannot
    assert visitor("127.0.0.1", "2001:db8::1") == visitor("127.0.0.1", "2001:db8::2")  # one network, one ration
    assert visitor("127.0.0.1", "nonsense") == "unknown"


def test_a_refused_request_waits_and_asks_again(monkeypatch):
    """The public endpoint of the chain answers 429 to those who ask too often. Other errors are passed on at once."""
    import io
    from urllib.error import HTTPError
    from quench import anchor
    answers, waits = [429, 429, None], []
    monkeypatch.setattr(anchor.time, "sleep", waits.append)

    def urlopen(req, timeout):
        code = answers.pop(0)
        if code:
            raise HTTPError(req.full_url, code, "no", {}, None)
        return io.BytesIO(b'{"result": "0x10"}')
    monkeypatch.setattr(anchor.urllib.request, "urlopen", urlopen)
    assert anchor._rpc("eth_blockNumber", []) == "0x10" and len(waits) == 2 and waits[1] > waits[0]
    answers[:] = [500]
    with pytest.raises(HTTPError):
        anchor._rpc("eth_blockNumber", [])


def test_the_evidence_of_the_first_testnet_job_is_complete():
    """docs/jobs/desk: what `check 1 --board docs/jobs/desk` needs besides the chain."""
    folder = ROOT / "docs/jobs/desk"
    item = json.loads((folder / "1-job.json").read_text())["items"][0]
    [rust] = json.loads((folder / "1-0-rust.json").read_text())["sources"]
    assert item["c"] == (ROOT / "examples/cjson/escape/job.c").read_text()
    assert job.run_tests(item["c"], rust, job.hidden_tests(item["c"], desk.examples_of(item), "any other seed"))[1] is None
    votes = [json.loads(f.read_text()) for f in folder.glob("1-0-votes-*.json")]
    assert sorted(v["stage"] for v in votes) == ["coverage"] * 5 + ["review"] * 2 and len({v["signer"] for v in votes}) == 2
    assert len({v["proof"]["block"] for v in votes if v["proof"]}) == desk.PASSES
