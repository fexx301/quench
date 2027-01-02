"""Miners that ask a relay for work instead of listening on an open port, offline (no chain)."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from quench import protocol, relay


@pytest.fixture
def net(monkeypatch):
    """A relay, and one miner behind it."""
    from bittensor_core import Keypair
    monkeypatch.setattr(relay, "HOLD_S", 1)
    kp = {n: Keypair.create_from_uri(f"//{n}") for n in ("Relay", "Validator", "Miner", "Other", "Stranger")}
    made, real = [], relay.Relay
    monkeypatch.setattr(relay, "Relay", lambda *a: made.append(real(*a)) or made[-1])
    srv = relay.serve(0, kp["Relay"], lambda hk: hk in (kp["Miner"].ss58_address, kp["Other"].ss58_address), lambda hk: hk == kp["Validator"].ss58_address, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url, ran = f"http://127.0.0.1:{srv.server_address[1]}", []

    def slow(caller, req):
        ran.append(req["k"])
        time.sleep(.6)
        return {"k": req["k"]}

    def broken(caller, req):
        raise RuntimeError("not today")
    routes = {"/echo": lambda caller, req: {"caller": caller, "text": req["text"]}, "/slow": slow, "/broken": broken}
    threading.Thread(target=relay.attach, args=(url, kp["Miner"], routes, lambda hk: hk == kp["Validator"].ss58_address), kwargs={"log": lambda m: None}, daemon=True).start()
    until = time.time() + 10
    while kp["Miner"].ss58_address not in made[0].seen and time.time() < until:
        time.sleep(.02)

    def ask(path, payload, who="Validator", miner="Miner", timeout=10):
        return protocol.call(url, path, payload, kp[who], kp[miner].ss58_address, timeout=timeout)
    yield ask, kp, url, made[0], ran
    srv.shutdown()


def test_a_validator_reaches_a_miner_that_has_no_open_port(net):
    ask, kp, *_ = net
    text = 'a "quoted" é\n' * 1000
    assert ask("/echo", {"text": text}) == {"caller": kp["Validator"].ss58_address, "text": text}  # signed by the miner, or call() would refuse it


def test_several_requests_at_once_are_answered_side_by_side(net):
    began = time.time()
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda k: net[0]("/slow", {"k": k})["k"], range(4))) == [0, 1, 2, 3]
    assert time.time() - began < 2


def test_only_validators_are_passed_on_and_only_registered_miners_may_ask(net):
    ask, kp, url, *_ = net
    with pytest.raises(ValueError, match="403"):
        ask("/echo", {"text": ""}, who="Stranger")
    with pytest.raises(ValueError, match="403"):
        protocol.call(url, "/relay/next", {}, kp["Stranger"], None)
    began = time.time()
    with pytest.raises(ValueError, match="503"):  # registered, but away
        ask("/echo", {"text": ""}, miner="Other")
    assert time.time() - began < 2


def test_nobody_else_can_answer_for_a_miner(net):
    ask, kp, url, r, _ = net
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(ask, "/slow", {"k": 7})
        while not r.open:
            time.sleep(.01)
        forged = {"id": next(iter(r.open)), "status": 200, "headers": {}, "body": '{"k": 8}'}
        with pytest.raises(ValueError, match="401"):
            protocol.call(url, "/relay/answer", forged, kp["Other"], None)
        assert waiting.result() == {"k": 7}


def test_a_request_goes_when_its_validator_does(net):
    ask, _, _, r, ran = net
    with pytest.raises((TimeoutError, ValueError), match="no (whole )?answer"):
        ask("/slow", {"k": 1}, timeout=.2)
    with pytest.raises(ValueError, match="502"):  # a route that fails is an answer too
        ask("/broken", {})
    until = time.time() + 5
    while r.open and time.time() < until:
        time.sleep(.05)
    assert not r.open and ran == [1]


def test_one_miner_cannot_take_every_connection(net):
    _, kp, url, r, _ = net
    with ThreadPoolExecutor(relay.WAITING + 4) as pool:
        asked = [pool.submit(protocol.call, url, "/relay/next", {}, kp["Other"], None) for _ in range(relay.WAITING + 4)]
        refused = sum(isinstance(a.exception(), ValueError) for a in asked)
    assert refused == 4 and r.asking[kp["Other"].ss58_address] == 0


def test_a_relay_cannot_send_a_miner_to_another_address(net):
    from types import SimpleNamespace
    from urllib.parse import urlsplit
    here = SimpleNamespace(server_address=("127.0.0.1", 8091))
    assert relay._here(here, "/break") == "http://127.0.0.1:8091/break"
    for path in ("@example.org/x", ":1@example.org/x", "//example.org/x", ".example.org/x"):
        assert urlsplit(relay._here(here, path)).netloc == "127.0.0.1:8091"


def test_nothing_is_lost_when_the_line_drops(net, monkeypatch):
    """A request lost on the way to the miner, and an answer lost on the way back, both cost a laptop on a mobile network its pay."""
    ask, _, _, r, ran = net
    monkeypatch.setattr(relay, "AGAIN_S", .5)
    call, dropped = protocol.call, []

    def shaky(url, path, payload, *a, **k):
        if path == "/relay/answer" and dropped.count(path) < 2:
            dropped.append(path)
            raise ValueError("no answer: ConnectionResetError")
        got = call(url, path, payload, *a, **k)
        if path == "/relay/next" and got and path not in dropped:
            dropped.append(path)
            raise ValueError("no answer: ConnectionResetError")
        return got
    monkeypatch.setattr(relay.protocol, "call", shaky)
    time.sleep(relay.HOLD_S + .5)  # until every question goes over the shaky line
    assert call(net[2], "/slow", {"k": 5}, net[1]["Validator"], net[1]["Miner"].ss58_address, timeout=15) == {"k": 5}
    assert sorted(dropped) == ["/relay/answer", "/relay/answer", "/relay/next"] and ran == [5]  # done once, whatever got lost
