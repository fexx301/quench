"""Live v4 coordinator for local or external testnet validators. No implicit funding."""
from contextlib import ExitStack
import argparse
from functools import lru_cache
from ipaddress import IPv4Address
import json
import multiprocessing
from pathlib import Path
import sys
import time
from types import SimpleNamespace

from bittensor_core import Keypair
from eth_abi import decode
from eth_account import Account
from eth_utils import keccak, to_checksum_address

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import anchor, chain, job, observer, protocol, v4_jobs as jobs, v4_votes as votes
from quench import v4_mailbox as mailbox
from quench.v4_jobs import CHAIN, ESCROW, META, RUNTIME, data, require
from scripts.v4_signed import SignedFlow, Signer, serve_ballots

RPC = "https://test.chain.opentensor.ai"
PRICE = 10**10
CAP = 25*10**15


def read(method, params):
    require(anchor.RPC == RPC and method.startswith("eth_") and not method.startswith("eth_send"), "read-only testnet")
    for i in range(4):
        try:
            return anchor._rpc(method, params)
        except OSError:
            if i == 3:
                raise
            time.sleep(2**i)


def call(contract, sig, *args):
    return read("eth_call", [{"to":contract, "data":data(sig,*args)}, "latest"])


def wallet(role):
    if role == "breaker2":
        entry = json.loads((anchor.KEYS.parent/"breaker2-testnet.json").read_text())
    else:
        entry = json.loads(anchor.KEYS.read_text())[role]
    account = Account.from_key(entry["private_key"])
    require(account.address == to_checksum_address(entry["address"]), "role wallet mismatch")
    return account


def worker(conn, role, folder):
    require(role in ("validator","validator_b") and int(read("eth_chainId",[]),16)==CHAIN, "testnet voters only")
    # The operator's approval file is pinned before any proposal is received.
    config = json.loads((folder/"approval.json").read_text())
    require(config["plan"]["escrow"] == ESCROW and config["runtime"] == RUNTIME, "wrong deployment")
    class Channel:
        first = True
        def send(self, msg):
            conn.send(msg)
        def recv(self):
            if self.first:
                self.first = False
                return config
            return conn.recv()
    serve_ballots(Channel(), read, wallet(role), folder, CHAIN)


class LiveSigner(Signer):
    def __init__(self, role, folder, config):
        self.role, self.folder = role, folder
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = folder/"approval.json"
        if path.exists():
            require(json.loads(path.read_text()) == config, "changed voter material")
        else:
            observer.atomic(path, config)
        self.start()

    def start(self):
        ctx = multiprocessing.get_context("spawn")
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=worker, args=(child,self.role,self.folder), daemon=True)
        self.proc.start()
        child.close()
        self.address = self.receive()
        require(self.receive()=="ready", "voter startup failed")

    def receive(self):
        require(self.conn.poll(155), "voter timeout")
        return self.conn.recv()

    def close(self):
        self.stop()


class Testnet:
    def __init__(self, p, folder, funding, remote=None):
        self.remote = remote or {}
        self.p, self.folder = p, folder
        self.signers, self.accounts = {}, {}
        self.cost = 0
        self.receipts = {}
        self.escrow = ESCROW
        require(int(read("eth_chainId",[]),16)==CHAIN, "wrong network")
        for tx in funding.values():
            self.receipt(tx)
        for m in p["participants"]:
            if m["role"] == "validator":
                continue
            role = "breaker2" if m["role"]=="breaker" and m["uid"]==5 else m["role"]
            account = wallet(role)
            require(account.address == m["address"], "wrong payout wallet")
            self.accounts[account.address] = account

    def start_voters(self, stack, jid, c, ex, caller, control):
        config = dict(plan=self.p, runtime=RUNTIME, jid=jid, source=c, examples=ex, caller=caller, control=control)
        for uid, address in mailbox.voters(self.p).items():
            if uid in self.remote:
                signer = mailbox.RemoteSigner(self.remote[uid], address, config)
            else:
                role = self.local_roles[uid]
                signer = LiveSigner(role, self.folder/role, config)
                stack.callback(signer.close)
            require(signer.address == address, "unexpected validator")
            self.signers[address] = signer

    def prepare(self, intent):
        sender = intent["sender"]
        require(intent["escrow"]==ESCROW and int(read("eth_chainId",[]),16)==CHAIN, "wrong destination")
        if sender in self.signers:
            require(intent["value"]==0,"nonzero validator call")
            reply=self.signers[sender].send(self.proposal)
            require("error" not in reply,reply.get("error","voter refused"))
            mailbox.verify_reply(reply, intent, self.p)
            signed=SimpleNamespace(**reply)
        else:
            tx=dict(to=ESCROW,data=intent["data"],value=intent["value"])
            gas=int(read("eth_estimateGas",[{**tx,"from":sender,"value":hex(tx["value"])}]),16)*12//10
            price=int(read("eth_gasPrice",[]),16)
            nonce=int(read("eth_getTransactionCount",[sender,"pending"]),16)
            require(int(read("eth_getBalance",[sender,"latest"]),16)>=tx["value"]+gas*price,"insufficient balance")
            sig=self.accounts[sender].sign_transaction(dict(tx,nonce=nonce,chainId=CHAIN,gas=gas,gasPrice=price))
            signed=SimpleNamespace(tx="0x"+bytes(sig.hash).hex(),raw="0x"+bytes(sig.raw_transaction).hex(),
                                   gas=gas,price=price)
        require(self.cost+signed.gas*signed.price<=self.p["gas_cap_wei"],"aggregate gas budget exceeded")
        return signed

    def broadcast(self,signed):
        print("Sending",signed.tx,flush=True)
        require(anchor._rpc("eth_sendRawTransaction",[signed.raw],timeout=60)==signed.tx,"transaction mismatch")

    def receipt(self,tx):
        if tx not in self.receipts:
            for _ in range(50):
                r=read("eth_getTransactionReceipt",[tx])
                if r:
                    require(r["transactionHash"]==tx and r["status"]=="0x1",f"failed {tx}")
                    self.receipts[tx]=r
                    self.cost+=int(r["gasUsed"],16)*int(r["effectiveGasPrice"],16)
                    print("Confirmed",int(r["blockNumber"],16),"cumulative gas wei",self.cost,flush=True)
                    break
                time.sleep(3)
            else:
                raise TimeoutError(tx)
        return self.receipts[tx]

    def height(self):
        return int(read("eth_blockNumber",[]),16)

    def wait_until(self,n):
        if n:
            print("Waiting until",n,flush=True)
            while self.height()<n:
                time.sleep(7)

    @lru_cache(maxsize=256)
    def block_hash(self,n):
        return read("eth_getBlockByNumber",[hex(n),False])["hash"]

    def credit(self,addr):
        return int(call(ESCROW,"claimable(address)",addr),16)


def peers(p, caller_uid, caller_wallet, caller_hotkey):
    caller = chain.wallet(caller_wallet,caller_hotkey).hotkey
    roster = {m["uid"]:m for m in p["participants"]}
    require(caller_uid in mailbox.voters(p), "expected validator caller")
    endpoints={}
    for uid,m in roster.items():
        if uid is None:
            continue
        raw=call(META,"getHotkey(uint16,uint16)",692,uid)
        hk=Keypair(public_key=bytes.fromhex(raw[2:])).ss58_address
        if uid==caller_uid:
            require(hk==caller.ss58_address,"wrong caller")
        if m["role"]=="validator":
            continue
        raw=call(META,"getAxon(uint16,uint16)",692,uid)
        ax,=decode(["(uint64,uint32,uint128,uint16,uint8,uint8)"],bytes.fromhex(raw[2:]))
        require(ax[4]==4 and ax[5]==(1 if m["role"]=="translator" else 2),"wrong axon")
        ip=IPv4Address(ax[2])
        require(ip.is_global and ax[3],"non-public endpoint")
        endpoints[uid]=(f"http://{ip}:{ax[3]}",hk)
    return caller,endpoints


def bind_profile(s, remote, caller_uid):
    """A resumed journal keeps its caller and its local/remote voter split."""
    # Journals from before external voters had transactions and no key: all voters were local.
    prior = s.get("remote_voter_uids", [] if s["transactions"] else sorted(remote))
    require(prior == sorted(remote), "changed remote voter configuration")
    require(s.get("caller_uid", caller_uid) == caller_uid, "caller UID changed")
    s["remote_voter_uids"] = sorted(remote)


def prepare_plan(c,ex,roster,ttl,window,audit,gas_cap):
    p=jobs.plan(c,ex,roster,gas_per_tx=650000,gas_price=PRICE,ttl=ttl,window=window,audit=audit)
    require(type(gas_cap) is int and 0<gas_cap<=CAP and len(roster["translators"])==1 and 1<=len(roster["breakers"])<=2,
            "operator profile supports one translator and one or two breakers")
    require(ttl>=12 and window>=18 and audit>=16,"window too short")
    reserves={"customer":6*10**15,"translator":5*10**15,"validator":6*10**15,"breaker":6*10**14}
    for m in p["participants"]:
        m["gas_cap_wei"]=reserves[m["role"]]
        m["required_wei"]=m["value_wei"]+m["gas_cap_wei"]
    require(sum(m["gas_cap_wei"] for m in p["participants"])<=gas_cap,"insufficient total reserve")
    p.update(gas_cap_wei=gas_cap,total_cap_wei=p["fee_wei"]+p["bonds_wei"]+gas_cap)
    return p


def work(flow, caller, endpoints, control):
    s=flow.state
    tid=votes.task_id(flow.p,s["job"])
    s.setdefault("responses",{})
    s.setdefault("attempts",[])
    chain_rpc=flow.transport
    for digest,t in flow.state["targets"].items():
        rust=flow.sources[t["uid"]]
        key=f"attestCoverage-{t['idx']}"
        if "kill" in t:
            continue
        logs=s["responses"].setdefault(key,[])
        for uid in flow.group["breaker"]:
            if any(log["uid"]==uid for log in logs):
                continue
            n=chain_rpc.height()
            if n>=t["end"]-6:
                break
            if logs and n<=logs[-1]["block"]:
                chain_rpc.wait_until(logs[-1]["block"]+1)
                n=chain_rpc.height()
            url,hk=endpoints[uid]
            h=chain_rpc.block_hash(n)
            req,_=votes.assignment(tid,flow.c,flow.examples,rust,control,h)
            transcript={}
            item=dict(uid=uid,block=n,block_hash=h,transcript=transcript)
            try:
                protocol.call(url,"/break",req,caller,hk,timeout=60,transcript=transcript)
                hits=votes.check_response(transcript,caller.ss58_address,hk,tid,flow.c,flow.examples,rust,control,h)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                item["error"]=type(exc).__name__
                hits={}
            item["returned"]=chain_rpc.height()
            s["attempts"].append(item)
            print("Breaker",uid,"block",n,"verified",list(hits),flush=True)
            if "paid" in hits:
                s["responses"][f"kill-{t['idx']}"]=[item]
                flow.journal.save()
                flow.witness(digest,uid,*hits["paid"])
                break
            if "control" in hits and item["returned"] < t["end"]:
                logs.append(item)
            flow.journal.save()
    flow.audit()
    for digest,t in s["targets"].items():
        if "kill" in t:
            continue
        rows=[]
        for item in s["responses"][f"attestCoverage-{t['idx']}"]:
            hk=endpoints[item["uid"]][1]
            hits=votes.check_response(item["transcript"],caller.ss58_address,hk,tid,flow.c,flow.examples,
                                      flow.sources[t["uid"]],control,item["block_hash"])
            hx,cap=hits["control"]
            rows.append(dict(block=item["block"],uid=item["uid"],hex=hx,cap=cap,canary=control))
        if rows:
            flow.coverage_vote(digest,rows)
            print("Coverage quorum",s["coverage"],flush=True)
            break


def run(args):
    require(args.confirm_testnet and 0 < args.gas_budget_wei <= CAP, "explicit testnet approval and gas cap required")
    path=Path(args.record)
    require(path.suffix == ".json" and path.stem not in {"", ".", ".."}, "record must be a named JSON file")
    c, ex = Path(args.c).read_text(),Path(args.examples).read_text()
    roster=json.loads(Path(args.roster).read_text())
    control=Path(args.control).read_text() if args.control else None
    p=prepare_plan(c,ex,roster,args.ttl,args.window,args.audit,args.gas_budget_wei)
    p["control_sha256"]=jobs.sha(control) if control else None
    folder=ROOT/".cache"/"v4-migration"/path.stem
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    funding=json.loads(Path(args.funding).read_text()) if args.funding else {}
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.exists(), "completed record already exists")
    journal=folder/"state.json"
    require(anchor.RPC==RPC and int(read("eth_chainId",[]),16)==CHAIN,"wrong network")
    if not journal.exists() or not json.loads(journal.read_text())["transactions"]:
        require(sum(m["gas_cap_wei"] for m in p["participants"]) <= p["gas_cap_wei"], "insufficient gas cap")
        report=jobs.preflight(p,read)
        print("Preflight",report,flush=True)
        require(report["ready"],"preflight failed")
        if control:
            require(any(job._replay_kill(c,control,dict(hex=d.hex(),cap=cap)) for d,cap in job.load_examples(ex)),
                    "control must disagree on at least one approved example")
        for m in p["participants"]:
            require(int(call(ESCROW,"claimable(address)",m["address"]),16)==0,"pre-existing shared credit")
    else:
        require(keccak(hexstr=read("eth_getCode",[ESCROW,"latest"])).hex()==RUNTIME,"wrong deployment")
    remote = mailbox.mailboxes(args.external_validator, p)
    op = Testnet(p, folder, funding, remote)
    op.local_roles = {}
    for uid, address in mailbox.voters(p).items():
        if uid not in remote:
            local = json.loads(anchor.KEYS.read_text())
            matches = [role for role in ("validator","validator_b") if role in local
                       and to_checksum_address(local[role]["address"]) == address]
            require(len(matches) == 1, "no unique local validator for roster address")
            op.local_roles[uid] = matches[0]
    require(op.cost+sum(m["gas_cap_wei"] for m in p["participants"])<=p["gas_cap_wei"],"funding gas exceeds reserve")
    with ExitStack() as stack:
        flow=SignedFlow(p,journal,op,c,ex,None)
        s=flow.state
        require(s.setdefault("funding",funding)==funding,"changed funding history")
        for entry in s["transactions"].values():
            op.receipt(entry["tx"])
        caller,endpoints=peers(p, args.caller_uid, args.caller_wallet, args.caller_hotkey)
        bind_profile(s, remote, args.caller_uid)
        keys={str(uid):hk for uid,(_,hk) in endpoints.items()}
        require(s.setdefault("hotkeys",keys)==keys,"miner identity changed")
        require(s.get("caller",caller.ss58_address)==caller.ss58_address,"caller changed")
        s.update(caller_uid=args.caller_uid,caller=caller.ss58_address,c_src=c,examples=ex,control=control)
        flow.journal.save()
        if "post" not in s["transactions"]:
            for uid,(url,hk) in endpoints.items():
                path_,payload=("/break",dict(jobs=[],budget_s=1)) if uid in flow.group["breaker"] else (
                    "/reveal",dict(task_id="v4-ready-"+str(time.time_ns())))
                protocol.call(url,path_,payload,caller,hk,timeout=20)
            for uid, directory in remote.items():
                print("Waiting for read-only check-in from UID", uid, flush=True)
                mailbox.confirm_ready(directory, mailbox.voters(p)[uid],
                                      dict(plan=p, runtime=RUNTIME, caller=caller.ss58_address))
        flow.post()
        print("Job",s["job"],"post",s["transactions"]["post"]["tx"],"disclosure",s["deadline"],flush=True)
        tid=votes.task_id(p,s["job"])
        miners={uid:endpoints[uid] for uid in flow.group["translator"]}
        if "proofs" not in s:
            s["proofs"]=votes.collect(tid,c,caller,miners)
            flow.journal.save()
        flow.bind_sources({uid:votes.translation(s["proofs"][str(uid)],caller.ss58_address,hk,tid,c)
                           for uid,(_,hk) in miners.items()})
        flow.bond_and_disclose()
        print("Disclosed. Review opens",s["deadline"]+32,flush=True)
        op.start_voters(stack,s["job"],c,ex,caller.ss58_address,control)
        flow.review()
        print("Decisions",s["decisions"],flush=True)
        work(flow,caller,endpoints,control)
        flow.close()
        flow.withdraw()
        public={k:v for k,v in s.items() if k!="nonces"}
        public.update(kind="v4-job",ownership=("External validator transport, ownership unverified" if remote else "Quench-operated testnet roles"),gas_wei=op.cost,
                      receipts=op.receipts,version=4)
        from quench.v4_replay import offline
        print("Replayed", offline(public), flush=True)
        observer.atomic(path,public)
        print("Closed",s["job"],"withdrawals",s["withdrawals"],"total gas wei",op.cost,flush=True)


def options(parser, required=True):
    parser.add_argument("--roster",type=Path,required=required)
    parser.add_argument("--control",type=Path)
    parser.add_argument("--external-validator", action="append", default=[], metavar="UID=DIR",
                        help="one private v4 mailbox per external voter")
    parser.add_argument("--caller-uid", type=int, default=3)
    parser.add_argument("--caller-wallet", default="quench-ops")
    parser.add_argument("--caller-hotkey", default="validator")
    parser.add_argument("--funding",type=Path,help="receipt hashes for funding transfers included in the gas cap")
    parser.add_argument("--ttl",type=int,default=24)
    parser.add_argument("--audit",type=int,default=30)
    parser.add_argument("--gas-budget-wei",type=int,required=required)
    parser.add_argument("--confirm-testnet",action="store_true")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("c",type=Path)
    parser.add_argument("examples",type=Path)
    parser.add_argument("--window",type=int,default=24)
    parser.add_argument("--record",type=Path,required=True)
    options(parser)
    run(parser.parse_args())
