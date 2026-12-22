"""Verify the DNS V5 demonstration from its public inputs, signed exchanges and receipts."""

from __future__ import annotations

import json
from dataclasses import dataclass
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_checksum_address

from . import anchor, coverage, dns_batch as dns, v5
from .v4_jobs import META, require, receipt_event

DEPLOYMENT = json.loads((dns.ROOT / "docs/v5-testnet.json").read_text())
ESCROW = DEPLOYMENT["escrow"]
ROSTER = json.loads((dns.ROOT / "examples/jobs/v4-roster.json").read_text())
ROLES = dict(
    customer=ROSTER["customer"],
    translator=ROSTER["translators"][0]["address"],
    breaker=ROSTER["breakers"][0]["address"],
    breaker2=ROSTER["breakers"][1]["address"],
    validator=ROSTER["validators"][0]["address"],
    validator_b=ROSTER["validators"][1]["address"],
)
STEPS = (
    "deploy",
    "fund",
    "post",
    "bond",
    "disclose",
    "review",
    "coverage",
    "close",
    "withdraw-translator",
    "withdraw-breaker",
    "withdraw-breaker2",
)
PAYER = dict(
    zip(
        STEPS,
        (
            "breaker",
            "breaker",
            "customer",
            "translator",
            "translator",
            "breaker",
            "breaker2",
            "breaker",
            "translator",
            "breaker",
            "breaker2",
        ),
        strict=True,
    )
)
VALUES = {"fund": 4 * 10**15, "post": 3 * dns.FEE, "bond": 3 * dns.BOND}
GAS_CAP = 125 * 10**15


@dataclass(frozen=True)
class Profile:
    kind: str
    version: str
    deployment: dict
    steps: tuple
    payers: dict
    values: dict
    gas_cap: int

    @property
    def escrow(self):
        return self.deployment["escrow"]


ORIGINAL = Profile("v5-dns", "5", DEPLOYMENT, STEPS, PAYER, VALUES, GAS_CAP)
POOLED = Profile(
    "v51-dns",
    "5.1",
    json.loads((dns.ROOT / "docs/v51-testnet.json").read_text()),
    STEPS[:8] + ("flush",) + STEPS[8:],
    PAYER | {"coverage": "breaker", "flush": "breaker"},
    VALUES | {"flush": 18 * 10**14},
    60 * 10**15,
)


def profile(record):
    for candidate in (ORIGINAL, POOLED):
        if record["kind"] == candidate.kind:
            require(
                record["escrow"] == candidate.escrow
                and record["chain_id"] == 945
                and record["runtime"] == candidate.deployment["runtime_keccak256"]
                and record["batch"] == 0,
                "unexpected deployment",
            )
            return candidate
    raise ValueError("unknown batch certificate")


def _ballots(record, name, action):
    require(
        set(record["voter_identities"]) == {ROLES["validator"], ROLES["validator_b"]}, "wrong voter roster"
    )
    signatures = record["votes"][name]
    require(
        [a for a, _, _, _ in signatures]
        == sorted([ROLES["validator"], ROLES["validator_b"]], key=lambda a: int(a, 16)),
        "wrong voters",
    )
    result = []
    for address, v, r, s in signatures:
        identity = bytes.fromhex(record["voter_identities"][address])
        require(len(identity) == 32 and identity != v5.ZERO and v in (27, 28), "invalid voter identity")
        msg = v5.ballot(945, record["escrow"], 0, 0, action, identity, version=profile(record).version)
        signature = bytes.fromhex(r + s) + bytes([v])
        require(
            Account.recover_message(encode_typed_data(full_message=msg), signature=signature) == address,
            "invalid signature on " + name,
        )
        result.append((address, v, bytes.fromhex(r), bytes.fromhex(s)))
    return result


def _event(record, label, signature):
    batch, fields = receipt_event(record["receipts"][label], record["escrow"], signature)
    require(batch == 0, "unexpected batch")
    return fields


def _check_quorum(record, stage, action):
    index, approved, first, second = _event(record, stage, "Quorum(uint256,uint8,bytes32,uint16,uint16)")
    require(index == 0 and approved == action and (first, second) == (0, 3), "wrong approved action")


def _payloads(record, items, modules):
    c, rust = dns.roots(items)
    require(record["c_root"] == c.hex() and record["rust_root"] == rust.hex(), "unexpected ordered roots")
    nonce = bytes.fromhex(record["nonce"])
    commitment = coverage.bond_commitment(945, record["escrow"], 0, ROLES["translator"], rust, nonce)
    action = v5.review_action(c, rust, dns.MASK, modules)
    review = _ballots(record, "review", action)
    _check_quorum(record, "review", action)
    payees = sorted([ROLES["breaker"], ROLES["breaker2"]], key=lambda a: int(a, 16))
    require(record["payees"] == payees, "unexpected payees")
    roster = json.loads((dns.ROOT / "docs/jobs/dns_multi_v4.json").read_text())
    require(
        record["hotkeys"] == {uid: roster["hotkeys"][uid] for uid in ("2", "5")}
        and record["caller"] == roster["caller"],
        "unexpected breaker or caller roster",
    )
    require(set(record["responses"]) == {"0", "1", "2"}, "unexpected coverage slots")
    evidence = dns.coverage(items, record)
    require(evidence.hex() == record["evidence"], "coverage root mismatch")
    ids = [bytes.fromhex(h) for h in record["identities"]]
    action = v5.coverage_action(dns.MASK, evidence, payees, ids)
    votes = _ballots(record, "coverage", action)
    _check_quorum(record, "coverage", action)
    enc = v5.encode_call
    payloads = {
        "fund": "0x",
        "post": enc("postBatch(bytes32,uint8,uint32,uint32,uint32)", c, 3, dns.WINDOW, dns.AUDIT, dns.TTL),
        "bond": enc("bond(uint256,bytes32)", 0, commitment),
        "disclose": enc("disclose(uint256,uint8,bytes32,bytes32)", 0, 0, rust, nonce),
        "review": enc(
            f"review(uint256,uint8,uint32,bytes32[],{v5.VOTE_ABI})", 0, 0, dns.MASK, modules, review
        ),
        "coverage": enc(
            f"attestCoverage(uint256,uint8,uint32,bytes32,address[],{v5.VOTE_ABI})",
            0,
            0,
            dns.MASK,
            evidence,
            payees,
            votes,
        ),
        "close": enc("close(uint256,uint32)", 0, dns.MASK),
    }
    if profile(record) is POOLED:
        payloads["flush"] = enc("flushStake()")
    for role in ("translator", "breaker", "breaker2"):
        payloads["withdraw-" + role] = enc("withdraw()")
    require(
        _event(record, "post", "Posted(uint256,address,bytes32,uint8,uint256,uint48,uint32,uint32)")
        == (ROLES["customer"].lower(), c, 3, dns.FEE, record["deadline"], dns.WINDOW, dns.AUDIT),
        "bad post",
    )
    require(
        _event(record, "bond", "Bonded(uint256,uint8,address,bytes32,uint256)")
        == (0, ROLES["translator"].lower(), commitment, 3 * dns.BOND),
        "bad commitment",
    )
    require(_event(record, "disclose", "Disclosed(uint256,uint8,bytes32)") == (0, rust), "bad disclosure")
    require(
        _event(record, "review", "Reviewed(uint256,uint8,uint32,uint32,uint32)")
        == (0, dns.MASK, dns.MASK, 0),
        "wrong admission mask",
    )
    require(
        _event(record, "coverage", "Coverage(uint256,uint8,uint32,bytes32,address[])")
        == (0, dns.MASK, evidence, tuple(a.lower() for a in payees)),
        "wrong coverage event",
    )
    return {name: keccak(hexstr=payload).hex() for name, payload in payloads.items()} | {
        "deploy": profile(record).deployment["creation_keccak256"]
    }


def _money(record, hashes):
    config = profile(record)
    receipts = record["receipts"]
    require(
        set(receipts) == set(record["transactions"]) == set(record["gas"]) == set(config.steps),
        "receipt set mismatch",
    )
    ledger = v5.CreditLedger(config.escrow)
    last = (-1, -1)
    total_cost = 0
    for label in config.steps:
        rec = receipts[label]
        tx = record["transactions"][label]
        position = int(rec["blockNumber"], 16), int(rec["transactionIndex"], 16)
        require(
            position > last and rec["status"] == "0x1" and tx["hash"] == rec["transactionHash"],
            "bad receipt order or status",
        )
        last = position
        sender = ROLES[config.payers[label]]
        target = {"deploy": None, "fund": ROLES["customer"]}.get(label, config.escrow)
        require(
            tx["request"]
            == dict(sender=sender, target=target, value=config.values.get(label, 0), data_hash=hashes[label]),
            "wrong intent " + label,
        )
        require(
            to_checksum_address(rec["from"]) == sender
            and (to_checksum_address(rec["to"]) if rec["to"] else None) == target,
            "wrong sender or destination",
        )
        gas, price = int(rec["gasUsed"], 16), int(rec["effectiveGasPrice"], 16)
        require(gas == record["gas"][label] and 0 < price <= 10**10, "gas mismatch")
        total_cost += gas * price
        if label not in ("deploy", "fund"):
            ledger.apply(rec)
    require(total_cost == record["gas_wei"] <= config.gas_cap, "aggregate gas mismatch")
    require(
        record["settlement_gas"] == sum(record["gas"][k] for k in config.steps[2:]), "wrong settlement gas"
    )
    event = "BatchClosed" if config is POOLED else "Closed"
    mask, success, debit, refund = _event(record, "close", event + "(uint256,uint32,uint32,uint256,uint256)")
    require(mask == success == dns.MASK and refund == 0 and 0 <= debit <= 3 * dns.FEE // 10, "invalid close")
    expected = {
        ROLES["translator"]: 3 * dns.BOND + 3 * dns.FEE * 8 // 10 - debit,
        ROLES["breaker"]: 3 * dns.FEE // 10,
        ROLES["breaker2"]: 3 * dns.FEE // 10,
    }
    require(
        ledger.paid == record["paid"] == expected and not ledger.outstanding, "withdrawals do not balance"
    )
    if config is POOLED:
        who, fields = receipt_event(
            receipts["flush"], config.escrow, "StakeFlushed(address,uint256,uint256,uint256)"
        )
        top_up = config.values["flush"]
        require(
            who == int(ROLES["breaker"], 16)
            and debit == 3 * dns.FEE // 10
            and fields == (debit, top_up, debit + top_up)
            and debit + top_up == config.deployment["min_stake_rao"] * 10**9,
            "invalid pooled debit or top-up",
        )
        return debit + top_up
    return debit


def offline(record):
    config = profile(record)
    r = record["receipts"]
    blocks = {k: int(v["blockNumber"], 16) for k, v in r.items()}
    require(
        blocks["deploy"] == config.deployment["block"]
        and r["deploy"]["transactionHash"] == config.deployment["transaction"]
        and to_checksum_address(r["deploy"]["contractAddress"]) == config.escrow,
        "deployment receipt mismatch",
    )
    deadline = blocks["post"] + dns.TTL
    end = deadline + 64 + dns.WINDOW
    require(
        record["salt"] == r["bond"]["blockHash"]
        and record["deadline"] == deadline
        and record["end"] == end
        and blocks["bond"]
        < deadline
        <= blocks["disclose"]
        < deadline + 32
        <= blocks["review"]
        < deadline + 64
        and record["review_block"] == blocks["review"]
        and end <= blocks["coverage"] < end + dns.AUDIT <= blocks["close"],
        "invalid phase or salt",
    )
    items = dns.material()
    modules = dns.review(items, record["salt"])
    require(record["modules"] == [m.hex() for m in modules], "module mismatch")
    hashes = _payloads(record, items, modules)
    dns.audit(items, record["salt"])
    debit = _money(record, hashes)
    return f"3 DNS functions, 1200 checks, 6 signed breaker replies, 2 quorums, 3 withdrawals, {debit} wei staked"


def read(method, params):
    """Only read public state. Never retry a write through the verification path."""
    import time
    from urllib.error import HTTPError

    require(method in {"eth_getCode", "eth_call", "eth_chainId", "eth_getBlockByNumber"}, "unexpected RPC")
    for attempt in range(4):
        try:
            return anchor._rpc(method, params)
        except HTTPError as exc:
            if attempt == 3 or exc.code != 429:
                raise
            time.sleep(2**attempt)


def _call(contract, sig, *args, block="latest"):
    return read("eth_call", [{"to": contract, "data": v5.encode_call(sig, *args)}, block])


def identity(address, block, role="voter", *, escrow=ESCROW):
    require(role in ("voter", "breaker"), "invalid role")
    return _call(escrow, role + "Identity(address)", address, block=block)[2:]


def online(record):
    from bittensor_core import Keypair

    config = profile(record)

    require(int(read("eth_chainId", []), 16) == 945, "wrong network")
    require(
        keccak(hexstr=read("eth_getCode", [config.escrow, "latest"])).hex()
        == config.deployment["runtime_keccak256"],
        "unexpected runtime",
    )
    for label in config.steps:
        intent = record["transactions"][label]
        tx_hash = intent["hash"]
        rec = anchor.read_transaction(tx_hash, receipt=True)
        require(rec == record["receipts"][label], "live receipt mismatch " + label)
        tx = anchor.read_transaction(tx_hash)
        req = intent["request"]
        require(
            tx["hash"] == tx_hash
            and tx["blockHash"] == rec["blockHash"]
            and int(tx["chainId"], 16) == 945
            and tx["from"] == rec["from"]
            and tx["to"] == rec["to"]
            and int(tx["value"], 16) == req["value"]
            and keccak(hexstr=tx["input"]).hex() == req["data_hash"],
            "live input mismatch " + label,
        )
    for address, key in record["voter_identities"].items():
        require(
            identity(address, hex(record["review_block"]), escrow=config.escrow) == key,
            "validator identity mismatch",
        )
    for address, key in zip(record["payees"], record["identities"], strict=True):
        require(
            identity(address, record["receipts"]["coverage"]["blockNumber"], "breaker", escrow=config.escrow)
            == key,
            "payee identity mismatch",
        )
    for uid, hk in {"3": record["caller"], **record["hotkeys"]}.items():
        raw = _call(META, "getHotkey(uint16,uint16)", 692, int(uid), block=hex(record["review_block"]))
        require(bytes.fromhex(raw[2:]) == bytes(Keypair(ss58_address=hk).public_key), "axon key mismatch")
    blocks = {
        (entry["block"], entry["block_hash"])
        for proof in record["responses"].values()
        for entry in proof.values()
    }
    for block, h in blocks:
        require(read("eth_getBlockByNumber", [hex(block), False])["hash"] == h, "breaker block mismatch")
    if config is POOLED:
        at = record["receipts"]["flush"]["blockNumber"]
        require(int(_call(config.escrow, "pendingStakeWei()", block=at), 16) == 0, "stake still pending")
        for sig, key in [("minStakeRao()", "min_stake_rao"), ("STAKE_GAS()", "stake_gas")]:
            require(
                int(_call(config.escrow, sig, block=at), 16) == config.deployment[key],
                "staking terms changed",
            )
    return f"testnet 945, verified deployment, funding, {len(config.steps) - 2} settlement transactions and role identities"


def check(record, anchored=False):
    try:
        results = [(f"V{profile(record).version} DNS settlement", True, offline(record))]
        if anchored:
            results.append(("live receipts and registered signers", True, online(record)))
        return results
    except Exception as exc:
        return [("V5 DNS verification", False, f"{type(exc).__name__}: {exc}")]


def archive(state, config=ORIGINAL):
    """Construct a public record only after closure, then check it against testnet."""
    require(set(state["transactions"]) == set(config.steps) and "paid" in state, "incomplete batch")
    require(state["escrow"] == config.escrow and state["chain_id"] == 945, "wrong trial")
    fields = (
        "chain_id",
        "escrow",
        "runtime",
        "batch",
        "nonce",
        "c_root",
        "rust_root",
        "salt",
        "modules",
        "deadline",
        "end",
        "votes",
        "review_block",
        "caller",
        "hotkeys",
        "responses",
        "evidence",
        "payees",
        "identities",
        "transactions",
        "paid",
        "gas",
        "settlement_gas",
    )
    rec = {k: state[k] for k in fields}
    rec["kind"] = config.kind
    rec["voter_identities"] = {
        ROLES[k]: identity(ROLES[k], hex(rec["review_block"]), escrow=config.escrow)
        for k in ("validator", "validator_b")
    }
    rec["receipts"] = {
        k: anchor.read_transaction(state["transactions"][k]["hash"], receipt=True) for k in config.steps
    }
    rec["gas_wei"] = sum(
        int(r["gasUsed"], 16) * int(r["effectiveGasPrice"], 16) for r in rec["receipts"].values()
    )
    print(offline(rec), flush=True)
    print(online(rec), flush=True)
    return rec
