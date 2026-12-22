"""Fixed DNS migration pilot. Default is a disposable local rehearsal.
The testnet command can only resume the pinned V5 deployment, never fund a new trial.
"""

import argparse
import fcntl
import json
from pathlib import Path
import secrets
import sys
import time

from eth_abi import decode, encode
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_checksum_address

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import anchor, coverage, dns_batch as dns, observer, protocol, v4_votes, v5
from quench.v4_jobs import require
from scripts import v4_live, v4_testnet
from scripts.v4_rehearse import anvil, artifact
from scripts.settlement_gas import Bench

FOLDER = ROOT / ".cache/v5-dns"
GAS_LIMIT = 125 * 10**15
FUND = 4 * 10**15
ROSTER = json.loads((ROOT / "examples/jobs/v4-roster.json").read_text())
ADDRESSES = dict(
    customer=ROSTER["customer"],
    translator=ROSTER["translators"][0]["address"],
    breaker=ROSTER["breakers"][0]["address"],
    breaker2=ROSTER["breakers"][1]["address"],
    validator=ROSTER["validators"][0]["address"],
    validator_b=ROSTER["validators"][1]["address"],
)
STAKE = json.loads((ROOT / "docs/v4-testnet.json").read_text())["stake_hotkey"]


def creation(version="5"):
    if version == "5.1":
        artifact_code = artifact("QuenchEscrowV51.sol", "QuenchEscrowV51", "bytecode")
        args = encode(
            ["uint16", "uint256", "bytes32", "uint8", "uint64"],
            [692, dns.BOND, bytes.fromhex(STAKE[2:]), 2, 2_100_000],
        )
        return artifact_code + args.hex()
    require(version == "5", "unknown escrow version")
    code = artifact("QuenchEscrowV5.sol", "QuenchEscrowV5", "bytecode")
    return (
        code
        + encode(
            ["uint16", "uint256", "bytes32", "uint8"], [692, dns.BOND, bytes.fromhex(STAKE[2:]), 2]
        ).hex()
    )


def unpack(raw, types):
    return decode(types.split(","), bytes.fromhex(raw[2:]))


def call(rpc, addr, sig, *args):
    return rpc("eth_call", [{"to": addr, "data": v5.encode_call(sig, *args)}, "latest"])


def height(rpc):
    return int(rpc("eth_blockNumber", []), 16)


def block_hash(rpc, n):
    return rpc("eth_getBlockByNumber", [hex(n), False])["hash"]


def roles(rpc):
    require(anchor.RPC == v4_live.RPC and int(rpc("eth_chainId", []), 16) == 945, "testnet only")
    require(call(rpc, v4_live.ESCROW, "stakeHotkey()") == STAKE, "stake hotkey changed")
    for role, uid, kind in (
        ("translator", 1, 1),
        ("breaker", 2, 2),
        ("breaker2", 5, 2),
        ("validator", 0, 0),
        ("validator_b", 3, 0),
    ):
        addr = ADDRESSES[role]
        args = ("minerUid(address,uint8)", addr, kind) if kind else ("validatorUid(address)", addr)
        require(int(call(rpc, v4_live.ESCROW, *args), 16) == uid, "role changed: " + role)


def live_peers():
    p = {
        "participants": [dict(role="validator", **m) for m in ROSTER["validators"]]
        + [dict(role="breaker", **m) for m in ROSTER["breakers"]]
    }
    return v4_live.peers(p, 3, "quench-ops", "validator")


def preflight():
    rpc = v4_live.read
    roles(rpc)
    for role, addr in ADDRESSES.items():
        require(v4_live.wallet(role).address == addr, "unexpected wallet")
        print(role, "balance wei", int(rpc("eth_getBalance", [addr, "latest"]), 16), flush=True)
    estimate = int(rpc("eth_estimateGas", [{"from": ADDRESSES["breaker"], "data": creation()}]), 16)
    price = int(rpc("eth_gasPrice", []), 16)
    require(price <= 10**10 and estimate * price < 36 * 10**15, "deployment price changed")
    caller, peers = live_peers()
    for uid, (url, hk) in peers.items():
        protocol.call(url, "/break", {"jobs": [], "budget_s": 1}, caller, hk, timeout=20)
        print("signed readiness from", uid, flush=True)
    print("deployment estimate wei", estimate * price, flush=True)


class Live:
    chain = 945
    gas_limit = GAS_LIMIT
    version = "5"
    rpc = staticmethod(v4_live.read)

    def __init__(self):
        roles(self.rpc)
        self.addresses = ADDRESSES
        self.path = FOLDER / "state.json"
        if not self.path.is_file():
            raise ValueError("published deployment already exists, original resume journal required")
        self.state = json.loads(self.path.read_text())
        from quench.v5_cert import DEPLOYMENT

        require(
            self.state.get("escrow") == DEPLOYMENT["escrow"]
            and self.state["transactions"]["deploy"]["hash"] == DEPLOYMENT["transaction"]
            and keccak(hexstr=creation()).hex() == DEPLOYMENT["creation_keccak256"],
            "unexpected deployment",
        )
        self.receipts = {}
        self.cost = 0

    def save(self):
        observer.atomic(self.path, self.state)

    def validate_intent(self, label, role, target, value, payload):
        from quench.v5_cert import STEPS, PAYER, VALUES, ESCROW

        destination = self.addresses["customer"] if label == "fund" else ESCROW
        require(
            label in STEPS[1:]
            and PAYER[label] == role
            and target == destination
            and value == VALUES.get(label, 0),
            "unexpected transfer",
        )

    def send(self, label, role, target, payload, value=0):
        require(int(self.rpc("eth_chainId", []), 16) == 945, "wrong chain")
        sender = self.addresses[role]
        entries = self.state["transactions"]
        request = dict(sender=sender, target=target, value=value, data_hash=keccak(hexstr=payload).hex())
        if label not in entries:
            self.validate_intent(label, role, target, value, payload)
            require(len(entries) == len(self.receipts), "unreconciled transaction")
            tx = {"data": payload, "value": hex(value), "from": sender}
            if target:
                tx["to"] = target
            estimate = int(self.rpc("eth_estimateGas", [tx]), 16)
            price = int(self.rpc("eth_gasPrice", []), 16)
            # The testnet close has a large estimate. Confirm its exact padded gas
            # budget by simulation, leaving room for the three withdrawals.
            gas = estimate * (102 if label == "close" and self.version == "5" else 120) // 100
            if label in ("close", "flush"):
                require(self.cost + (gas + 180000) * price <= self.gas_limit, "withdrawal reserve")
                require(self.rpc("eth_call", [dict(tx, gas=hex(gas)), "latest"]) == "0x", "close failed")
            require(
                price <= 10**10 and self.cost + gas * price <= self.gas_limit, "testnet gas ceiling exceeded"
            )
            require(
                int(self.rpc("eth_getBalance", [sender, "latest"]), 16) >= gas * price + value,
                f"insufficient test TAO for {label}",
            )
            account = v4_live.wallet(role)
            require(account.address == sender, "wrong signer")
            nonce = int(self.rpc("eth_getTransactionCount", [sender, "pending"]), 16)
            params = dict(chainId=945, nonce=nonce, gas=gas, gasPrice=price, data=payload, value=value)
            if target:
                params["to"] = target
            signed = account.sign_transaction(params)
            h = "0x" + signed.hash.hex()
            entries[label] = dict(request=request, hash=h)
            self.save()
            print("Sending", label, h, flush=True)
            require(
                anchor._rpc("eth_sendRawTransaction", ["0x" + signed.raw_transaction.hex()], timeout=60) == h,
                "broadcast hash mismatch",
            )
        require(entries[label]["request"] == request, "journal mismatch: " + label)
        if label in self.receipts:
            return self.receipts[label]
        receipt = v4_testnet.receipt(entries[label]["hash"])
        self.receipts[label] = receipt
        self.cost += int(receipt["gasUsed"], 16) * int(receipt["effectiveGasPrice"], 16)
        print("Confirmed", label, int(receipt["blockNumber"], 16), "gas cost so far", self.cost, flush=True)
        return receipt

    def deploy(self):
        sender = self.addresses["breaker"]
        runtime = self.rpc("eth_call", [{"from": sender, "data": creation(self.version)}, "latest"])
        require(len(runtime) > 2, "no runtime")
        receipt = self.send("deploy", "breaker", None, creation(self.version))
        addr = to_checksum_address(receipt["contractAddress"])
        require(self.rpc("eth_getCode", [addr, "latest"]) == runtime, "runtime mismatch")
        for sig, expected in [
            ("netuid()", 692),
            ("minBond()", dns.BOND),
            ("quorum()", 2),
            ("REVIEW()", 32),
            ("DISCLOSURE()", 32),
            ("stakeHotkey()", int(STAKE, 16)),
        ]:
            require(int(call(self.rpc, addr, sig), 16) == expected, sig)
        self.state.update(escrow=addr, runtime=keccak(hexstr=runtime).hex())
        self.save()

    def wait(self, n):
        print("Waiting for block", n, flush=True)
        while height(self.rpc) < n:
            time.sleep(8)


class Local:
    chain = 31337

    def __init__(self, rpc, *, bench=None):
        self.rpc = rpc
        b = self.bench = bench or Bench(rpc, 5)
        self.addresses = dict(
            customer=b.owner,
            translator=b.miner,
            breaker=b.b1,
            breaker2=b.b2,
            validator=b.v1,
            validator_b=b.v2,
        )
        self.state = dict(escrow=b.escrow, transactions={})
        self.receipts = {}

    def save(self):
        pass

    def send(self, label, role, target, payload, value=0):
        r = self.bench.send(self.addresses[role], target, payload, value, label)
        self.receipts[label] = r
        self.state["transactions"][label] = dict(hash=r["transactionHash"])
        return r

    def wait(self, n):
        self.bench.mine(max(n - height(self.rpc), 1))


def local_reply(caller, peer, payload):
    from scripts.v4_signed import example_breaker

    body = json.dumps({"nonce": secrets.token_hex(32), "payload": payload}).encode()
    reply = json.dumps(example_breaker(None, payload)).encode()
    context = protocol.response_context("/break", caller.ss58_address, body)
    return dict(
        path="/break",
        request=body.decode(),
        response=reply.decode(),
        request_headers=protocol.sign_headers(caller, body, "/break"),
        response_headers=protocol.sign_headers(peer, reply, context),
    )


def collect(chain, items):
    from bittensor_core import Keypair

    s = chain.state
    if chain.chain == 945:
        caller, endpoints = live_peers()
        hotkeys = {str(uid): hk for uid, (_, hk) in endpoints.items()}
    else:
        caller = Keypair.create_from_uri("//LocalCaller")
        miners = {uid: Keypair.create_from_uri("//LocalBreaker" + uid) for uid in ("2", "5")}
        hotkeys = {uid: kp.ss58_address for uid, kp in miners.items()}
    s.update(caller=caller.ss58_address, hotkeys=hotkeys)
    for i, (c, rust, examples) in enumerate(items):
        proofs = s.setdefault("responses", {}).setdefault(str(i), {})
        task = dns.task_id(chain.chain, s["escrow"], s["batch"], i)
        for uid, hk in hotkeys.items():
            if uid in proofs:
                continue
            block = height(chain.rpc)
            require(block < s["end"] - 3, "break window ending")
            h = block_hash(chain.rpc, block)
            req, _ = v4_votes.assignment(task, c, examples, rust, dns.CONTROL, h)
            if chain.chain == 945:
                transcript = {}
                protocol.call(
                    endpoints[int(uid)][0], "/break", req, caller, hk, timeout=50, transcript=transcript
                )
            else:
                transcript = local_reply(caller, miners[uid], req)
            result = v4_votes.check_response(
                transcript, s["caller"], hk, task, c, examples, rust, dns.CONTROL, h
            )
            proofs[uid] = dict(block=block, block_hash=h, returned=height(chain.rpc), transcript=transcript)
            chain.save()
            print("Signed response", dns.NAMES[i], uid, list(result), flush=True)
    s["evidence"] = dns.coverage(items, s).hex()
    chain.save()


def onchain_action(rpc, s, addresses, stage):
    """Each reviewer checks the fixed crate, chain terms, disclosure and test seed."""
    items = dns.material()
    c, rust = dns.roots(items)
    contract, batch = s["escrow"], s["batch"]
    raw = call(rpc, contract, "batches(uint256)", batch)
    terms = unpack(raw, "address,uint48,uint8,uint8,uint128,uint32,uint32,uint32,uint32,bytes32")
    require(
        terms
        == (addresses["customer"].lower(), s["deadline"], 3, 1, dns.FEE, dns.WINDOW, dns.AUDIT, 0, 0, c),
        "batch differs from approved DNS profile",
    )
    raw = call(rpc, contract, "bonds(uint256,uint8)", batch, 0)
    mask = 0 if stage == "review" else dns.MASK
    require(
        unpack(raw, "address,uint32,uint32,bool,bytes32")
        == (addresses["translator"].lower(), mask, mask, True, rust),
        "unexpected bond state",
    )
    receipt = rpc("eth_getTransactionReceipt", [s["transactions"]["bond"]["hash"]])
    require(
        receipt["status"] == "0x1"
        and receipt["blockHash"] == s["salt"]
        and receipt["to"].lower() == contract.lower()
        and receipt["from"].lower() == addresses["translator"].lower(),
        "invalid bond salt",
    )
    modules = dns.review(items, s["salt"])
    if stage == "review":
        return v5.review_action(c, rust, dns.MASK, modules)
    require(stage == "coverage" and s["end"] == s["deadline"] + 64 + dns.WINDOW, "bad window")
    review = rpc("eth_getTransactionReceipt", [s["transactions"]["review"]["hash"]])
    require(
        review["status"] == "0x1"
        and int(review["blockNumber"], 16) == s["review_block"]
        and review["to"].lower() == contract.lower(),
        "review not confirmed",
    )
    if s["chain_id"] == 945:
        from bittensor_core import Keypair

        for uid, expected in [(3, s["caller"]), (2, s["hotkeys"]["2"]), (5, s["hotkeys"]["5"])]:
            raw = call(rpc, v4_live.META, "getHotkey(uint16,uint16)", 692, uid)
            require(
                bytes.fromhex(raw[2:]) == bytes(Keypair(ss58_address=expected).public_key), "wrong hotkey"
            )
    for n, h in {(e["block"], e["block_hash"]) for group in s["responses"].values() for e in group.values()}:
        require(block_hash(rpc, n) == h, "unanchored breaker assignment")
    evidence = dns.coverage(items, s)
    require(evidence.hex() == s["evidence"], "coverage mismatch")
    dns.audit(items, s["salt"])
    payees = sorted([addresses["breaker"], addresses["breaker2"]], key=lambda a: int(a, 16))
    identities = [bytes.fromhex(call(rpc, contract, "breakerIdentity(address)", a)[2:]) for a in payees]
    return v5.coverage_action(dns.MASK, evidence, payees, identities)


def sign_live(role, state, stage):
    """Each local voter independently recomputes the ballot. Only the signature is returned."""
    rpc = v4_live.read
    require(role in ("validator", "validator_b") and state["chain_id"] == 945, "testnet validators only")
    roles(rpc)
    contract = state["escrow"]
    deployment = rpc("eth_getTransactionReceipt", [state["transactions"]["deploy"]["hash"]])
    require(
        deployment["contractAddress"].lower() == contract.lower() and deployment["status"] == "0x1",
        "wrong deployment",
    )
    version = state.get("version", "5")
    reference = rpc("eth_call", [{"from": ADDRESSES["breaker"], "data": creation(version)}, "latest"])
    require(
        rpc("eth_getCode", [contract, "latest"]) == reference and len(reference) > 2, "unexpected runtime"
    )
    action = onchain_action(rpc, state, ADDRESSES, stage)
    account = v4_live.wallet(role)
    require(account.address == ADDRESSES[role], "voter address changed")
    identity = bytes.fromhex(call(rpc, contract, "voterIdentity(address)", account.address)[2:])
    message = v5.ballot(945, contract, state["batch"], 0, action, identity, version=version)
    signed = account.sign_message(encode_typed_data(full_message=message))
    return account.address, message, bytes(signed.signature)


def signatures(chain, stage, action):
    s = chain.state
    if stage not in s.setdefault("votes", {}):
        if chain.chain == 31337:
            require(action == onchain_action(chain.rpc, s, chain.addresses, stage), "wrong local action")
            votes = chain.bench.signatures(action, s["batch"])
        else:
            import multiprocessing
            from concurrent.futures import ProcessPoolExecutor

            with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
                futures = [pool.submit(sign_live, role, s, stage) for role in ("validator", "validator_b")]
                signed = [f.result() for f in futures]
            require(
                all(m["message"]["action"] == "0x" + action.hex() for _, m, _ in signed), "voter disagreement"
            )
            votes = v5.quorum(signed)
        s["votes"][stage] = [[a, v, r.hex(), t.hex()] for a, v, r, t in votes]
        chain.save()
    return [(a, v, bytes.fromhex(r), bytes.fromhex(t)) for a, v, r, t in s["votes"][stage]]


def settle(chain):
    s = chain.state
    items = dns.material()
    c, rust = dns.roots(items)
    contract = s["escrow"]
    s.update(chain_id=chain.chain, c_root=c.hex(), rust_root=rust.hex())
    if "nonce" not in s:
        s["nonce"] = secrets.token_hex(32)
        chain.save()

    def tx(label, role, sig, *args, value=0):
        return chain.send(label, role, contract, v5.encode_call(sig, *args), value)

    posted = tx(
        "post",
        "customer",
        "postBatch(bytes32,uint8,uint32,uint32,uint32)",
        c,
        3,
        dns.WINDOW,
        dns.AUDIT,
        dns.TTL,
        value=dns.FEE * 3,
    )
    (event,) = [e for e in posted["logs"] if e["address"].lower() == contract.lower()]
    batch = s["batch"] = int(event["topics"][1], 16)
    deadline = s["deadline"] = int(posted["blockNumber"], 16) + dns.TTL
    end = s["end"] = deadline + 64 + dns.WINDOW
    nonce = bytes.fromhex(s["nonce"])
    commitment = coverage.bond_commitment(
        chain.chain, contract, batch, chain.addresses["translator"], rust, nonce
    )
    bond = tx("bond", "translator", "bond(uint256,bytes32)", batch, commitment, value=dns.BOND * 3)
    s["salt"] = bond["blockHash"]
    chain.save()
    modules = dns.review(items, s["salt"])
    s["modules"] = [m.hex() for m in modules]
    chain.wait(deadline)
    tx("disclose", "translator", "disclose(uint256,uint8,bytes32,bytes32)", batch, 0, rust, nonce)
    chain.wait(deadline + 32)
    votes = signatures(chain, "review", v5.review_action(c, rust, dns.MASK, modules))
    reviewed = tx(
        "review",
        "breaker",
        f"review(uint256,uint8,uint32,bytes32[],{v5.VOTE_ABI})",
        batch,
        0,
        dns.MASK,
        modules,
        votes,
    )
    s["review_block"] = int(reviewed["blockNumber"], 16)
    chain.save()
    if "evidence" not in s:
        collect(chain, items)
    evidence = dns.coverage(items, s)
    payees = sorted([chain.addresses["breaker"], chain.addresses["breaker2"]], key=lambda a: int(a, 16))
    ids = [bytes.fromhex(call(chain.rpc, contract, "breakerIdentity(address)", a)[2:]) for a in payees]
    s["payees"] = payees
    s["identities"] = [k.hex() for k in ids]
    action = v5.coverage_action(dns.MASK, evidence, payees, ids)
    votes = signatures(chain, "coverage", action)
    chain.wait(end)
    tx(
        "coverage",
        "breaker" if s.get("version") == "5.1" else "breaker2",
        f"attestCoverage(uint256,uint8,uint32,bytes32,address[],{v5.VOTE_ABI})",
        batch,
        0,
        dns.MASK,
        evidence,
        payees,
        votes,
    )
    chain.wait(end + dns.AUDIT)
    tx("close", "breaker", "close(uint256,uint32)", batch, dns.MASK)
    if chain.chain == 945 and s.get("version") == "5.1":
        chain.flush()
    for role in ["translator", "breaker", "breaker2"]:
        tx("withdraw-" + role, role, "withdraw()")
    ledger = v5.CreditLedger(contract)
    for label, r in chain.receipts.items():
        if label not in ("deploy", "fund"):
            ledger.apply(r)
    require(not ledger.outstanding and len(ledger.paid) == 3, "unpaid credits")
    s["paid"] = ledger.paid
    s["gas"] = {label: int(r["gasUsed"], 16) for label, r in chain.receipts.items()}
    s["settlement_gas"] = sum(v for k, v in s["gas"].items() if k not in ("deploy", "fund"))
    chain.save()
    print("Withdrawn", ledger.paid, "gas", s["gas"], flush=True)
    return s


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=["local", "preflight", "testnet", "export"], nargs="?", default="local"
    )
    args = parser.parse_args()
    if args.mode == "export":
        from quench import v5_cert

        record = v5_cert.archive(json.loads((FOLDER / "state.json").read_text()))
        observer.atomic(ROOT / "docs/jobs/dns_batch_v5.json", record)
    elif args.mode == "preflight":
        preflight()
    elif args.mode == "local":
        with anvil() as rpc:
            settle(Local(rpc))
    else:
        FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (FOLDER / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            chain = Live()
            dns.material()
            chain.deploy()
            chain.send("fund", "breaker", ADDRESSES["customer"], "0x", FUND)
            settle(chain)


if __name__ == "__main__":
    main()
