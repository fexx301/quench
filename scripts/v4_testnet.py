"""Single-operator v4 trial on Bittensor testnet 692. Explicit operations only."""
import argparse
import hashlib
import json
import secrets
import sys
import time
from pathlib import Path

from eth_abi import encode, decode
from eth_account import Account
from eth_utils import to_checksum_address, keccak

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import anchor, observer, escrow_poller as ep, job

DEPLOYMENT = ROOT / "docs/v4-testnet.json"
JOURNAL = ROOT / ".cache/v4-testnet"
FEE = 3 * 10**16
BOND = 10**16


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(method, *args):
    for i in range(4):
        try:
            return anchor._rpc(method, list(args))
        except (OSError, RuntimeError):
            if i == 3:
                raise
            time.sleep(2 ** i)


def calldata(signature, *args):
    types = signature.split("(")[1][:-1]
    return ep._sel(signature) + encode(types.split(",") if types else [], args).hex()


def call(contract, signature, *args):
    return read("eth_call", {"to": contract, "data": calldata(signature, *args)}, "latest")


def number(contract, signature, *args):
    return int(call(contract, signature, *args), 16)


def height():
    return int(read("eth_blockNumber"), 16)


def balance(address):
    return int(read("eth_getBalance", address, "latest"), 16)


def digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


def receipt(tx):
    for _ in range(65):
        r = read("eth_getTransactionReceipt", tx)
        if r:
            require(r["status"] == "0x1" and r["transactionHash"] == tx, f"unsuccessful transaction {tx}")
            return r
        time.sleep(3)
    raise TimeoutError(f"Check {tx} before resuming")


class Operator:
    def __init__(self):
        require(anchor.RPC == "https://test.chain.opentensor.ai", "use the testnet RPC")
        observer.check_network()
        JOURNAL.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.keys = json.loads(anchor.KEYS.read_text())
        self.address = {k: to_checksum_address(self.keys[k]["address"])
                        for k in ("customer", "translator", "breaker", "validator", "validator_b")}
        require(len(set(self.address.values())) == 5, "expected separate role addresses")

    def send(self, name, role, target, data="0x", value=0):
        """Persist the hash before sending. On restart only check the original receipt."""
        path = JOURNAL / (name + ".json")
        sender = self.address[role]
        request = dict(sender=sender, target=target, value=value, data_hash=digest(data))
        if path.exists():
            prior = json.loads(path.read_text())
            require(prior["request"] == request, "journal does not match transaction")
            return receipt(prior["hash"])
        require(int(read("eth_chainId"), 16) == 945, "wrong network")
        acct = Account.from_key(self.keys[role]["private_key"])
        require(acct.address == sender, "wallet mismatch")
        tx = {"data": data, "value": value}
        if target:
            tx["to"] = to_checksum_address(target)
        estimate = int(read("eth_estimateGas", {**tx, "from": sender, "value": hex(value)}), 16)
        price = int(read("eth_gasPrice"), 16)
        gas = estimate * 12 // 10
        require(gas * price <= (5*10**16 if not target else 10**16), "gas cap exceeded")
        require(balance(sender) >= value + gas * price, f"insufficient test TAO for {role} {name}")
        nonce = int(read("eth_getTransactionCount", sender, "pending"), 16)
        signed = acct.sign_transaction(dict(tx, chainId=945, nonce=nonce, gas=gas, gasPrice=price))
        h = "0x" + bytes(signed.hash).hex()
        with path.open("x") as f:
            json.dump(dict(request=request, hash=h), f)
        print(name, h, flush=True)
        require(anchor._rpc("eth_sendRawTransaction", ["0x"+bytes(signed.raw_transaction).hex()], timeout=60) == h,
                "wrong transaction hash")
        return receipt(h)


def creation():
    artifact = ROOT / "contracts/out/QuenchEscrowV4.sol/QuenchEscrowV4.json"
    code = json.loads(artifact.read_text())["bytecode"]["object"]
    stake = call(job.ESCROW_V3_Q2, "stakeHotkey()")
    args = encode(["uint16","uint256","bytes32","uint8"], [692,BOND,bytes.fromhex(stake[2:]),2])
    return code + args.hex(), stake


def verify_deployment(info):
    require(int(read("eth_chainId"), 16) == 945, "wrong chain")
    addr = info["escrow"]
    r = receipt(info["transaction"])
    require(r["contractAddress"].lower() == addr.lower() and r["to"] is None, "wrong deployment")
    runtime = read("eth_getCode", addr, "latest")
    require(len(runtime) > 2 and keccak(hexstr=runtime).hex() == info["runtime_keccak256"], "runtime mismatch")
    expected = {"netuid()":692, "minBond()":BOND, "quorum()":2, "DISCLOSURE()":32, "REVIEW()":32,
                "COVERAGE_BPS()":2000, "BUYBACK_BPS()":1000}
    for getter, value in expected.items():
        require(number(addr, getter) == value, getter)
    require(call(addr, "stakeHotkey()") == info["stake_hotkey"] == call(job.ESCROW_V3_Q2, "stakeHotkey()"),
            "staking destination changed")
    print("Verified runtime, subnet, fees, windows, quorum and stake hotkey", addr, flush=True)


def deploy():
    require(not DEPLOYMENT.exists(), "deployment already recorded")
    op = Operator()
    code, stake = creation()
    runtime = read("eth_call", {"from": op.address["translator"], "data": code}, "latest")
    require(len(runtime) > 2, "empty creation result")
    r = op.send("deploy", "translator", None, code)
    addr = to_checksum_address(r["contractAddress"])
    print("Deployed",addr,flush=True)
    require(read("eth_getCode",addr,"latest") == runtime, "deployed runtime differs from simulation")
    info = dict(chain_id=945, netuid=692, escrow=addr, stake_hotkey=stake,
                transaction=r["transactionHash"], block=int(r["blockNumber"],16),
                gas_used=int(r["gasUsed"],16), gas_price=int(r["effectiveGasPrice"],16),
                runtime_keccak256=keccak(hexstr=runtime).hex())
    verify_deployment(info)
    observer.atomic(DEPLOYMENT, info)


TRIAL = JOURNAL / "redis.json"
V4 = "0x6b053b56c96517d084aD501354D75C7b25d5Ce01"
TTL, WINDOW, AUDIT = 12, 60, 20


def validate_roles(op):
    for role, uid in (("validator",0),("validator_b",3)):
        require(number(V4,"validatorUid(address)",op.address[role]) == uid, role)
    for role, uid in (("translator",1),("breaker",2)):
        require(number(V4,"minerUid(address,uint8)",op.address[role],uid) == uid, role)


def peer_info():
    from ipaddress import IPv4Address
    from quench import chain, v4_cert
    from bittensor_core import Keypair
    meta = "0x" + format(0x802, "040x")
    kp = chain.wallet("quench-ops", "validator").hotkey
    require(kp.ss58_address == v4_cert.CALLER, "wrong caller")
    peers = {}
    for uid, hk in [(1, v4_cert.TRANSLATOR), (2, v4_cert.BREAKER), (3, v4_cert.CALLER)]:
        key = call(meta, "getHotkey(uint16,uint16)", 692, uid)
        require(bytes.fromhex(key[2:]) == bytes(Keypair(ss58_address=hk).public_key), "hotkey mismatch")
        if uid != 3:
            raw = call(meta, "getAxon(uint16,uint16)", 692, uid)
            ax, = decode(["(uint64,uint32,uint128,uint16,uint8,uint8)"], bytes.fromhex(raw[2:]))
            require(ax[4] == 4 and ax[5] == uid and ax[3] and ax[2], "wrong axon role")
            peers[uid] = dict(ip=str(IPv4Address(ax[2])), port=ax[3], hotkey=hk)
    return kp, peers


def ask(kp, node, path, payload, timeout, transcript):
    from quench import protocol
    url = f"http://{node['ip']}:{node['port']}"
    return protocol.call(url, path, payload, kp, node["hotkey"], timeout=timeout, transcript=transcript)


def prepare(op):
    from quench import protocol, judge, build
    info = json.loads(DEPLOYMENT.read_text())
    require(info["escrow"] == V4, "wrong deployment")
    verify_deployment(info)
    validate_roles(op)
    if TRIAL.exists():
        return json.loads(TRIAL.read_text())
    require(number(V4,"jobCount()") == 0, "expected a fresh escrow")
    d = ROOT / "examples/jobs/redis_crc16"
    c = (d/"live.c").read_text()
    ex = (d/"examples.txt").read_text()
    require(digest(c) == "15dbeb1e6dad075bf21ede35ae25c6f28265be3a3cce7b23db5f17c8e8a7409d" and
            digest(ex) == "9bc219221dbdc98ae14f9b825fdaf24306545f6e423db53cecdddbaae50a216a","unexpected job")
    kp, peers = peer_info()
    tid = f"v4:945:{V4}:0"
    commit, reveal = {}, {}
    ask(kp,peers[2],"/break",{"jobs":[],"budget_s":1},30,{})
    print("Requesting live translation",flush=True)
    h = ask(kp,peers[1],"/commit",dict(task_id=tid,c_src=c),600,commit)["commit"]
    require(h, "no miner commitment")
    rust = ask(kp,peers[1],"/reveal",dict(task_id=tid),60,reveal)["rust"]
    require(rust and protocol.commitment(rust,peers[1]["hotkey"],tid)==h,"commit mismatch")
    examples = job.load_examples(ex)
    gate,fail = job.run_tests(c,rust,examples)
    require(gate.code==judge.ACCEPTED and fail is None,"failed example preflight")
    record = dict(kind="v4", job=0, escrow=V4, task=tid, c_src=c, rust=rust, examples=ex,
                  commit=commit,reveal=reveal,nonce=secrets.token_hex(32),addresses=op.address,
                  module=hashlib.sha256(build.compile_rust(rust)).hexdigest(),
                  txs={},attempts=[],rounds=[])
    observer.atomic(TRIAL,record)
    print("Verified live commit/reveal and examples",digest(rust),flush=True)
    return record


def begin():
    from quench import coverage
    op = Operator()
    r = prepare(op)
    require(r["escrow"] == V4 and r["addresses"] == op.address, "role or job changed")
    def save(name,receipt):
        r["txs"][name] = receipt["transactionHash"]
        observer.atomic(TRIAL,r)
    if "fund" not in r["txs"]:
        require(number(V4,"jobCount()")==0, "job exists")
        require(read("eth_getCode",op.address["customer"],"latest")=="0x","customer must be a wallet")
        save("fund",op.send("fund","breaker",op.address["customer"],value=35*10**15))
    if "post" not in r["txs"]:
        if not (JOURNAL/"post.json").exists():
            require(number(V4,"jobCount()")==0, "job already exists")
        data = calldata("postJobWithAudit(bytes32,uint32,uint32,uint64)",bytes.fromhex(digest(r["c_src"])),WINDOW,AUDIT,TTL)
        save("post",op.send("post","customer",V4,data,FEE))
    j=ep.read_job(V4,0)
    require(j["c_hash"]=="0x"+digest(r["c_src"]) and j["customer"].lower()==op.address["customer"].lower()
            and j["fee_wei"]==FEE and not j["closed"],"wrong job")
    if "bond" not in r["txs"]:
        commitment=coverage.bond_commitment(945,V4,0,op.address["translator"],bytes.fromhex(digest(r["rust"])),bytes.fromhex(r["nonce"]))
        if not (JOURNAL/"bond.json").exists():
            require(number(V4,"bondCount(uint256)",0)==0,"unexpected other bond")
        save("bond",op.send("bond","translator",V4,calldata("bond(uint256,bytes32)",0,commitment),BOND))
    b=ep.read_bond(V4,0,0)
    require(b["translator"].lower()==op.address["translator"].lower() and b["amount_wei"]==BOND,"wrong bond")
    print("Bond confirmed. Disclosure starts",j["deadline"],flush=True)
    if "disclose" not in r["txs"]:
        while height()<j["deadline"]:
            time.sleep(7)
        data=calldata("disclose(uint256,uint256,bytes32,bytes32)",0,0,bytes.fromhex(digest(r["rust"])),bytes.fromhex(r["nonce"]))
        save("disclose",op.send("disclose","translator",V4,data))
    require(ep.read_bond(V4,0,0)["rust_hash"]=="0x"+digest(r["rust"]),"disclosure mismatch")
    print("Verified disclosure. Review starts",j["deadline"]+32,flush=True)


def wait_block(target):
    while height()<target:
        time.sleep(7)


def evaluate(r):
    from quench import job,judge,build
    cases=job.hidden_tests(r["c_src"],job.load_examples(r["examples"]),r["salt"]["hash"])
    require(len(cases)==400,"incomplete comparison set")
    gate,fail=job.run_tests(r["c_src"],r["rust"],cases)
    require(gate.code==judge.ACCEPTED and fail is None,"hidden test failure")
    require(hashlib.sha256(build.compile_rust(r["rust"])).hexdigest()==r["module"],"module mismatch")


def audit(r):
    from types import SimpleNamespace
    from quench import round as rnd
    return rnd.audit([dict(id="0:1",task_id=r["task"],rust=r["rust"])],
                     {r["task"]:SimpleNamespace(c_src=r["c_src"])},r["salt"]["hash"],
                     corpus=job.load_examples(r["examples"]))


def slate(r):
    from quench import coverage
    return coverage.job_slate(chain_id=945,escrow=V4,job_id=0,idx=0,c_src=r["c_src"],
                              start=r["start"],end=r["start"]+WINDOW,
                              registry={2:r["addresses"]["breaker"]},
                              excluded=[r["addresses"][role] for role in ("customer","translator","validator","validator_b")],
                              rounds=r["rounds"])


def run_breakers(r,kp,peers):
    from quench import build,judge,round as rnd
    # A byte-order negative control alongside the actual paid module.
    control=(ROOT/"examples/jobs/redis_crc16/reference.rs").read_text().replace("to_be_bytes()", "to_le_bytes()")
    modules={"paid":build.compile_rust(r["rust"]),"control":build.compile_rust(control)}
    c=build.compile_c(r["c_src"])
    examples=[[d.hex(),cap] for d,cap in job.load_examples(r["examples"])]
    end=r["start"]+WINDOW
    while "kill" not in r:
        n=height()
        if n >= end-7:
            break
        if r["attempts"] and n<=r["attempts"][-1]["block"]:
            time.sleep(5)
            continue
        block_hash=read("eth_getBlockByNumber",hex(n),False)["hash"]
        public,back=rnd.blind({"paid":r["rust"],"control":control},block_hash)
        payload=dict(jobs=[dict(task_id=r["task"],c_src=r["c_src"],examples=examples,targets=public)],
                     budget_s=10,block_hash=block_hash)
        attempt=dict(block=n)
        try:
            transcript={}
            result=ask(kp,peers[2],"/break",payload,65,transcript)
            attempt.update(transcript=transcript,returned=height())
            for w in result.get("witnesses",[])[:64]:
                label=back.get(w.get("target"))
                if label not in modules or not isinstance(w.get("hex"),str):
                    continue
                cap=w.get("cap")
                if type(cap)!=int or not 0<=cap<=4096 or len(w["hex"])>8192:
                    continue
                data=bytes.fromhex(w["hex"])
                v=judge.check_witness(c,modules[label],data,cap)
                if v.code!=judge.SEMANTIC_DIVERGENCE_CAUGHT:
                    continue
                if label=="paid":
                    r["kill"]=dict(hex=data.hex(),cap=cap)
                elif attempt["returned"]<end and not attempt.get("covered"):
                    r["rounds"].append(dict(uid=2,block=n,canary=control,hex=data.hex(),cap=cap))
                    attempt["covered"]=True
        except (OSError,ValueError,TimeoutError) as exc:
            attempt["error"]=type(exc).__name__
        r["attempts"].append(attempt)
        observer.atomic(TRIAL,r)
        print("Block",n,"rounds",len(r["attempts"]),"verified controls",len(r["rounds"]),
              "paid mismatch",bool(r.get("kill")),flush=True)
        if "kill" not in r:
            time.sleep(15)


def settle():
    op=Operator()
    r=json.loads(TRIAL.read_text())
    require(r["addresses"]==op.address and r["escrow"]==V4 and "disclose" in r["txs"],"missing disclosure")
    require(keccak(hexstr=read("eth_getCode",V4,"latest")).hex()==json.loads(DEPLOYMENT.read_text())["runtime_keccak256"],"runtime")
    j=ep.read_job(V4,0)
    require(j["c_hash"]=="0x"+digest(r["c_src"]) and j["customer"].lower()==op.address["customer"].lower()
            and j["window"]==WINDOW and j["audit_window"]==AUDIT and j["fee_wei"]==FEE,"wrong job")
    b=ep.read_bond(V4,0,0)
    require(number(V4,"bondCount(uint256)",0)==1 and b["rust_hash"]=="0x"+digest(r["rust"])
            and b["translator"].lower()==op.address["translator"].lower() and b["amount_wei"]==BOND,"unexpected bond")

    def tx(name,role,sig,*args):
        if name not in r["txs"]:
            result=op.send(name,role,V4,calldata(sig,*args))
            r["txs"][name]=result["transactionHash"]
            observer.atomic(TRIAL,r)

    def vote(name,sig,*args):
        for role in ("validator","validator_b"):
            tx(name+"-"+role,role,sig,0,0,*args)

    if not j["closed"]:
        validate_roles(op)
        review=j["deadline"]+32
        print("Waiting for review at block",review,flush=True)
        wait_block(review)
        if "salt" not in r:
            r["salt"]=dict(block=review,hash=read("eth_getBlockByNumber",hex(review),False)["hash"])
            observer.atomic(TRIAL,r)
        evaluate(r)
        print("All 400 hidden checks passed",flush=True)
        vote("accept","acceptModule(uint256,uint256,bytes32)",bytes.fromhex(r["module"]))
        bond=ep.read_bond(V4,0,0)
        require(bond["state"] in {"Accepted","Killed"},"missing acceptance")
        r["start"]=bond["accepted_at"]
        end=r["start"]+WINDOW
        observer.atomic(TRIAL,r)
        print("Accepted",r["start"],"break window ends",end,"close at",end+AUDIT,flush=True)
        if "audit" not in r and "kill" not in r:
            kp,peers=peer_info()
            run_breakers(r,kp,peers)
        if "kill" in r:
            vote("kill","kill(uint256,uint256,address,bytes,uint32)",op.address["breaker"],
                 bytes.fromhex(r["kill"]["hex"]),r["kill"]["cap"])
        wait_block(end)
        if "kill" not in r:
            if "audit" not in r:
                r["audit"]=audit(r)
                observer.atomic(TRIAL,r)
                print("Pre-payout audit",r["audit"] or "passed",flush=True)
            if r["audit"]:
                hx,cap=r["audit"]["0:1"]
                vote("audit","auditKill(uint256,uint256,bytes,uint32)",bytes.fromhex(hx),cap)
            elif r["rounds"]:
                root,payees=slate(r)
                vote("coverage","attestCoverage(uint256,uint256,bytes32,address[])",root,payees)
                require(call(V4,"coverageRoot(uint256)",0)=="0x"+root.hex(),"missing coverage quorum")
                r["coverage"]="0x"+root.hex()
                observer.atomic(TRIAL,r)
                print("Coverage quorum verified",r["coverage"],flush=True)
        wait_block(end+AUDIT)
        tx("close","customer","close(uint256)",0)
    require(ep.read_job(V4,0)["closed"],"job not closed")
    for role in ("translator","breaker","customer"):
        owed=number(V4,"claimable(address)",op.address[role])
        if owed:
            print(role,"withdrawal wei",owed,flush=True)
            tx("withdraw-"+role,role,"withdraw()")
        require(number(V4,"claimable(address)",op.address[role])==0,"uncollected credit")
    r["state"]=ep.read_bond(V4,0,0)["state"]
    r["escrow_balance"]=balance(V4)
    observer.atomic(TRIAL,r)
    print("Final state",r["state"],"remaining wei",r["escrow_balance"],flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["deploy", "verify", "begin", "settle"])
    action = parser.parse_args().operation
    if action == "deploy":
        deploy()
    elif action == "begin":
        begin()
    elif action == "settle":
        settle()
    else:
        verify_deployment(json.loads(DEPLOYMENT.read_text()))
