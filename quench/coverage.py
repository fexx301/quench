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
