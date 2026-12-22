"""Local receipt benchmark. Launches disposable Anvil instances only."""
import argparse
import json
from pathlib import Path
import sys
import time

from eth_abi import encode
from eth_utils import keccak

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.v4_rehearse import anvil, artifact
from quench import v5
from quench.coverage import bond_commitment
from quench.v4_jobs import data, META, LOOKUP, require

PLAN = json.loads((ROOT/"docs/settlement-benchmark.json").read_text())
FEE, BOND = PLAN["fee_per_function_wei"], PLAN["bond_per_function_wei"]
WINDOW, AUDIT = PLAN["break_blocks"], PLAN["audit_blocks"]


def digest(tag, i):
    return keccak(text=f"quench-settlement-v1/{tag}/{i}")


class Bench:
    def __init__(self, rpc, version, *, stake_key=None, floor_rao=None):
        self.version = version
        self.rpc = rpc
        accounts = rpc("eth_accounts", [])
        self.owner, self.miner, self.b1, self.b2, self.v1, self.v2, self.relay = accounts[:7]
        self.payees = sorted([self.b1,self.b2], key=lambda a:int(a,16))
        self.gas = {}
        for addr,name in ((META,"MockMetagraph"),(LOOKUP,"MockUidLookup"),(f"0x{0x805:040x}","MockStaking")):
            rpc("anvil_setCode",[addr,artifact("QuenchEscrow.t.sol",name,"deployedBytecode")])
        for uid, addr in enumerate([self.miner,self.b1,self.b2,self.v1,self.v2],1):
            self.send(self.owner,LOOKUP,data("set(address,uint16)",addr,uid))
            self.send(self.owner,META,data("set(uint16,bool)",uid,True))
            if uid <= 3:
                self.send(self.owner,META,data("setMiner(uint16,uint8,bool,bytes32)",uid,1 if uid==1 else 2,
                                              False,uid.to_bytes(32,"big")))
        name = f"QuenchEscrowV{version}"
        code = artifact(name+".sol", name, "bytecode")
        args = encode(["uint16","uint256","bytes32","uint8"],[692,BOND,bytes(32),2])
        if version == 51:
            require(stake_key and floor_rao, "V5.1 needs an explicit staking destination and floor")
            args = encode(["uint16","uint256","bytes32","uint8","uint64"], [692,BOND,stake_key,2,floor_rao])
        deployment = self.send(self.owner,None,code+args.hex())
        self.escrow = deployment["contractAddress"]
        self.deploy = int(deployment["gasUsed"],16)
        self.ledger = v5.CreditLedger(self.escrow)

    def send(self, sender, to, payload, value=0, tag=None):
        tx = {"from":sender, "data":payload, "gas":hex(12000000), "value":hex(value)}
        if to:
            tx["to"] = to
        h = self.rpc("eth_sendTransaction",[tx])
        for _ in range(100):
            rec = self.rpc("eth_getTransactionReceipt",[h])
            if rec:
                break
            time.sleep(.01)
        require(rec is not None, f"receipt timeout for {tag}")
        if tag:
            self.gas.setdefault(tag,[]).append(int(rec["gasUsed"],16))
        require(rec["status"]=="0x1", f"{tag} reverted")
        return rec

    def tx(self, tag, sender, sig, *args, value=0):
        receipt = self.send(sender,self.escrow,v5.encode_call(sig,*args),value,tag)
        self.ledger.apply(receipt)
        return receipt

    def call(self, sig, *args):
        return self.rpc("eth_call",[{"to":self.escrow,"data":data(sig,*args)},"latest"])

    def mine(self, n):
        self.rpc("anvil_mine",[hex(n)])

    def collect(self, n):
        # The staking fixture is a no-op, so 80% goes to the translator.
        for addr, amount in [(self.miner,BOND+FEE*8//10),(self.b1,FEE//10),(self.b2,FEE//10)]:
            require(int(self.call("claimable(address)",addr),16)==amount*n,"incorrect credit")
            self.tx("withdraw",addr,"withdraw()")
            require(int(self.call("claimable(address)",addr),16)==0,"withdrawal failed")
        require(not self.ledger.outstanding, "unpaid receipt credits")
        require(int(self.rpc("eth_getBalance",[self.escrow,"latest"]),16)==0,"residual funds")

    def v4(self, n, immediate):
        for i in range(n):
            src, nonce = digest("rust",i),digest("nonce",i)
            self.tx("post",self.owner,"postJobWithAudit(bytes32,uint32,uint32,uint64)",
                    digest("c",i),WINDOW,AUDIT,12,value=FEE)
            commitment = bond_commitment(31337,self.escrow,i,self.miner,src,nonce)
            self.tx("bond",self.miner,"bond(uint256,bytes32)",i,commitment,value=BOND)
            self.mine(11)
            self.tx("disclose",self.miner,"disclose(uint256,uint256,bytes32,bytes32)",i,0,src,nonce)
            self.mine(32)
            for voter in (self.v1,self.v2):
                self.tx("review",voter,"acceptModule(uint256,uint256,bytes32)",i,0,digest("module",i))
            self.mine(WINDOW)
            for voter in (self.v1,self.v2):
                self.tx("coverage",voter,"attestCoverage(uint256,uint256,bytes32,address[])",i,0,
                        digest("evidence",i),self.payees)
            self.mine(AUDIT)
            self.tx("close",self.owner,"close(uint256)",i)
            if immediate:
                self.collect(1)
        if not immediate:
            self.collect(n)

    def signatures(self, action, batch=0):
        signed = []
        for addr in (self.v1,self.v2):
            identity = bytes.fromhex(self.call("voterIdentity(address)",addr)[2:])
            message = v5.ballot(31337,self.escrow,batch,0,action,identity,
                                version="5.1" if self.version == 51 else "5")
            sig = self.rpc("eth_signTypedData_v4",[addr,message])
            signed.append((addr,message,bytes.fromhex(sig[2:])))
        return v5.quorum(signed)

    def v5(self, n, inputs=None):
        mask = (1<<n)-1
        if inputs is None:
            inputs = {name:[digest(name,i) for i in range(n)] for name in ("c","rust","evidence","module")}
        roots = {}
        for name in ("c","rust","evidence"):
            root, paths = v5.tree(inputs[name])
            roots[name] = root
            for i,path in enumerate(paths):
                ok = self.call("verifyLeaf(bytes32,uint8,uint8,bytes32,bytes32[])",root,n,i,inputs[name][i],path)
                require(int(ok,16)==1, "invalid Merkle inclusion proof")
        c, rust, evidence = roots["c"], roots["rust"], roots["evidence"]
        modules = inputs["module"]
        self.tx("post",self.owner,"postBatch(bytes32,uint8,uint32,uint32,uint32)",c,n,WINDOW,AUDIT,12,value=n*FEE)
        nonce = digest("nonce",0)
        commitment = bond_commitment(31337,self.escrow,0,self.miner,rust,nonce)
        self.tx("bond",self.miner,"bond(uint256,bytes32)",0,commitment,value=BOND*n)
        self.mine(11)
        self.tx("disclose",self.miner,"disclose(uint256,uint8,bytes32,bytes32)",0,0,rust,nonce)
        self.mine(32)
        votes = self.signatures(v5.review_action(c,rust,mask,modules))
        self.tx("review",self.relay,f"review(uint256,uint8,uint32,bytes32[],{v5.VOTE_ABI})",0,0,mask,modules,votes)
        self.mine(WINDOW+32)
        identities = [bytes.fromhex(self.call("breakerIdentity(address)",a)[2:]) for a in self.payees]
        votes = self.signatures(v5.coverage_action(mask,evidence,self.payees,identities))
        self.tx("coverage",self.relay,f"attestCoverage(uint256,uint8,uint32,bytes32,address[],{v5.VOTE_ABI})",
                0,0,mask,evidence,self.payees,votes)
        self.mine(AUDIT)
        self.tx("close",self.owner,"close(uint256,uint32)",0,mask)
        self.collect(n)


def run(arms):
    results = []
    for n in PLAN["sizes"]:
        for arm in arms:
            row = dict(arm=arm, functions=n)
            try:
                with anvil() as rpc:
                    b = Bench(rpc,5 if arm=="v5_batch" else 4)
                    if arm=="v5_batch":
                        b.v5(n)
                    else:
                        b.v4(n,arm=="v4_immediate")
                    gas = sum(sum(items) for items in b.gas.values())
                    row.update(deployment=b.deploy, phases=b.gas, total=gas, per_function=gas/n,
                               transactions=sum(map(len,b.gas.values())))
            except Exception as error:
                row["error"] = str(error)
            results.append(row)
            print(arm,n,row.get("per_function","failed"),row.get("error","ok"),file=sys.stderr,flush=True)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", nargs="+", type=Path, help="separate local rehearsal using archived v4 jobs")
    args = parser.parse_args()
    if args.records:
        inputs = v5.archived_inputs([json.loads(path.read_text()) for path in args.records])
        with anvil() as rpc:
            bench = Bench(rpc,5)
            bench.v5(len(args.records),inputs)
            print(json.dumps(dict(rehearsal=True, files=[p.name for p in args.records],
                                  gas=bench.gas,paid_wei=bench.ledger.paid),indent=2))
    else:
        rows = run(PLAN["arms"])
        print(json.dumps(rows,indent=2))
        sys.exit(int(any("error" in row for row in rows)))
