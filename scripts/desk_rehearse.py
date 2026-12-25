"""A paid job from post to payout with every role in its own process, on a disposable local chain.

  python scripts/desk_rehearse.py [--functions 1] [--wrong]

No process knows another. They share the chain and the public board, over HTTP, and nothing else. --wrong lets the translator
hide a bug that the tests miss. Prints what each role did, then the gas it cost, by role and by step, and how often each asked
the chain. A block takes a quarter of a second here, and the roles sleep in blocks, so that count is about what a testnet job asks.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import socket
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from quench import anchor, desk, protocol  # noqa: E402
from prove_jobs import paid  # noqa: E402

FEE = 3 * 10**15
JOBS = ("redis_crc16", "dns_parse", "ns_parse", "dn_comp-q2")
NAMES = ("customer", "translator", "breaker", "breaker2", "validator", "validator_b")


def key(i: int):
    from eth_account import Account
    Account.enable_unaudited_hdwallet_features()
    return Account.from_mnemonic("test test test test test test test test test test test junk", account_path=f"m/44'/60'/0'/0/{i}")


def hotkey(name: str):
    from bittensor_core import Keypair
    return Keypair.create_from_uri(f"//Rehearsal{name}")


def role(name: str, rpc_url: str, escrow: str, board_url: str, ports: dict, wrong: bool, folder: str, asked):
    """One operator's machine."""
    def rpc(method, params):
        asked[NAMES.index(name)] += 1
        return anchor._rpc(method, params, rpc_url)
    started = time.time()
    log = lambda m: print(f"{time.time() - started:6.1f} s  {name:<11} {m}", flush=True)  # noqa: E731
    chain = desk.Escrow(rpc, escrow, key(NAMES.index(name)))
    board = desk.RemoteBoard(board_url)
    if name == "translator":
        known = {c: rust for c, rust, _ in map(paid, JOBS)}

        def translate(c, examples):
            rust = known[c]
            if wrong:
                at = rust.index("{", rust.index("pub fn target")) + 1
                arg = rust[rust.index("pub fn target"):].split("(")[1].split(":")[0].strip()
                rust = rust[:at] + f" if {arg}.len() == 3 && {arg}[1] == 0x5b && {arg}[2] == 0xc7 {{ return 1; }}" + rust[at:]
            return rust
        agent = desk.Translator(chain, board, translate, Path(folder), log=log)
    elif name.startswith("breaker"):
        from neurons import miner
        srv = protocol.serve(ports[name], hotkey(name), miner.breaker_routes(1, name, payee=chain.me), lambda hk: hk == hotkey("validator").ss58_address
                             or hk == hotkey("validator_b").ss58_address, host="127.0.0.1")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        agent = desk.Breaker(chain, board, log=log)
    else:
        breakers = [dict(uid=uid, hotkey=hotkey(b).ss58_address, url=f"http://127.0.0.1:{ports[b]}") for uid, b in ((2, "breaker"), (3, "breaker2"))]
        agent = desk.Validator(chain, board, lambda: breakers, hotkey(name), turn=int(name == "validator_b"), budget_s=6, log=log)
    desk.run(agent, block=.25)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--functions", type=int, default=1, choices=range(1, len(JOBS) + 1))
    ap.add_argument("--wrong", action="store_true")
    a = ap.parse_args()
    from neurons.dashboard import Log, OpenBoard, _HardenedDashboardServer, handler
    from settlement_gas import Bench
    from v4_rehearse import anvil
    with anvil() as rpc, tempfile.TemporaryDirectory() as folder:
        bench = Bench(rpc, 51, stake_key=(1).to_bytes(32, "big"), floor_rao=10**6)
        stop = threading.Event()

        def tick():
            while not stop.wait(.25):
                rpc("anvil_mine", ["0x1"])
        threading.Thread(target=tick, daemon=True).start()
        read = desk.Escrow(rpc, bench.escrow)
        web = _HardenedDashboardServer(("127.0.0.1", 0), handler(Log(Path(folder) / "rounds"), ROOT / "dashboard/index.html",
                                                                 board=OpenBoard(desk.Board(Path(folder) / "board", read))))
        threading.Thread(target=web.serve_forever, daemon=True).start()
        board_url = f"http://127.0.0.1:{web.server_address[1]}/board"
        ports = {b: free_port() for b in ("breaker", "breaker2")}
        ctx = multiprocessing.get_context("spawn")
        asked = ctx.Array("i", len(NAMES))
        procs = [ctx.Process(target=role, args=(n, rpc.url, bench.escrow, board_url, ports, a.wrong, folder, asked), daemon=True) for n in NAMES[1:]]
        for p in procs:
            p.start()
        try:
            time.sleep(4)
            items = [{"c": c, "examples": [[d.hex(), cap] for d, cap in ex[:60]]} for c, _, ex in map(paid, JOBS[:a.functions])]
            first = read.height()
            customer = desk.Escrow(rpc, bench.escrow, key(0))
            batch = desk.post(customer, desk.RemoteBoard(board_url), items, FEE, ttl=30, window=80, audit=80)
            print(f"        customer    posted batch {batch}: {a.functions} function(s) at {FEE / 1e18:g} TAO each. Nobody drives it from here", flush=True)
            everyone = [key(i).address for i in range(1, 4)]
            end = time.time() + 240
            while time.time() < end:
                b = read.batch(batch)
                small = 10 * desk.WITHDRAW_GAS * int(rpc("eth_gasPrice", []), 16)  # what stays on account until it is worth withdrawing
                if b.closed == b.mask and all(read.read("claimable(address)", who) < small for who in everyone):
                    break
                time.sleep(1)
            else:
                raise SystemExit("it did not finish")
        finally:
            for p in procs:
                p.terminate()
            stop.set()
        who = {key(i).address.lower(): n for i, n in enumerate(NAMES)}
        gas, kinds = Counter(), Counter()
        for n in range(first, read.height() + 1):
            for tx in rpc("eth_getBlockByNumber", [hex(n), True])["transactions"]:
                used = int(rpc("eth_getTransactionReceipt", [tx["hash"]])["gasUsed"], 16)
                gas[who[tx["from"].lower()]] += used
                kinds[tx["input"][:10]] += used
        names = {desk.v5.encode_call(s)[:10]: s.split("(")[0] for s in ("withdraw()",)}
        for s in ("postBatch(bytes32,uint8,uint32,uint32,uint32)", "bond(uint256,bytes32)", "disclose(uint256,uint8,bytes32,bytes32)", "close(uint256,uint32)",
                  f"review(uint256,uint8,uint32,bytes32[],{desk.v5.VOTE_ABI})", f"kill(uint256,uint8,uint8,address,bytes,uint32,{desk.v5.VOTE_ABI})",
                  f"attestCoverage(uint256,uint8,uint32,bytes32,address[],{desk.v5.VOTE_ABI})"):
            names["0x" + desk.keccak(text=s)[:4].hex()] = s.split("(")[0]
        live = read.bond(batch, 0).live
        print(json.dumps(dict(functions=a.functions, survived=live.bit_count(), gas_by_role=dict(gas), gas_by_step={names.get(k, k): v for k, v in kinds.items()},
                              total=sum(gas.values()), per_function=sum(gas.values()) // a.functions, chain_requests=dict(zip(NAMES[1:], asked[1:]))), indent=1))


if __name__ == "__main__":
    main()
