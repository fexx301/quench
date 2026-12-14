"""Reconstruct a closed v4 job from signed miner exchanges and exact EVM receipts."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from bittensor_core import Keypair
from eth_abi import decode
from eth_utils import keccak, to_checksum_address

from . import anchor, escrow_poller as ep, v4_jobs as jobs, v4_votes as votes
from .v4_flow import Flow
from .v4_jobs import require, receipt_event, data


def fee(receipt):
    return int(receipt["gasUsed"],16)*int(receipt["effectiveGasPrice"],16)


class Archive:
    """Read only. Flow must find prior receipts for every operation."""
    def __init__(self,r):
        self.r = r
        self.used = []
        self.last = (-1,-1)

    def wait_until(self, n):
        pass

    def block_hash(self,n):
        require(n == self.r["deadline"]+32,"wrong comparison block")
        return self.r["salt"]

    def receipt(self,tx):
        rec = self.r["receipts"][tx]
        pos = int(rec["blockNumber"],16),int(rec["transactionIndex"],16)
        require(pos>self.last, "out-of-order or repeated receipt")
        self.last=pos
        self.used.append(tx)
        return rec

    def credit(self,addr):
        return 0

    def prepare(self, intent):
        raise ValueError("missing transaction")

    def height(self):
        return self.last[0]


def _validate_participants(r):
    p=r["plan"]
    require(r["version"]==p["version"]==4 and r["chain_id"]==p["chain_id"]==jobs.CHAIN and
            r["escrow"]==p["escrow"]==jobs.ESCROW and p["netuid"]==jobs.NETUID and r["closed"],
            "wrong chain, deployment or version")
    members=p["participants"]
    roster={"customer":members[0]["address"]}
    for role in ("translator","breaker","validator"):
        roster[role+"s"]=[dict(address=m["address"],uid=m["uid"]) for m in members if m["role"]==role]
    canonical=jobs.plan(r["c_src"],r["examples"],roster,gas_per_tx=p["max_gas_per_tx"],
                        gas_price=p["max_gas_price_wei"],ttl=p["ttl"],window=p["window"],audit=p["audit"])
    require([(m["role"],m["address"],m["uid"]) for m in members] ==
            [(m["role"],m["address"],m["uid"]) for m in canonical["participants"]],"wrong roster")
    for k in ("c_sha256","examples_sha256","fee_wei","bond_wei","bonds_wei","examples"):
        require(p[k]==canonical[k], f"unexpected {k}")
    require(p["control_sha256"] == (jobs.sha(r["control"]) if r["control"] else None),"wrong control")
    require(r["caller_uid"] in {v["uid"] for v in roster["validators"]}, "caller missing from validator roster")
    require(set(r["hotkeys"])=={str(m["uid"]) for m in members if m["role"] in ("translator","breaker")}
            and len(set(r["hotkeys"].values()))==len(r["hotkeys"]), "wrong miner identities")


def _money(r,flow):
    p=r["plan"]
    tx=r["transactions"]
    rec=r["receipts"][tx["close"]["tx"]]
    pool=p["fee_wei"]//5 if r["survivors"] else 0
    payees=flow.state.get("payees",[])
    each=pool//len(payees) if payees else 0
    if r["survivors"]:
        require(receipt_event(rec,p["escrow"],"CoveragePaid(uint256,uint256,uint256)")==
                (r["job"],(each,pool-each*len(payees))),"coverage split mismatch")
    else:
        require(not payees,"coverage without survivor")
    stake=r["staked_wei"]
    require(0<=stake<=p["fee_wei"]//10 and (r["survivors"] or not stake),"wrong stake debit")
    expected=Counter()
    for payee in payees:
        expected[to_checksum_address(payee)]+=each
    for uid,decision in r["decisions"].items():
        addr=flow.group["translator"][int(uid)]
        if decision=="Rejected":
            expected[flow.customer]+=p["bond_wei"]
        elif decision=="DuplicateRefund":
            expected[addr]+=p["bond_wei"]
    for t in r["targets"].values():
        if "kill" not in t:
            expected[flow.group["translator"][t["uid"]]]+=p["bond_wei"]+r["share_wei"]
        elif "breaker" in t["kill"]:
            expected[flow.group["breaker"][t["kill"]["breaker"]]]+=p["bond_wei"]
    if r["survivors"]:
        require(r["share_wei"]==(p["fee_wei"]-stake-pool)//r["survivors"],"wrong survivor share")
    expected[flow.customer]+=p["fee_wei"]-stake-each*len(payees)-r["share_wei"]*r["survivors"]
    require(dict(+expected)==r["withdrawals"],"payee accounting mismatch")
    gas=sum(fee(x) for x in r["receipts"].values())
    require(gas==r["gas_wei"]<=p["gas_cap_wei"],"gas accounting mismatch")


def _ballots(r,flow):
    seen={}
    for name,entry in r["transactions"].items():
        if not name.startswith(("accept-","reject-","coverage-","kill-","audit-")):
            continue
        group,uid=name.rsplit("-",1)
        tx=r["receipts"][entry["tx"]]
        action,(voter,count)=receipt_event(tx,r["escrow"],"Attested(bytes32,uint16,uint8)")
        require(voter==int(uid) and flow.group["validator"][voter]==entry["intent"]["sender"],"wrong voter")
        if group not in seen:
            seen[group]=[action,0]
        seen[group][1]+=1
        require(seen[group]==[action,count], "ballots do not agree")
    require(all(n==2 for _,n in seen.values()),"missing second vote")


def sha_attempt(attempt):
    return jobs.sha(attempt["transcript"]["request"])


def offline(r):
    _validate_participants(r)
    p=r["plan"]
    tid=votes.task_id(p,r["job"])
    archive=Archive(r)
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/"replay.json"
        nonces={}
        for uid,idx in r["indexes"].items():
            encoded=bytes.fromhex(r["transactions"][f"disclose-{uid}"]["intent"]["data"][10:])
            nonces[uid]=decode(["uint256","uint256","bytes32","bytes32"],encoded)[3].hex()
        path.write_text(json.dumps(dict(plan=p,transactions=r["transactions"],sources=r["sources"],nonces=nonces)))
        sources={int(uid):votes.translation(proof,r["caller"],r["hotkeys"][uid],tid,r["c_src"])
                 for uid,proof in r["proofs"].items()}
        flow=Flow(p,path,archive,r["c_src"],r["examples"],sources)
        flow.post()
        flow.bond_and_disclose()
        targets=flow.review()
        controls={}
        verified_attempts = set()
        for digest,t in targets.items():
            rows=[]
            for kind in ("kill","attestCoverage"):
                for log in r["responses"].get(f"{kind}-{t['idx']}",[]):
                    n,uid=log["block"],log["uid"]
                    require(log in r["attempts"] and t["start"]<=n<=log["returned"]<t["end"] and
                            uid in flow.group["breaker"],"invalid response window or identity")
                    evidence_id = sha_attempt(log)
                    require(evidence_id not in verified_attempts, "repeated response")
                    verified_attempts.add(evidence_id)
                    hits=votes.check_response(log["transcript"],r["caller"],r["hotkeys"][str(uid)],tid,
                                              flow.c,flow.examples,sources[t["uid"]],r["control"],log["block_hash"])
                    if kind=="kill":
                        flow.witness(digest,uid,*hits["paid"])
                    else:
                        require("paid" not in hits and "control" in hits,"invalid coverage")
                        hx,cap=hits["control"]
                        rows.append(dict(uid=uid,block=n,hex=hx,cap=cap,canary=r["control"]))
            controls[digest]=rows
        require(set(r["responses"]).issubset({f"{action}-{t['idx']}" for t in targets.values()
                                              for action in ("kill","attestCoverage")}), "unknown response target")
        seen = set()
        for attempt in r["attempts"]:
            if "error" in attempt and not attempt["transcript"]:
                continue
            identity = sha_attempt(attempt)
            require(identity not in seen, "duplicate attempt")
            seen.add(identity)
            if identity in verified_attempts:
                continue
            uid = attempt["uid"]
            transcript = attempt["transcript"]
            item, = json.loads(transcript["request"])["payload"]["jobs"]
            matched = [t for t in targets.values() if sources[t["uid"]] in item["targets"].values()]
            require(len(matched) == 1 and uid in flow.group["breaker"], "unknown assignment")
            t = matched[0]
            require(t["start"] <= attempt["block"] < t["end"], "wrong assignment block")
            hits = votes.check_response(transcript, r["caller"], r["hotkeys"][str(uid)], tid,
                                        flow.c, flow.examples, sources[t["uid"]], r["control"], attempt["block_hash"])
            require("paid" not in hits and ("control" not in hits or attempt["returned"] >= t["end"]),
                    "unaccounted signed evidence")
        flow.audit()
        for digest,t in targets.items():
            if "kill" not in t and controls[digest]:
                flow.coverage_vote(digest,controls[digest])
                break
        flow.close()
        flow.withdraw()
        for k in ("job","deadline","indexes","salt","decisions","targets","coverage","payees","audited",
                  "withdrawals","survivors","staked_wei","burned_wei","share_wei"):
            require(flow.state.get(k)==r.get(k),f"replay mismatch: {k}")
        require(len(archive.used)==len(r["transactions"]) and
                set(archive.used).union(r["funding"].values())==set(r["receipts"]), "unexpected receipts")
        _ballots(r,flow)
        _money(r,flow)
    return f"submissions: {len(sources)}, modules: {len(targets)}, {len(r.get('payees',[]))} coverage recipients"


def online(r):
    """Confirm the exact calls, contract and historical identities against public RPC."""
    from bittensor_core import Keypair
    rpc=anchor._rpc
    require(int(rpc("eth_chainId",[]),16)==jobs.CHAIN,"wrong chain")
    escrow=r["escrow"]
    require(keccak(hexstr=rpc("eth_getCode",[escrow,"latest"])).hex()==jobs.RUNTIME,"runtime mismatch")
    state=ep.read_job(escrow,r["job"])
    require(state["closed"] and state["deadline"]==r["deadline"] and
            state["c_hash"]=="0x"+jobs.sha(r["c_src"]),"wrong closed job")
    require(int(ep._eth_call(escrow,ep.SEL_BOND_COUNT+ep._u256(r["job"])),16)==len(r["indexes"]),"bond count mismatch")
    for uid,idx in r["indexes"].items():
        bond=ep.read_bond(escrow,r["job"],idx)
        target=next((t for t in r["targets"].values() if t["idx"]==idx),None)
        expected=("Killed" if "kill" in target else "Survived") if target else (
            "Expired" if r["decisions"][uid]=="DuplicateRefund" else "Rejected")
        require(bond["state"]==expected and bond["rust_hash"]=="0x"+r["sources"][uid],"on-chain bond mismatch")
    root=ep._eth_call(escrow,data("coverageRoot(uint256)",r["job"]))
    require(root=="0x"+r.get("coverage","00"*32),"on-chain coverage mismatch")
    reference=hex(r["deadline"]+32)
    roles=r["plan"]["participants"]
    for m in roles:
        if m["role"]=="customer":
            continue
        uid=m["uid"]
        addr=m["address"]
        sig=data("validatorUid(address)",addr) if m["role"]=="validator" else data(
            "minerUid(address,uint8)",addr,1 if m["role"]=="translator" else 2)
        require(int(rpc("eth_call",[dict(to=escrow,data=sig),reference]),16)==uid,"payout association mismatch")
        if m["role"]!="validator" or uid==r["caller_uid"]:
            key=r["caller"] if m["role"]=="validator" else r["hotkeys"][str(uid)]
            raw=rpc("eth_call",[dict(to=jobs.META,data=data("getHotkey(uint16,uint16)",692,uid)),reference])
            require(bytes(Keypair(ss58_address=key).public_key)==bytes.fromhex(raw[2:]),"wrong miner hotkey")
    blocks={r["deadline"]+32:r["salt"]}
    for attempt in r["attempts"]:
        blocks[attempt["block"]]=attempt["block_hash"]
    for n,h in blocks.items():
        require(rpc("eth_getBlockByNumber",[hex(n),False])["hash"]==h,"wrong block hash")
    intents={entry["tx"]:entry["intent"] for entry in r["transactions"].values()}
    for h,saved in r["receipts"].items():
        actual=anchor.read_transaction(h,receipt=True)
        require(actual and actual["status"]=="0x1" and actual["transactionHash"]==h and
                all(saved[k]==actual[k] for k in ("logs","gasUsed","effectiveGasPrice","from","to",
                                                  "blockNumber","blockHash","transactionIndex")), "receipt mismatch")
        tx=anchor.read_transaction(h)
        if h in intents:
            intent=intents[h]
            require(tx["input"].lower()==intent["data"].lower() and int(tx["value"],16)==intent["value"]
                    and to_checksum_address(tx["from"])==intent["sender"]
                    and to_checksum_address(tx["to"])==escrow, "transaction mismatch")
        else:
            require(tx["input"]=="0x" and to_checksum_address(tx["to"]) in {m["address"] for m in roles},
                    "unexpected funding transfer")
    return f"{len(intents)} escrow transactions, funding transfers: {len(r['funding'])}, {r['gas_wei']} wei gas"


def check(r, anchored=False):
    try:
        results=[("signed v4 job, hidden tests, audit and settlement",True,offline(r))]
        if anchored:
            results.append(("testnet contract, roles, blocks and receipts",True,online(r)))
        return results
    except Exception as exc:
        return [("v4 job verification",False,f"{type(exc).__name__}: {exc}")]
