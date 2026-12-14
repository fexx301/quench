"""Exercise a v4 job on a temporary Anvil chain with disposable accounts only."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

from eth_abi import encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import anchor, build, judge, v4_jobs as jobs
from quench.v4_flow import Flow
from quench.v4_jobs import data, require

LOCAL_CHAIN = 31337


@contextmanager
def anvil():
    subprocess.run(["forge", "build", "--offline"], cwd=ROOT/"contracts", check=True, stdout=sys.stderr)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(["anvil", "--host", "127.0.0.1", "--port", str(port),
                             "--chain-id", str(LOCAL_CHAIN), "--silent"], stdout=subprocess.DEVNULL)

    def rpc(method, params):
        require(proc.poll() is None, "local Anvil stopped")
        return anchor._rpc(method, params, url)

    try:
        for _ in range(100):
            try:
                require(int(rpc("eth_chainId", []), 16) == LOCAL_CHAIN, "wrong local chain")
                break
            except OSError:
                time.sleep(.05)
        else:
            raise TimeoutError("Anvil unavailable")
        rpc.url = url
        yield rpc
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def artifact(src, name, field):
    return json.loads((ROOT/"contracts/out"/src/f"{name}.json").read_text())[field]["object"]


class LocalChain:
    def __init__(self, rpc):
        self.rpc = rpc
        self.accounts = {}
        self.owner = rpc("eth_accounts", [])[0]
        for addr, name in ((jobs.META,"MockMetagraph"), (jobs.LOOKUP,"MockUidLookup"),
                           (f"0x{0x805:040x}","MockStaking")):
            rpc("anvil_setCode", [addr, artifact("QuenchEscrow.t.sol", name, "deployedBytecode")])
        creation = artifact("QuenchEscrowV4.sol", "QuenchEscrowV4", "bytecode")
        args = encode(["uint16","uint256","bytes32","uint8"], [jobs.NETUID,jobs.BOND,bytes(32),2])
        self.escrow = to_checksum_address(self.setup_tx(None, creation + args.hex())["contractAddress"])
        # Reserve job zero so a hardcoded trial ID always fails.
        self.setup_tx(self.escrow, data("postJobWithAudit(bytes32,uint32,uint32,uint64)", bytes([1])*32, 1, 1, 1), 1)

    def setup_tx(self, addr, payload, value=0):
        tx = {"from": self.owner, "data": payload, "value": hex(value), "gas": hex(8000000)}
        if addr:
            tx["to"] = addr
        receipt = self.receipt(self.rpc("eth_sendTransaction", [tx]))
        require(receipt["status"] == "0x1", "fixture transaction failed")
        return receipt

    def add_account(self, uid=None, role=None):
        account = Account.create()
        self.accounts[account.address] = account
        return self.register(account.address, uid, role)

    def register(self, addr, uid, role):
        self.rpc("anvil_setBalance", [addr, hex(10**19)])
        if uid is None:
            return addr
        self.setup_tx(jobs.LOOKUP, data("set(address,uint16)", addr, uid))
        self.setup_tx(jobs.META, data("set(uint16,bool)", uid, True))
        if role:
            self.setup_tx(jobs.META, data("setMiner(uint16,uint8,bool,bytes32)", uid, role, False,
                                          uid.to_bytes(32, "big")))
        return dict(uid=uid, address=addr)

    def prepare(self, intent):
        sender = intent["sender"]
        require(intent["escrow"] == self.escrow, "wrong rehearsal address")
        tx = {"to": self.escrow, "value": intent["value"], "data": intent["data"]}
        gas = int(self.rpc("eth_estimateGas", [dict(tx, **{"from":sender, "value":hex(tx["value"])})]), 16)
        gas = gas * 12 // 10
        price = int(self.rpc("eth_gasPrice", []), 16)
        nonce = int(self.rpc("eth_getTransactionCount", [sender, "pending"]), 16)
        signed = self.accounts[sender].sign_transaction(dict(tx, nonce=nonce, gas=gas,
                                                             gasPrice=price, chainId=LOCAL_CHAIN))
        return SimpleNamespace(tx="0x"+bytes(signed.hash).hex(), gas=gas, price=price,
                               raw="0x"+bytes(signed.raw_transaction).hex())

    def broadcast(self, signed):
        require(self.rpc("eth_sendRawTransaction", [signed.raw]) == signed.tx, "unexpected transaction hash")

    def receipt(self, tx):
        for _ in range(100):
            rec = self.rpc("eth_getTransactionReceipt", [tx])
            if rec:
                return rec
            time.sleep(.05)
        raise TimeoutError(tx)

    def height(self):
        return int(self.rpc("eth_blockNumber", []), 16)

    def block_hash(self, n):
        return self.rpc("eth_getBlockByNumber", [hex(n), False])["hash"]

    def wait_until(self, n):
        delta = n - self.height()
        if delta > 0:
            self.rpc("anvil_mine", [hex(delta)])

    def credit(self, addr):
        return int(self.rpc("eth_call", [{"to":self.escrow, "data":data("claimable(address)", addr)}, "latest"]), 16)


def prepare(chain, source, examples, candidates, breakers):
    require(1 <= len(candidates) < 16 and 1 <= breakers <= 32, "need 1–15 candidates and 1–32 breakers")
    roster = dict(customer=chain.add_account(),
                  translators=[chain.add_account(i+1, 1) for i in range(len(candidates))],
                  breakers=[chain.add_account(101+i, 2) for i in range(breakers)],
                  validators=[chain.add_account(201), chain.add_account(202)])
    p = jobs.plan(source, examples, roster, gas_per_tx=2000000, gas_price=10**10,
                  ttl=60, window=80, audit=80)
    p.update(chain_id=LOCAL_CHAIN, escrow=chain.escrow, kind="local-rehearsal")
    runtime = chain.rpc("eth_getCode", [chain.escrow, "latest"])
    check = jobs._inspect(p, chain.rpc, keccak(hexstr=runtime).hex())
    require(check["ready"], check["issues"])
    return p, dict(enumerate(candidates, 1))


def finish(flow, control=None):
    targets = flow.review()
    # Report the original dispatch after later phases have closed the windows.
    if "dispatch" not in flow.state:
        flow.state["dispatch"] = flow.transport.height()
        flow.journal.save()
    assigned = flow.assignments(flow.state["dispatch"])
    if control and targets:
        c, negative = build.compile_c(flow.c), build.compile_rust(control)
        hit = next(((d, cap) for d, cap in flow.examples
                    if judge.check_witness(c, negative, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT), None)
        require(hit is not None, "control must disagree with C on an example")
        rounds = flow.state.get("control_rounds")
        if rounds is None:
            rounds = []
            # Simulate one winning example per breaker in a distinct block.
            for uid in assigned:
                flow.transport.wait_until(flow.transport.height()+1)
                rounds.append(dict(uid=uid, block=flow.transport.height(), canary=control,
                                   hex=hit[0].hex(), cap=hit[1]))
            flow.state["control_rounds"] = rounds
            flow.journal.save()
        require(all(row["canary"] == control for row in rounds), "rehearsal control changed")
    flow.audit()
    if control and targets:
        survivors = [k for k, t in targets.items() if "kill" not in t]
        if survivors:
            flow.coverage_vote(survivors[0], rounds)
    flow.close()
    payouts = flow.withdraw()
    return dict(local_only=True, job=flow.state["job"], decisions=flow.state["decisions"],
                targets_per_breaker={k:len(v) for k,v in assigned.items()},
                transactions=len(flow.state["transactions"]), withdrawals_wei=payouts,
                staked_wei=flow.state["staked_wei"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("c", type=Path)
    parser.add_argument("examples", type=Path)
    parser.add_argument("--candidate", type=Path, action="append", required=True)
    parser.add_argument("--breakers", type=int, default=2)
    parser.add_argument("--signed", action="store_true", help="use signed loopback peers and two isolated validators")
    parser.add_argument("--control", type=Path, help="optional deliberately incorrect Rust to rehearse coverage")
    args = parser.parse_args()
    source, examples = args.c.read_text(), args.examples.read_text()
    candidates = [file.read_text() for file in args.candidate]
    with anvil() as rpc, tempfile.TemporaryDirectory() as folder:
        if args.signed:
            from scripts.v4_signed import rehearse
            result = rehearse(rpc, Path(folder), source, examples, candidates, args.breakers,
                              args.control.read_text() if args.control else None)
            print(json.dumps(result, indent=2))
            return
        chain = LocalChain(rpc)
        p, subs = prepare(chain, source, examples, candidates, args.breakers)
        flow = Flow(p, Path(folder)/"journal.json", chain, source, examples, subs)
        flow.post()
        flow.bond_and_disclose()
        print(json.dumps(finish(flow, args.control.read_text() if args.control else None), indent=2))


if __name__ == "__main__":
    main()
