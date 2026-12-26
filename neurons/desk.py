"""Run one role of the escrow jobs, or post a job. See quench/desk.py for who does what.

  python neurons/desk.py check 1          # judge a finished job again, without a key
  python neurons/desk.py post job.c examples.txt [more.c more.txt ...] --fee 0.003 --key keys.json#customer
  python neurons/desk.py translator --key keys.json#translator
  python neurons/desk.py breaker    --key keys.json#breaker
  python neurons/desk.py validator  --key keys.json#validator --wallet W --hotkey H [--turn 1]

--key is a JSON file with a private_key, or many under names, for an EVM account linked to your hotkey (the customer needs no
hotkey). Everything runs on the testnet unless --rpc says otherwise. The defaults are the public board and contract.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quench import anchor, desk, job  # noqa: E402

BOARD = "https://quenchai.duckdns.org/board"


def account(spec: str):
    from eth_account import Account
    path, _, name = spec.partition("#")
    entry = json.loads(Path(path).expanduser().read_text())
    return Account.from_key((entry[name] if name else entry)["private_key"])


def checked_translation(c_src: str, examples: list) -> str | None:
    """The miner's own translator, and only what it cannot fault itself: a bond rides on it."""
    from neurons.miner import either_translate
    rust = either_translate("escrow", c_src, examples)
    if rust is None:
        return None
    for seed in ("a", "b", "c"):
        gate, fail = job.run_tests(c_src, rust, job.hidden_tests(c_src, examples, f"self-check:{seed}"))
        if fail or gate.code != "ACCEPTED":
            return None
    return rust


def breakers_on(network: str, netuid: int):
    """Registered breakers, read again every few minutes."""
    from quench import chain
    kept = {"at": 0.0, "rows": []}

    def rows():
        if time.time() - kept["at"] > 300:
            lan = chain.lan_ip()
            kept["rows"] = [dict(uid=n["uid"], hotkey=n["hotkey"], url=f"http://{'127.0.0.1' if n['ip'] == lan else n['ip']}:{n['port']}")
                            for n in chain.neurons(chain.connect(network), netuid) if n["role"] == chain.ROLE_BREAKER and n["ip"]]
            kept["at"] = time.time()
        return kept["rows"]
    return rows


def main():
    from quench.v5_cert import POOLED
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("role", choices=["post", "translator", "breaker", "validator", "check"])
    ap.add_argument("files", nargs="*", type=Path, help="post: C and examples files in pairs. check: the number of the job")
    ap.add_argument("--key", help="FILE#NAME of the account that signs. Only `check` needs none")
    ap.add_argument("--escrow", default=POOLED.escrow)
    ap.add_argument("--board", default=BOARD, help="a web address, or a folder such as docs/jobs/desk")
    ap.add_argument("--rpc", default=anchor.RPC)
    ap.add_argument("--fee", type=float, default=0.003, help="post: TAO for each function")
    ap.add_argument("--min-fee", type=float, default=0, help="translator: ignore jobs that pay less for each function")
    ap.add_argument("--wallet", help="validator: signs its requests to breakers")
    ap.add_argument("--hotkey")
    ap.add_argument("--turn", type=int, default=0, help="validator: 0 asks the breakers first, 1 only if 0 did not")
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--state", type=Path, default=ROOT / "rounds" / "desk", help="translator: unopened bonds. Losing this loses them")
    a = ap.parse_args()
    if a.role != "check" and not a.key:
        ap.error("--key is needed for this role")
    me = account(a.key) if a.key else None
    escrow = desk.Escrow(lambda method, params: anchor._rpc(method, params, a.rpc), a.escrow, me)
    board = desk.Board(Path(a.board), escrow) if Path(a.board).is_dir() else desk.RemoteBoard(a.board)
    log = lambda m: print(time.strftime("%H:%M:%S"), a.role, m, flush=True)  # noqa: E731
    if a.role == "check":
        if len(a.files) != 1 or not str(a.files[0]).isdigit():
            ap.error("say which job, as in: check 1")
        raise SystemExit(0 if desk.recheck(escrow, board, breakers_on(a.network, a.netuid), int(str(a.files[0]))) else 1)
    if a.role == "post":
        if not a.files or len(a.files) % 2:
            ap.error("give a C file and an examples file for each function")
        items = [{"c": c.read_text(), "examples": [[d.hex(), cap] for d, cap in job.load_examples(e.read_text())]}
                 for c, e in zip(a.files[::2], a.files[1::2])]
        batch = desk.post(escrow, board, items, int(a.fee * 1e9) * 10**9)
        b = escrow.batch(batch)
        log(f"batch {batch} posted. It closes by itself about {(b.close - escrow.height()) * 12 // 60} minutes from now")
        return
    if a.role == "translator":
        os.umask(0o077)
        agent = desk.Translator(escrow, board, checked_translation, a.state, min_fee=int(a.min_fee * 1e18), log=log)
    elif a.role == "breaker":
        agent = desk.Breaker(escrow, board, log=log)
    else:
        if not (a.wallet and a.hotkey):
            ap.error("a validator needs --wallet and --hotkey")
        from quench import chain
        agent = desk.Validator(escrow, board, breakers_on(a.network, a.netuid), chain.wallet(a.wallet, a.hotkey).hotkey, turn=a.turn, log=log)
    log(f"{me.address} on {a.escrow}")
    desk.run(agent)


if __name__ == "__main__":
    main()
