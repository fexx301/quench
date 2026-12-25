"""The paid check: who may buy one, what it costs, and what comes back."""
import asyncio
import json
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import bittensor as bt
import pytest
from bittensor_core import Keypair

from neurons.dashboard import Log, _HardenedDashboardServer, handler
from quench import build, prove, service

ROOT = Path(__file__).resolve().parent.parent
C = "int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) { if (n < 2 || cap < 1) return -1; out[0] = (uint8_t)(in[0] + in[1]); return 1; }"
RUST = """#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if input.len() < 2 || out.is_empty() { return -1; }
    out[0] = input[0].wrapping_add(input[1]);
    1
}"""
US, THEM = Keypair.create_from_uri("//QuenchService"), Keypair.create_from_uri("//Customer")
ONE = service.UNIT


@pytest.fixture
def shop(tmp_path):
    """A running service. `shop.spent` is the chain: what each hotkey has spent at ours."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    spent = {}
    sold = service.Service(US, f"http://127.0.0.1:{port}", service.Accounts(tmp_path / "service.sqlite", lambda hk: spent.get(hk, 0)), 692)
    srv = _HardenedDashboardServer(("127.0.0.1", port), handler(Log(tmp_path), ROOT / "dashboard/index.html", service=sold))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    sold.spent, sold.url, sold.path = spent, f"http://127.0.0.1:{port}", tmp_path / "service.sqlite"
    yield sold
    srv.shutdown()


def post(shop, request, who=THEM, receiver=None, headers=None, sent=None):
    body = json.dumps(request).encode()
    headers = headers or bt.http_auth.sign(who, method="POST", path="/service/check", body=body, receiver_ss58=receiver or US.ss58_address)
    try:
        with urllib.request.urlopen(urllib.request.Request(shop.url + "/service/check", data=sent or body, headers=headers), timeout=90) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_bittensors_own_client_finds_it_and_buys_a_check(shop):
    shop.spent[THEM.ss58_address] = ONE // 4

    async def buy():
        found = await bt.services.load_url(shop.url + "/services.json")
        response = await found.call("checkTranslation", {"c": C, "rust": RUST}, signer=THEM)
        return found, response.json(), await found.balance(signer=THEM)
    found, report, balance = asyncio.run(buy())
    assert list(found.operations) == ["checkTranslation"] and found.operations["checkTranslation"].auth == "hotkey"
    assert report["verdict"] == "held" and report["tests"] == 400 and report["proven_bytes"] >= 8
    assert balance == {"hotkey": THEM.ss58_address, "credited_usd": "0.25", "used_usd": "0.10", "remaining_usd": "0.15"}
    # the customer can show it to others: our signature, and a proof that needs no trust in us
    assert service.signed_by(report) and not service.signed_by({**report, "verdict": "broken"}) and not service.signed_by({**report, "service": THEM.ss58_address})
    [row] = prove.check_all(build.compile_c(C), build.compile_rust(RUST), prove.unpack(report["proof"]))
    assert row["bytes"] == report["proven_bytes"]


def test_a_wrong_translation_comes_back_with_the_input_that_breaks_it(shop, tmp_path, capsys):
    from quench.__main__ import cmd_check_report
    shop.spent[THEM.ss58_address] = ONE
    code, report = post(shop, {"c": C, "rust": RUST.replace("wrapping_add(input[1])", "saturating_add(input[1])")})
    assert code == 200 and report["verdict"] == "broken" and report["proven_bytes"] == 0 and "proof" not in report
    data = bytes.fromhex(report["witness"]["hex"])
    assert data[0] + data[1] > 255
    # whoever is shown the report can check it alone, and notices other files or an altered report
    files = SimpleNamespace(report=tmp_path / "r.json", c=tmp_path / "a.c", rust=tmp_path / "a.rs")
    files.c.write_text(C), files.rust.write_text(RUST.replace("wrapping_add(input[1])", "saturating_add(input[1])"))
    files.report.write_text(json.dumps({"status": 200, "body": report}))
    assert cmd_check_report(files) == 0 and capsys.readouterr().out.count("  ok ") == 3
    files.report.write_text(json.dumps({**report, "tests": 9}))
    assert cmd_check_report(files) == 1
    files.report.write_text(json.dumps(report)), files.rust.write_text(RUST)
    assert cmd_check_report(files) == 1


def test_only_what_was_paid_for_and_nothing_for_what_we_cannot_do(shop):
    shop.work = lambda request: {"verdict": "held"} if request["rust"] != "crash" else 1 / 0
    ask = {"c": C, "rust": RUST}
    assert post(shop, ask)[0] == 402
    shop.spent[THEM.ss58_address] = ONE // 4
    assert [post(shop, ask)[0] for _ in range(3)] == [200, 200, 402]
    assert post(shop, ask)[1]["error"] == "insufficient_balance"
    shop.spent[THEM.ss58_address] = ONE // 2
    remaining = lambda: shop.balance(THEM.ss58_address)[1]["remaining_usd"]  # noqa: E731
    assert remaining() == "0.30"
    assert post(shop, {"c": C, "rust": "crash"})[0] == 500 and remaining() == "0.30"
    shop.work = service.run
    code, answer = post(shop, {"c": C, "rust": RUST.replace("    1\n", "    unsafe { 1 }\n")})
    assert code == 422 and "UNSAFE_RUST_REJECTED" in answer["detail"] and remaining() == "0.30"
    assert post(shop, {"c": "int f(", "rust": RUST})[0] == 422 and post(shop, {"c": C})[0] == 422 and remaining() == "0.30"


def test_only_the_hotkey_that_paid_can_use_it(shop):
    shop.work = lambda request: {"verdict": "held"}
    shop.spent[THEM.ss58_address] = ONE
    ask, other = {"c": C, "rust": RUST}, Keypair.create_from_uri("//Stranger")
    body = json.dumps(ask).encode()
    headers = bt.http_auth.sign(THEM, method="POST", path="/service/check", body=body, receiver_ss58=US.ss58_address)
    assert post(shop, ask, headers=headers, sent=body.replace(b"wrapping", b"wrecking"))[0] == 401   # another body
    assert post(shop, ask, headers=headers)[0] == 200
    assert post(shop, ask, headers=headers)[0] == 401                                                 # the same request again
    assert post(shop, ask, receiver=other.ss58_address)[0] == 401                                     # meant for another service
    assert post(shop, ask, headers={**headers, "X-Bittensor-Hotkey": other.ss58_address})[0] == 401   # in somebody else's name
    assert post(shop, ask, who=other)[0] == 402
    assert shop.balance(THEM.ss58_address)[1]["used_usd"] == "0.10"


def test_accounts_survive_crowds_restarts_and_a_new_start_of_the_subnet(tmp_path):
    chain = {"a": ONE}
    books = service.Accounts(tmp_path / "s.sqlite", lambda hk: chain.get(hk, 0))
    books.look("a")
    got = []
    crowd = [threading.Thread(target=lambda: got.append(books.charge("a", ONE // 5))) for _ in range(20)]
    [t.start() for t in crowd], [t.join() for t in crowd]
    assert sum(x is not None for x in got) == 5
    [books.settle(x, "done") for x in [x for x in got if x][:2]]
    again = service.Accounts(tmp_path / "s.sqlite", lambda hk: chain.get(hk, 0))      # the other three were running when we stopped
    assert again.balance("a")["remaining_usd"] == "0.60"
    chain["a"] = ONE // 2                                                            # totals start from zero after a dissolution
    again.look("a"), again.look("a")
    assert again.balance("a")["credited_usd"] == "1.50"


def test_a_busy_service_says_so_and_charges_nothing(shop):
    shop.spent[THEM.ss58_address] = ONE
    shop.busy.acquire()
    try:
        code, answer = post(shop, {"c": C, "rust": RUST})
    finally:
        shop.busy.release()
    assert code == 503 and answer["error"] == "busy" and shop.balance(THEM.ss58_address)[1]["used_usd"] == "0.00"


def test_the_same_check_on_your_own_machine(tmp_path):
    """No wallet, no key, no network: the first thing somebody with C and Rust can try."""
    def run(*a):
        r = subprocess.run([sys.executable, "-m", "quench", "check", *map(str, a)], cwd=ROOT, capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout
    add = ROOT / "examples/add.c"
    code, out = run(add, ROOT / "examples/add.rs", "--function", "add")
    assert code == 0 and out.startswith("held: No difference found. It is proven for every input of up to ")
    wrong = tmp_path / "add.rs"
    wrong.write_text((ROOT / "examples/add.rs").read_text().replace("wrapping_add", "saturating_add"))
    code, out = run(add, wrong, "--function", "add")
    assert code == 1 and out.startswith("BROKEN: they differ on input ")
    (tmp_path / "s.c").write_text("struct s { int a; }; int f(struct s *x) { return x->a; }")
    code, out = run(tmp_path / "s.c", wrong, "--function", "f")
    assert code == 2 and "quench extract" in out
