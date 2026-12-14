"""Replay the single-translator, single-breaker v4 Redis coverage demonstration."""
import hashlib
import json
from types import SimpleNamespace

from bittensor_core import Keypair
from eth_abi import encode, decode
from eth_utils import keccak

from . import anchor, build, coverage, escrow_poller as ep, job, judge, protocol, round as rnd

ESCROW = "0x6b053b56c96517d084aD501354D75C7b25d5Ce01"
RUNTIME = "a83d8c1f3e0d046f126e9c0110d74b667d3207dbad5eb84972a758cf1332cd82"
CALLER = "5HornmZmo8XYpf1p6fS4SpA6tcDd4nNHiEbJWd5moNdPMSHo"
TRANSLATOR = "5ERRFJzw1s8YkwhKrLXEEff54G8THUREMEvCjJWTBc9oz3RM"
BREAKER = "5D7gKpsoN756Hnku5i2aJMDNCP33fivLNPDiLdDXRfXzmzbn"
FEE, BOND = 3 * 10**16, 10**16
WINDOW, AUDIT, TTL = 60, 20, 12


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(text):
    return hashlib.sha256(text.encode()).digest()


def exchange(t, path, miner, caller=CALLER):
    """Historical signatures use the recorded timestamps, without the live freshness gate."""
    require(t["path"] == path, "unexpected route")
    context = protocol.response_context(path, caller, t["request"].encode())
    for name, signer, domain in (("request", caller, path), ("response", miner, context)):
        headers = t[name + "_headers"]
        msg = protocol._msg(t[name].encode(), headers["X-Ts"], domain)
        require(headers["X-Hotkey"] == signer and
                Keypair(ss58_address=signer).verify(msg, bytes.fromhex(headers["X-Sig"])), "bad archived signature")
    return json.loads(t["request"])["payload"], json.loads(t["response"])


def validate_evidence(r):
    c, rust = r["c_src"], r["rust"]
    require(r["escrow"] == ESCROW and r["job"] == 0 and r["task"] == f"v4:945:{ESCROW}:0", "wrong job")
    require(sha(c).hex() == "15dbeb1e6dad075bf21ede35ae25c6f28265be3a3cce7b23db5f17c8e8a7409d"
            and sha(r["examples"]).hex() == "9bc219221dbdc98ae14f9b825fdaf24306545f6e423db53cecdddbaae50a216a",
            "Redis inputs changed")
    req, reply = exchange(r["commit"], "/commit", TRANSLATOR)
    require(req == dict(task_id=r["task"], c_src=c) and
            reply["commit"] == protocol.commitment(rust, TRANSLATOR, r["task"]), "commitment mismatch")
    req, reply = exchange(r["reveal"], "/reveal", TRANSLATOR)
    require(req == dict(task_id=r["task"]) and reply["rust"] == rust, "reveal mismatch")
    ex = job.load_examples(r["examples"])
    cases = job.hidden_tests(c, ex, r["salt"]["hash"])
    gate, fail = job.run_tests(c, rust, cases)
    require(len(cases) == 400 and gate.code == judge.ACCEPTED and not fail, "admission failed")
    paid = build.compile_rust(rust)
    require(hashlib.sha256(paid).hexdigest() == r["module"], "wrong compiled module")
    c_wasm = build.compile_c(c)
    start, end = r["start"], r["start"] + WINDOW
    evidence = []
    previous = start - 1
    for attempt in r["attempts"]:
        n = attempt["block"]
        require(previous < n < end, "unexpected round height")
        previous = n
        if "transcript" not in attempt:
            require("error" in attempt and not attempt.get("covered"), "missing response")
            continue
        req, reply = exchange(attempt["transcript"], "/break", BREAKER)
        item, = req["jobs"]
        targets = item["targets"]
        require(item["task_id"] == r["task"] and item["c_src"] == c and
                item["examples"] == [[d.hex(), cap] for d, cap in ex] and len(targets) == 2 and
                list(targets.values()).count(rust) == 1, "wrong breaker material")
        canary = next(t for t in targets.values() if t != rust)
        public, _ = rnd.blind({"paid":rust, "control":canary}, req["block_hash"])
        require(public == targets and attempt["returned"] >= n, "wrong blinded assignment")
        covered = False
        for w in reply["witnesses"]:
            src = targets[w["target"]]
            cap, data = w["cap"], bytes.fromhex(w["hex"])
            require(type(cap) is int and 0 <= cap <= 4096 and len(data) <= 4096, "bad input bounds")
            v = judge.check_witness(c_wasm, build.compile_rust(src), data, cap)
            if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                require(src != rust, "paid translation diverged")
                if not covered and attempt["returned"] < end:
                    evidence.append(dict(uid=2, block=n, canary=src, hex=data.hex(), cap=cap))
                    covered = True
        require(bool(attempt.get("covered")) == covered, "coverage mismatch")
    require(evidence and evidence == r["rounds"], "wrong canary evidence")
    addresses = r["addresses"]
    root, _ = coverage.job_slate(chain_id=945, escrow=ESCROW, job_id=0, idx=0, c_src=c,
                                  start=start, end=end, registry={2:addresses["breaker"]},
                                  excluded=[a for k,a in addresses.items() if k != "breaker"], rounds=evidence)
    require("0x"+root.hex() == r["coverage"], "wrong coverage root")
    hits = rnd.audit([dict(id="0:1", task_id=r["task"], rust=rust)], {r["task"]:SimpleNamespace(c_src=c)},
                     r["salt"]["hash"], corpus=ex)
    require(not hits and r["audit"] == {} and r["state"] == "Survived" and "kill" not in r, "audit failed")
    return len(evidence)


def expected_calls(r):
    """Exact testnet transactions in order, including the two distinct votes per action."""
    a = r["addresses"]
    require(len({addr.lower() for addr in a.values()}) == 5, "role address overlap")
    source, nonce = sha(r["rust"]), bytes.fromhex(r["nonce"])
    commit = coverage.bond_commitment(945, ESCROW, 0, a["translator"], source, nonce)
    yield "post", "customer", FEE, "postJobWithAudit(bytes32,uint32,uint32,uint64)", [sha(r["c_src"]), WINDOW, AUDIT, TTL]
    yield "bond", "translator", BOND, "bond(uint256,bytes32)", [0, commit]
    yield "disclose", "translator", 0, "disclose(uint256,uint256,bytes32,bytes32)", [0, 0, source, nonce]
    for role in ("validator","validator_b"):
        yield "accept-"+role, role, 0, "acceptModule(uint256,uint256,bytes32)", [0,0,bytes.fromhex(r["module"])]
    for role in ("validator","validator_b"):
        yield "coverage-"+role, role, 0, "attestCoverage(uint256,uint256,bytes32,address[])", [
            0,0,bytes.fromhex(r["coverage"][2:]),[a["breaker"]]]
    yield "close", "customer", 0, "close(uint256)", [0]
    for role in ("translator","breaker"):
        yield "withdraw-"+role, role, 0, "withdraw()", []


def check_chain(r):
    require(int(anchor._rpc("eth_chainId", []), 16) == 945, "wrong chain")
    code = anchor._rpc("eth_getCode", [ESCROW,"latest"])
    require(keccak(hexstr=code).hex() == RUNTIME, "unexpected escrow bytecode")
    j = ep.read_job(ESCROW,0)
    b = ep.read_bond(ESCROW,0,0)
    require(j["closed"] and j["fee_wei"] == FEE and j["c_hash"] == "0x"+sha(r["c_src"]).hex() and
            j["window"] == WINDOW and j["audit_window"] == AUDIT, "job mismatch")
    require(b["state"] == "Survived" and b["amount_wei"] == BOND and b["accepted_at"] == r["start"] and
            b["rust_hash"] == "0x"+sha(r["rust"]).hex(), "bond mismatch")
    require(r["salt"]["block"] == j["deadline"] + 32, "wrong review block")
    require(ep._eth_call(ESCROW,ep._sel("coverageRoot(uint256)")+ep._u256(0)) == r["coverage"], "coverage root mismatch")
    for n, h in [(r["salt"]["block"],r["salt"]["hash"])] + [
            (row["block"],json.loads(row["transcript"]["request"])["payload"]["block_hash"])
            for row in r["attempts"] if "transcript" in row]:
        require(anchor._rpc("eth_getBlockByNumber",[hex(n),False])["hash"] == h, "block hash mismatch")
    addresses = r["addresses"]
    funding_receipt = anchor.read_transaction(r["txs"]["fund"], receipt=True)
    require(funding_receipt and funding_receipt["status"] == "0x1" and
            funding_receipt["transactionHash"] == r["txs"]["fund"], "funding receipt")
    funding_gas = int(funding_receipt["gasUsed"],16) * int(funding_receipt["effectiveGasPrice"],16)
    funding = anchor.read_transaction(r["txs"]["fund"])
    require(funding and funding["from"].lower() == addresses["breaker"].lower() and
            funding["to"].lower() == addresses["customer"].lower() and
            int(funding["value"],16) == 35 * 10**15 and funding["input"] == "0x", "incorrect funding transfer")
    previous = (int(funding["blockNumber"],16),int(funding["transactionIndex"],16))
    expected = list(expected_calls(r))
    require(set(r["txs"]) == {name for name,*_ in expected} | {"fund"}, "unexpected transaction list")
    paid, votes, pools, closes = {}, [], [], []
    job_gas = 0
    events = {
        "Withdrawn(address,uint256)": "withdraw", "Attested(bytes32,uint16,uint8)": "vote",
        "CoveragePaid(uint256,uint256,uint256)": "pool", "Closed(uint256,uint256,uint256,uint256)": "close"
    }
    topics = {"0x"+keccak(text=sig).hex():name for sig,name in events.items()}
    for name, role, value, sig, args in expected:
        h = r["txs"][name]
        receipt = anchor.read_transaction(h, receipt=True)
        tx = anchor.read_transaction(h)
        types = sig.split("(")[1][:-1]
        data = ep._sel(sig)+encode(types.split(",") if types else [],args).hex()
        require(tx and tx["hash"] == h and tx["input"].lower() == data.lower() and
                int(tx["value"],16) == value and tx["from"].lower() == addresses[role].lower() and
                tx["to"].lower() == ESCROW.lower(), f"{name} call mismatch")
        require(receipt and receipt["status"] == "0x1" and receipt["transactionHash"] == h, f"{name} receipt")
        job_gas += int(receipt["gasUsed"],16) * int(receipt["effectiveGasPrice"],16)
        pos = int(receipt["blockNumber"],16),int(receipt["transactionIndex"],16)
        require(pos > previous, "wrong transaction order")
        previous = pos
        n = pos[0]
        if name == "post":
            require(n + TTL == j["deadline"], "bond deadline changed")
        if name == "disclose":
            require(j["deadline"] <= n < r["salt"]["block"], "disclosure out of phase")
        if name == "accept-validator_b":
            require(n == r["start"], "wrong acceptance block")
        if name.startswith("coverage-"):
            require(r["start"] + WINDOW <= n < r["start"] + WINDOW + AUDIT, "coverage out of phase")
        if name == "close":
            require(n >= r["start"] + WINDOW + AUDIT, "early close")
        for log in receipt["logs"]:
            if log["address"].lower() != ESCROW.lower():
                continue
            kind = topics.get(log["topics"][0])
            if not kind:
                continue
            topic = log["topics"][1]
            raw = bytes.fromhex(log["data"][2:])
            if kind == "withdraw":
                who = "0x"+topic[-40:]
                require(who not in paid and who.lower() == addresses[role].lower(), "wrong payee")
                paid[who.lower()] = decode(["uint256"],raw)[0]
            elif kind == "vote":
                votes.append((topic,*decode(["uint16","uint8"],raw)))
            else:
                require(int(topic,16) == 0, "wrong job event")
                if kind == "pool":
                    pools.append(decode(["uint256"]*2, raw))
                elif kind == "close":
                    closes.append(decode(["uint256"]*3,raw))
    require([(u,c) for _,u,c in votes] == [(0,1),(3,2)]*2 and
            votes[0][0]==votes[1][0]!=votes[2][0]==votes[3][0], "wrong quorum events")
    require(pools == [(FEE//5,0)] and len(closes)==1, "wrong coverage pool")
    survivors, share, staked = closes[0]
    require(survivors == 1 and staked <= FEE//10 and share + staked + FEE//5 == FEE, "fee split mismatch")
    require(r["escrow_balance"] == 0, "unexpected recorded residual balance")
    require(paid == {addresses["translator"].lower():BOND+share,addresses["breaker"].lower():FEE//5},
            "wrong withdrawal amounts")
    return (f"{len(expected)} escrow receipts, 4 votes, 2 withdrawals, {staked} wei staked, "
            f"{job_gas} wei job gas, {funding_gas} wei transfer gas")


def check(record, anchored=False):
    try:
        n = validate_evidence(record)
        results = [("signed translation, 400 cases and audit",True,"Redis CRC16"),
                   ("signed breaker evidence",True,f"{n} verified control responses")]
        if anchored:
            results.append(("testnet v4 settlement",True,check_chain(record)))
        return results
    except (KeyError, ValueError, TypeError, RuntimeError, OSError, IndexError, build.CompileError) as exc:
        return [("v4 verification",False,str(exc))]
