"""Test independent validation, including an isolated local EVM with two voter processes."""
import hashlib
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest
from eth_abi import encode
from eth_account import Account

from quench import anchor, escrow_poller, job, observer

ROOT = Path(__file__).resolve().parents[1]
MATERIAL = ROOT / "examples/jobs/dns_parse"
BREAKER = "0x" + "ab" * 20


def fixture():
    rec = json.loads((ROOT / "docs/jobs/dns_parse.json").read_text())
    rec["bond_txs"] = [tx for label, tx in rec["txs"] if "bonded" in label]
    return rec


def test_independent_validator_refuses_bad_proposals():
    r = fixture()
    p, data = observer.proposal_for(r, "accept(uint256,uint256)", [1, 0])
    state = dict(job_id=1, closed=False, deadline=500, c_hash="0x"+hashlib.sha256(r["c_src"].encode()).hexdigest(),
                 window=60, audit_window=20)
    bond = dict(idx=0, state="Bonded", rust_hash="0x"+r["bonds"]["1"]["rust_sha256"])

    def decide(proposal, b=bond, height=100):
        return observer.evaluate(proposal, MATERIAL, state, b, r["salt"], height, BREAKER)

    assert decide(p) == data
    for bad in [dict(p, action="reject"), dict(p, salt={}), dict(p, rust="changed"), dict(p, examples=[]),
                dict(p, job=3), dict(p, idx=4), dict(p, escrow="0x0")]:
        with pytest.raises(ValueError):
            decide(bad)
    k = r["bonds"]["4"]["killed"]
    p, data = observer.proposal_for(r, "kill()", [1, 1, BREAKER, "0x"+k["hex"], k["cap"]])
    accepted = dict(idx=1, state="Accepted", accepted_at=90, rust_hash="0x"+r["bonds"]["4"]["rust_sha256"])
    assert decide(p, accepted) == data
    for bad in [dict(p, breaker="0x"+"00"*20), dict(p, witness=dict(k, hex="00"))]:
        with pytest.raises(ValueError):
            decide(bad, accepted)
    with pytest.raises(ValueError):
        decide(p, accepted, 150)


def test_wrong_network_never_signs(monkeypatch):
    monkeypatch.setattr(observer, "rpc_number", lambda *args: 1)
    with pytest.raises(ValueError, match="testnet"):
        observer.send_vote(None, "0x")


def redis_fixture(material):
    rust = (material / "reference.rs").read_text()
    examples = job.load_examples((material / "examples.txt").read_text())
    return dict(c_src=(material / "job.c").read_text(), examples=[[d.hex(), cap] for d, cap in examples],
                translations={"1": rust}, bonds={"1": dict(idx=0, rust_sha256=hashlib.sha256(rust.encode()).hexdigest())})


def _local_vote(url, voter, folder, material):
    # Only ephemeral accounts on the private test process. No host wallet files.
    from quench import anchor, observer
    anchor.RPC = url
    anchor.KEYS = folder / "isolated-test-keys.json"
    observer.ESCROW = voter["contract"]
    observer.scan(folder, 0, material, BREAKER, Account.from_key(voter["secret"]))


@pytest.mark.skipif(not shutil.which("anvil") or not shutil.which("forge"), reason="requires Foundry")
@pytest.mark.parametrize("case", ["dns_parse", "redis_crc16"])
@pytest.mark.parametrize("version", [3, 4])
def test_independent_processes_on_local_evm(tmp_path, monkeypatch, version, case):
    import multiprocessing
    subprocess.run(["forge", "build", "--offline"], cwd=ROOT/"contracts", check=True, capture_output=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(["anvil", "--host", "127.0.0.1", "--port", str(port), "--chain-id", "945", "--silent"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        monkeypatch.setattr(anchor, "RPC", url)
        for _ in range(100):
            if proc.poll() is not None:
                pytest.fail("temporary EVM unavailable")
            try:
                anchor._rpc("web3_clientVersion", [])
                break
            except OSError:
                time.sleep(.1)
        _exercise(tmp_path, url, monkeypatch, multiprocessing.get_context("spawn"), version, MATERIAL.parent / case)
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _exercise(folder, url, monkeypatch, ctx, version, material):
    rpc = anchor._rpc
    owner = rpc("eth_accounts", [])[0]
    def artifact(src, name):
        return json.loads((ROOT/"contracts/out"/src/f"{name}.json").read_text())

    def send(data, to=None, value=0, sender=owner):
        tx = {"from":sender, "data":data, "gas":hex(8000000), "value":hex(value)}
        if to:
            tx["to"] = to
        h = rpc("eth_sendTransaction", [tx])
        for _ in range(100):
            r = anchor.read_transaction(h, receipt=True)
            if r:
                break
            time.sleep(.05)
        assert r and r["status"] == "0x1"
        return r

    def configure(to, signature, types, args):
        send(escrow_poller._sel(signature) + encode(types, args).hex(), to)

    meta, lookup, stake = [f"0x{n:040x}" for n in (0x802,0x806,0x805)]
    for addr, name in zip([meta,lookup,stake], ["MockMetagraph","MockUidLookup","MockStaking"]):
        rpc("anvil_setCode",[addr, artifact("QuenchEscrow.t.sol",name)["deployedBytecode"]["object"]])
    rec = fixture() if material == MATERIAL else redis_fixture(material)
    if version == 4:
        return _exercise_v4(send, configure, artifact, meta, lookup, material, rec)
    creation = artifact("QuenchEscrow.sol","QuenchEscrow")["bytecode"]["object"]
    args = encode(["uint16","uint256","bytes32","uint8"],[692,10**16,bytes(32),2])
    contract = send(creation+args.hex())["contractAddress"]
    monkeypatch.setattr(observer, "ESCROW", contract)
    voters = []
    for uid in (0,3):
        account = Account.create()
        voters.append(dict(contract=contract,secret=bytes(account.key)))
        rpc("anvil_setBalance",[account.address,hex(10**18)])
        configure(meta,"set(uint16,bool)",["uint16","bool"],[uid,True])
        configure(lookup,"set(address,uint16)",["address","uint16"],[account.address,uid])
    rec.update(job=0, escrow=contract, bond_txs=[])
    c_hash = hashlib.sha256(rec["c_src"].encode()).digest()
    send(escrow_poller._sel("postJobWithAudit(bytes32,uint32,uint32,uint64)") +
         encode(["bytes32","uint32","uint32","uint64"],[c_hash,60,20,5000]).hex(),contract,3*10**16)
    for uid in sorted(rec["bonds"]):
        h = bytes.fromhex(rec["bonds"][uid]["rust_sha256"])
        r = send(escrow_poller._sel("bond(uint256,bytes32)") + encode(["uint256","bytes32"],[0,h]).hex(),
                 contract,10**16)
        rec["bond_txs"].append(r["transactionHash"])
    rpc("evm_mine",[])
    rec["salt"] = observer.bond_salt(0,rec["bond_txs"])

    def vote(action, args, valid=True):
        p, data = observer.proposal_for(rec, action, args)
        k = observer.request_id(p)
        observer.atomic(folder/f"{k}.request",p)
        for i, voter in enumerate(voters):
            worker = ctx.Process(target=_local_vote,args=(url,voter,folder,material))
            worker.start()
            worker.join(timeout=30)
            if worker.is_alive():
                worker.kill()
                pytest.fail("validator stalled")
            assert worker.exitcode == 0
            assert len(list(folder.glob(f"{k}.*.vote"))) == (i+1 if valid else 0)
            if i == 0:
                expected = "Bonded" if action == "accept" else "Accepted"
                assert escrow_poller.read_bond(contract,0,args[1])["state"] == expected
        if valid:
            assert [uid for uid, _ in observer.collect(folder,p,data,timeout=5)] == [0,3]

    vote("accept",[0,0])
    if "4" in rec["bonds"]:
        vote("accept",[0,1])
        vote("kill",[0,1,BREAKER,"0x00",64],False)
        kill = rec["bonds"]["4"]["killed"]
        vote("kill",[0,1,BREAKER,"0x"+kill["hex"],kill["cap"]])
        assert escrow_poller.read_bond(contract,0,1)["state"] == "Killed"
    rpc("anvil_mine",[hex(81)])
    send(escrow_poller._sel("close(uint256)") + encode(["uint256"],[0]).hex(),contract)
    assert escrow_poller.read_bond(contract,0,0)["state"] == "Survived"


def _exercise_v4(send, configure, artifact, meta, lookup, material, rec):
    from quench import build, coverage, judge
    import secrets
    rpc = anchor._rpc
    owner, miner, breaker, a, b = rpc("eth_accounts", [])[:5]
    for uid, account in enumerate([miner, breaker, a, b], 1):
        configure(lookup, "set(address,uint16)", ["address", "uint16"], [account, uid])
        configure(meta, "set(uint16,bool)", ["uint16", "bool"], [uid, True])
        if uid <= 2:
            configure(meta, "setMiner(uint16,uint8,bool,bytes32)", ["uint16", "uint8", "bool", "bytes32"],
                      [uid, uid, False, uid.to_bytes(32, "big")])
    bytecode = artifact("QuenchEscrowV4.sol", "QuenchEscrowV4")["bytecode"]["object"]
    args = encode(["uint16", "uint256", "bytes32", "uint8"], [692, 10**16, bytes(32), 2])
    contract = send(bytecode + args.hex())["contractAddress"]

    def tx(sender, sig, values, value=0):
        types = sig.split("(")[1][:-1]
        payload = encode(types.split(",") if types else [], values)
        return send(escrow_poller._sel(sig) + payload.hex(), contract, value, sender)

    def credit(who):
        data = escrow_poller._sel("claimable(address)") + encode(["address"], [who]).hex()
        return int(escrow_poller._eth_call(contract, data), 16)

    c, rust = rec["c_src"], rec["translations"]["1"]
    source_hash = hashlib.sha256(rust.encode()).digest()
    tx(owner, "postJobWithAudit(bytes32,uint32,uint32,uint64)", [hashlib.sha256(c.encode()).digest(), 60, 20, 5], 3*10**16)
    nonce = secrets.token_bytes(32)
    commitment = coverage.bond_commitment(945, contract, 0, miner, source_hash, nonce)
    tx(miner, "bond(uint256,bytes32)", [0, commitment], 10**16)
    rpc("anvil_mine", ["0x4"])
    tx(miner, "disclose(uint256,uint256,bytes32,bytes32)", [0, 0, source_hash, nonce])
    rpc("anvil_mine", ["0x20"])
    salt = rpc("eth_getBlockByNumber", ["latest", False])["hash"]
    examples = job.load_examples((material / "examples.txt").read_text())
    for voter in (a, b):
        cases = job.hidden_tests(c, examples, salt)
        assert len(cases) == job.HIDDEN_TESTS
        gate, fail = job.run_tests(c, rust, cases)
        assert gate.code == judge.ACCEPTED and not fail
        digest = hashlib.sha256(build.compile_rust(rust)).digest()
        tx(voter, "acceptModule(uint256,uint256,bytes32)", [0, 0, digest])
    start = escrow_poller.read_bond(contract, 0, 0)["accepted_at"]
    assert start > 0
    rpc("anvil_mine", [hex(60)])
    if material == MATERIAL:
        canary = rec["translations"]["4"]
        kill = rec["bonds"]["4"]["killed"]
    else:
        # Negative control for the byte-order convention, separate from the paid translation.
        canary = rust.replace("to_be_bytes()", "to_le_bytes()")
        kill = dict(hex=b"123456789".hex(), cap=2)
    for voter in (a, b):
        root, payees = coverage.job_slate(
            chain_id=945, escrow=contract, job_id=0, idx=0, c_src=c, start=start, end=start+60,
            registry={2: breaker}, excluded=[miner, owner],
            rounds=[dict(uid=2, block=start+1, canary=canary, hex=kill["hex"], cap=kill["cap"])])
        tx(voter, "attestCoverage(uint256,uint256,bytes32,address[])", [0, 0, root, payees])
    rpc("anvil_mine", [hex(20)])
    tx(owner, "close(uint256)", [0])
    assert escrow_poller.read_bond(contract, 0, 0)["state"] == "Survived"
    assert credit(breaker) == 6 * 10**15
    assert credit(miner) == 34 * 10**15  # mock stake takes no funds
    for who in (miner, breaker):
        tx(who, "withdraw()", [])
        assert credit(who) == 0
    assert int(rpc("eth_getBalance", [contract, "latest"]), 16) == 0
