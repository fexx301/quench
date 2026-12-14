"""Construct an experimental v4 coverage slate from a validator's own round evidence."""
import hashlib
import json

from eth_utils import keccak, to_canonical_address

from . import build, judge
from .tasks import make_task


def slate(records, start, end, registry, customer):
    """One slot per distinct registered payee that won a canary in [start, end).
    Operators must agree on the same authenticated log and UID-to-payee snapshot."""
    payees, evidence = set(), []
    for body in records:
        rec = json.loads(body)
        n = int(rec["task_id"])
        kill = rec.get("kills", {}).get("canary")
        if not start <= n < end or not kill:
            continue
        uid, hx = kill[:2]
        if uid not in registry:
            continue
        payee = to_canonical_address(registry[uid])
        if payee in (bytes(20), to_canonical_address(customer)):
            continue
        caps = [w[3] for w in rec["witnesses"] if w[:3] == [uid, "canary", hx] and len(w) == 4]
        if not caps or not 0 <= caps[0] <= 4096:
            raise ValueError("missing or invalid canary witness")
        task = make_task(rec["family"], int(rec["seed"]), staged=rec.get("staged", False))
        _, wasm = judge.admit_translation(rec["canary"])
        verdict = judge.check_witness(build.compile_c(task.c_src), wasm, bytes.fromhex(hx), caps[0])
        if verdict.code != judge.SEMANTIC_DIVERGENCE_CAUGHT:
            raise ValueError("canary kill did not reproduce")
        payees.add(payee)
        evidence.append((n, hashlib.sha256(body.encode()).hexdigest(), payee.hex()))
    if not 1 <= len(payees) <= 32:
        raise ValueError("coverage requires 1–32 eligible payees")
    body = json.dumps([start, end, sorted(evidence)], separators=(",", ":")).encode()
    return keccak(body), ["0x" + addr.hex() for addr in sorted(payees)]


def bond_commitment(chain_id, escrow, job_id, translator, source_hash, nonce):
    """The v4 bond hides the source hash until disclosure. Use a fresh random nonce."""
    from eth_abi import encode
    if len(source_hash) != 32 or len(nonce) != 32:
        raise ValueError("expected 32-byte source digest and nonce")
    return keccak(encode(["uint256", "address", "uint256", "address", "bytes32", "bytes32"],
                         [chain_id, escrow, job_id, translator, source_hash, nonce]))


def job_slate(*, chain_id, escrow, job_id, idx, c_src, start, end, registry, excluded, rounds):
    """Recheck operator-authenticated job canaries. Bind the votes to the job and UID snapshot.

    The caller supplies one final winner per round from a common signed log and
    the eligible breaker registry. Excluded addresses include the customer and translators.
    """
    blocked = {to_canonical_address(addr) for addr in excluded} | {bytes(20)}
    c_wasm = build.compile_c(c_src)
    winners, evidence = {}, {}
    for row in rounds:
        block, uid = row["block"], row["uid"]
        if type(block) is not int or not start <= block < end or block in evidence:
            raise ValueError("invalid or repeated coverage block")
        if type(uid) is not int or not 0 <= uid <= 65535 or uid not in registry:
            raise ValueError("unregistered winner")
        addr = to_canonical_address(registry[uid])
        if addr in blocked or winners.setdefault(addr, uid) != uid:
            raise ValueError("ineligible payout address")
        data, cap = bytes.fromhex(row["hex"]), row["cap"]
        if len(data) > 4096 or type(cap) is not int or not 0 <= cap <= 4096:
            raise ValueError("invalid witness bounds")
        _, wasm = judge.admit_translation(row["canary"])
        if wasm is None or judge.check_witness(c_wasm, wasm, data, cap).code != judge.SEMANTIC_DIVERGENCE_CAUGHT:
            raise ValueError("canary did not reproduce")
        evidence[block] = [uid, addr.hex(), hashlib.sha256(wasm).hexdigest(), data.hex(), cap]
    if not 1 <= len(winners) <= 32:
        raise ValueError("coverage requires 1–32 payees")
    body = ["quench-v4", chain_id, to_canonical_address(escrow).hex(), job_id, idx,
            hashlib.sha256(c_src.encode()).hexdigest(), start, end, sorted(evidence.items())]
    return keccak(json.dumps(body, separators=(",", ":")).encode()), ["0x"+a.hex() for a in sorted(winners)]
