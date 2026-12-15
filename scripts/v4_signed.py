"""Isolated signers and signed miner fixtures for the local v4 rehearsal."""
from contextlib import ExitStack
import json
import multiprocessing
import secrets
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from bittensor_core import Keypair
from eth_account import Account
from eth_utils import keccak

from neurons.miner import translator_routes
from quench import anchor, build, judge, observer, protocol, v4_mailbox as mailbox, v4_votes as votes
from quench.v4_flow import Flow
from quench.v4_jobs import META, data, require
from scripts.v4_rehearse import LOCAL_CHAIN, LocalChain, prepare


def _worker(conn, url, folder):
    """Generate an ephemeral signing account inside this subprocess only."""
    require(url.startswith("http://127.0.0.1:"), "loopback only")
    rpc = lambda method, args: anchor._rpc(method, args, url)
    require(int(rpc("eth_chainId", []), 16) == LOCAL_CHAIN, "local rehearsal only")
    # Only temporary local fixtures. The parent never receives signing keys.
    keyfile = folder/"local.key"
    if keyfile.exists():
        account = Account.from_key(keyfile.read_bytes())
    else:
        account = Account.create()
        with keyfile.open("xb") as f:
            keyfile.chmod(0o600)
            f.write(bytes(account.key))
    serve_ballots(conn, rpc, account, folder, LOCAL_CHAIN)


def serve_ballots(conn, rpc, account, folder, chain_id):
    conn.send(account.address)
    config = conn.recv()
    if config is None:
        return
    reviewer = votes.Reviewer(rpc, **config)
    plan = reviewer.p
    require(plan["chain_id"] == chain_id and account.address in reviewer.roles["validator"].values(),
            "wrong signer configuration")
    ledger = folder/"history.json"
    if ledger.exists():
        history = json.loads(ledger.read_text())
        require(history["config"] == config, "changed validator approvals")
    else:
        history = dict(config=config, signed={})
        observer.atomic(ledger, history)
    signed = history["signed"]
    conn.send("ready")
    while True:
        request = conn.recv()
        if request is None:
            return
        try:
            # Never sign driver-supplied calldata, destination, value or nonce.
            payload, slot = reviewer.validate(request, account.address)
            if slot in signed:
                require(signed[slot]["data"] == payload, "conflicting vote")
            else:
                tx = {"to":reviewer.escrow, "data":payload, "value":0}
                gas = int(rpc("eth_estimateGas", [dict(tx, **{"from":account.address,"value":"0x0"})]), 16)*12//10
                price = int(rpc("eth_gasPrice", []), 16)
                require(gas <= plan["max_gas_per_tx"] and price <= plan["max_gas_price_wei"], "gas cap exceeded")
                member = next(m for m in plan["participants"] if m["address"] == account.address)
                reserved = sum(v["gas"] * v["price"] for v in signed.values())
                require(len(signed) < member["max_calls"] and reserved + gas * price <= member["gas_cap_wei"],
                        "validator's cumulative gas reserve exhausted")
                nonce = int(rpc("eth_getTransactionCount", [account.address,"pending"]), 16)
                sig = account.sign_transaction(dict(tx, nonce=nonce, chainId=chain_id, gas=gas, gasPrice=price))
                signed[slot] = dict(data=payload, gas=gas, price=price, tx="0x"+bytes(sig.hash).hex(),
                                    raw="0x"+bytes(sig.raw_transaction).hex())
            observer.atomic(ledger, history)
            conn.send(signed[slot])
        except Exception as exc:
            conn.send({"error":f"{type(exc).__name__}: {exc}"})


class Signer:
    def __init__(self, url):
        self.url = url
        self.directory = TemporaryDirectory()
        self.start()

    def start(self):
        ctx = multiprocessing.get_context("spawn")
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=_worker, args=(child,self.url,Path(self.directory.name)))
        self.proc.start()
        child.close()
        self.address = self.receive()

    def receive(self):
        require(self.conn.poll(45), "validator timed out")
        return self.conn.recv()

    def send(self, message):
        self.conn.send(message)
        return self.receive()

    def configure(self, config):
        self.config = config
        require(self.send(config) == "ready", "signer initialization failed")

    def restart(self):
        address = self.address
        self.stop()
        self.start()
        require(self.address == address, "signer identity changed")
        self.configure(self.config)

    def close(self):
        self.stop()
        self.directory.cleanup()

    def stop(self):
        if self.proc.is_alive():
            self.conn.send(None)
            self.proc.join(5)
        if self.proc.is_alive():
            self.proc.terminate()
            self.proc.join()
        self.conn.close()


class SeparateChain(LocalChain):
    def __init__(self, rpc, stack):
        self.stack = stack
        self.signers = {}
        self.miners = {}
        super().__init__(rpc)

    def add_account(self, uid=None, role=None):
        if uid is None:
            return super().add_account()
        if role is None:
            signer = Signer(self.rpc.url)
            self.stack.callback(signer.close)
            self.signers[signer.address] = signer
            return self.register(signer.address, uid, None)
        member = super().add_account(uid, role)
        key = Keypair.create_from_uri("//Local" + secrets.token_hex(16))
        self.miners[uid] = key
        self.setup_tx(META, data("setMiner(uint16,uint8,bool,bytes32)", uid, role, False, bytes(key.public_key)))
        return member

    def prepare(self, intent):
        addr = intent["sender"]
        if addr not in self.signers:
            return super().prepare(intent)
        require(intent["value"] == 0 and intent["escrow"] == self.escrow, "unexpected voter intent")
        answer = self.signers[addr].send(self.proposal)
        require("error" not in answer, answer.get("error", "vote refused"))
        # The same envelope check the live coordinator applies before relaying.
        mailbox.verify_reply(answer, intent, self.plan)
        return SimpleNamespace(**answer)

    def serve(self, uid, caller, routes):
        key = self.miners[uid]
        server = protocol.serve(0, key, routes, lambda who: who == caller, host="127.0.0.1")
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":.05}, daemon=True)
        thread.start()
        self.stack.callback(server.server_close)
        self.stack.callback(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", key.ss58_address


class SignedFlow(Flow):
    def vote(self, name, signature, *args, start, end):
        self.transport.proposal = votes.proposal(self, signature, args[0])
        return super().vote(name, signature, *args, start=start, end=end)


def example_breaker(_, request):
    """A deterministic loopback fixture. Only compare the submitted examples."""
    item, = request["jobs"]
    c = build.compile_c(item["c_src"])
    witnesses = []
    for target, src in item["targets"].items():
        rust = build.compile_rust(src)
        for hx, cap in item["examples"]:
            if judge.check_witness(c, rust, bytes.fromhex(hx), cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                witnesses.append(dict(target=target, hex=hx, cap=cap))
                break
    return {"witnesses": witnesses}


def rehearse(rpc, folder, source, examples, candidates, breakers, control=None, *,
             before_review=None, before_coverage=None, on_settlement=None):
    with ExitStack() as stack:
        chain = SeparateChain(rpc, stack)
        p, subs = prepare(chain, source, examples, candidates, breakers)
        chain.plan = p
        caller = Keypair.create_from_uri("//Local" + secrets.token_hex(16))
        hk = caller.ss58_address
        p["control_sha256"] = votes.sha(control) if control else None
        flow = SignedFlow(p, folder/"signed.json", chain, source, examples, None)
        flow.post()
        s = flow.state
        s.update(attempts=[], funding={}, caller_uid=201, caller=hk, c_src=source, examples=examples, control=control,
                 hotkeys={str(uid):key.ss58_address for uid,key in chain.miners.items()})
        task = votes.task_id(p, s["job"])
        runtime = keccak(hexstr=rpc("eth_getCode", [chain.escrow,"latest"])).hex()
        for signer in chain.signers.values():
            signer.configure(dict(plan=p, runtime=runtime, jid=s["job"], source=source,
                                      examples=examples, caller=hk, control=control))
        miners = {}
        for uid, src in subs.items():
            routes = translator_routes(chain.miners[uid].ss58_address, lambda task, c, rust=src: rust)
            miners[uid] = chain.serve(uid, hk, routes)
        s["proofs"] = votes.collect(task, source, caller, miners)
        flow.bind_sources({uid:votes.translation(s["proofs"][str(uid)], hk, key, task, source)
                           for uid, (_, key) in miners.items()})
        flow.bond_and_disclose()
        if before_review:
            chain.wait_until(s["deadline"] + 32)
            before_review(flow)
        targets = flow.review()
        s["responses"] = {}
        rounds = {}
        peers = {uid:chain.serve(uid, hk, {"/break":example_breaker}) for uid in flow.group["breaker"]}
        for digest, t in targets.items():
            rounds[digest] = []
            s["responses"][f"attestCoverage-{t['idx']}"] = []
        # One simulated block per breaker. All open modules can be checked in the same block.
        for uid, (url, key) in peers.items():
            chain.wait_until(chain.height()+1)
            n = chain.height()
            for digest, t in targets.items():
                if "kill" in t:
                    continue
                rust = flow.sources[t["uid"]]
                require(digest in flow.assignments(n)[uid], "closed breaker assignment")
                block = chain.block_hash(n)
                req, _ = votes.assignment(task, source, flow.examples, rust, control, block)
                transcript = {}
                protocol.call(url, "/break", req, caller, key, transcript=transcript)
                hits = votes.check_response(transcript, hk, key, task, source, flow.examples, rust, control, block)
                evidence = dict(uid=uid, block=n, transcript=transcript, returned=n, block_hash=block)
                s["attempts"].append(evidence)
                if "paid" in hits:
                    s["responses"][f"kill-{t['idx']}"] = [evidence]
                    flow.journal.save()
                    flow.witness(digest, uid, *hits["paid"])
                    continue
                if "control" in hits:
                    hx, cap = hits["control"]
                    s["responses"][f"attestCoverage-{t['idx']}"].append(evidence)
                    rounds[digest].append(dict(uid=uid, block=n, hex=hx, cap=cap, canary=control))
        flow.journal.save()
        flow.audit()
        for digest, t in targets.items():
            if "kill" not in t and rounds[digest]:
                if before_coverage:
                    before_coverage(flow, t["idx"])
                flow.coverage_vote(digest, rounds[digest])
                break
        flow.close()
        payouts = flow.withdraw()
        if on_settlement:
            receipts = {e["tx"]:chain.receipt(e["tx"]) for e in s["transactions"].values()}
            from quench.v4_replay import fee
            on_settlement(dict({k:v for k,v in s.items() if k!="nonces"}, receipts=receipts,
                               gas_wei=sum(map(fee,receipts.values())),kind="v4-job"))
        return dict(local_only=True, ownership="one local operator", job=s["job"], decisions=s["decisions"],
                    signed_translations=len(s["proofs"]), coverage_payees=s.get("payees", []),
                    signer_processes=[signer.proc.pid for signer in chain.signers.values()],
                    transactions=len(s["transactions"]), withdrawals_wei=payouts)
