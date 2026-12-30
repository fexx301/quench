"""Wallet-free replay of one public validator round, authenticated before compilation."""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
import zlib

from . import anchor, build, judge, prove, round as rnd
from .tasks import FAMILIES_V1, hidden_inputs, make_task, pick_task, seed_commit

DASHBOARD = "https://quenchai.duckdns.org"
# Validator A's testnet anchor sender, pinned independently of the HTTP server.
VALIDATOR = "0x09373ea8d8e4ab81493df7282819752ed7ebfa50"
MAX_BYTES = 8 * 1024 * 1024
MAX_RECORDS = 128


def bundle(records, anchors, block, read_body):
    """Use original record bytes: dashboard display JSON changes seeds and adds fields."""
    positions = {str(n): i for i, (n, _, _, _) in enumerate(records)}
    anchored = [i for i, (_, _, digest, _) in enumerate(records) if digest in anchors]
    if block != "latest" and block not in positions:
        raise LookupError("no such round")
    if not anchored:
        raise ValueError("no anchored rounds yet")
    pos = anchored[-1] if block == "latest" else positions[block]
    end = next((i for i in anchored if i >= pos), None)
    if end is None:
        raise ValueError("round is awaiting an anchor, try an earlier block or replay the latest anchored round")
    number, _, _, rec = records[pos]
    start = max(0, pos - 1)
    for target in (*rec["kills"], *(rec.get("audit_kills") or {}), *(rec.get("proofs") or {})):
        if target != rnd.CANARY_ID:
            start = min(start, positions[target.split(":")[0]])
    if end - start >= MAX_RECORDS:
        raise ValueError("round spans too many records")
    return {"block": number, "tx": anchors[records[end][2]],
            "records": [read_body(n) for n, *_ in records[start:end + 1]]}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _task(rec):
    task = make_task(rec["family"], int(rec["seed"]), staged=rec.get("staged", False))
    if "c_sha256" in rec:
        _require(hashlib.sha256(task.c_src.encode()).hexdigest() == rec["c_sha256"], "C hash mismatch")
    return task


def fetch_proof(digest):
    """A published proof by its hash, or None once the server has dropped it."""
    try:
        with urllib.request.urlopen(f"{DASHBOARD}/api/proof/{digest}", timeout=30) as response:
            return zlib.decompressobj().decompress(response.read(prove.MAX_PROOF_BYTES + 2**16), prove.MAX_PROOF_BYTES)  # packing may add a little
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def check(data, requested=None, read_anchor=anchor.anchored_digest, read_proof=fetch_proof):
    """Authenticate exact bytes and the selected round, then re-run deterministic verdicts."""
    raw, tx = data["records"], data["tx"]
    _require(0 < len(raw) <= MAX_RECORDS and re.fullmatch(r"0x[0-9a-fA-F]{64}", tx), "invalid bundle")
    _require(requested is None or data["block"] == requested, "wrong round returned")
    digests = [hashlib.sha256(body.encode()).hexdigest() for body in raw]
    _require(read_anchor(tx, expected_from=VALIDATOR) == digests[-1], "anchor missing, wrong sender or digest mismatch")
    records = [json.loads(body) for body in raw]
    for i in range(1, len(records)):
        _require(records[i]["prev"] == digests[i - 1], "record chain mismatch")
    by_id = {r["task_id"]: r for r in records}
    target_id = str(data["block"])
    _require(target_id in by_id and len(by_id) == len(records), "missing or duplicate round")
    rec = by_id[target_id]
    _require(requested is not None or rec is records[-1], "default replay must end on the selected round")
    lines = [f"round {target_id} · {rec['family']} · testnet 692",
             f"anchor {tx} · validator {VALIDATOR} · {len(records)} linked records"]
    if "seed_secret" in rec:
        i = records.index(rec)
        _require(i > 0 and records[i-1].get("next_seed_commit") == seed_commit(rec["seed_secret"]),
                 "previous seed commitment missing or incorrect")
        picked = pick_task(rec["seed_secret"], rec["block_hash"], rec.get("families", FAMILIES_V1))
        _require((picked.family, picked.seed) == (rec["family"], int(rec["seed"])), "task selection mismatch")
        lines.append("prior commitment and task selection match")
    else:
        _require(not rec.get("next_seed_commit"), "missing seed secret")
        lines.append("legacy round without seed commitments")
    task = _task(rec)
    submissions = {int(u): t["rust"] for u, t in rec["translations"].items()}
    _require(submissions and all(isinstance(s, str) for s in submissions.values()), "no replayable submissions")
    results = rnd.evaluate_translations(task, submissions, hidden_salt=rec["hidden_salt"])
    if "representatives" in rec:
        owners = rnd.representatives({u: t.wasm_sha256 for u, t in results.items() if t.survived_hidden}, rec["hidden_salt"])
        _require({str(u): v for u, v in owners.items()} == rec["representatives"], "duplicate selection mismatch")
        if "parts" in rec:
            shares = rnd.parts({u: (submissions[u], results[u].wasm) for u, v in owners.items() if u == v},
                               (task.c_src, build.compile_c(task.c_src)) if rec["scoring"] >= 4 else None,
                               hidden_inputs(task, rnd.HIDDEN_TESTS, salt=rec["hidden_salt"]) if rec["scoring"] >= 6 else None)
            _require({str(u): round(p, 9) for u, p in shares.items()} == {u: round(p, 9) for u, p in rec["parts"].items()}, "shares mismatch")
    for uid, result in results.items():
        t = rec["translations"][str(uid)]
        _require((result.verdict, result.survived_hidden) == (t["verdict"], t["survived_hidden"]),
                 f"uid {uid}: verdict mismatch")
        lines.append(f"uid {uid} · {result.verdict}")
    lines.append(f"safe-Rust gate and hidden-test verdicts match ({rnd.HIDDEN_TESTS} cases per full pass)")
    for kind, kills in (("breaker", rec["kills"]), ("audit", rec.get("audit_kills") or {})):
        for target, entry in kills.items():
            if target == rnd.CANARY_ID:
                src_task, rust = task, rec["canary"]
            else:
                tid, uid = target.split(":")
                src = by_id[tid]
                src_task, rust = _task(src), src["translations"][uid]["rust"]
            if kind == "audit":
                hx, cap = entry
            else:
                breaker, hx = entry[:2]
                caps = [w[3] for w in rec["witnesses"] if len(w) >= 4 and w[:3] == [breaker, target, hx]]
                _require(caps, f"{target}: no recorded witness")
                cap = entry[2] if len(entry) >= 3 else caps[0]
                _require(cap in caps, "witness capacity mismatch")
            _, wasm = judge.admit_translation(rust)
            _require(wasm and judge.check_witness(build.compile_c(src_task.c_src), wasm, bytes.fromhex(hx),
                                                  int(cap)).code == judge.SEMANTIC_DIVERGENCE_CAUGHT,
                     f"{target}: kill did not reproduce")
            who = f"breaker uid {breaker}" if kind == "breaker" else kind
            preview = hx[:32] + ("…" if len(hx) > 32 else "")
            lines.append(f"{who} · {target} kill reproduced · {len(hx)//2} bytes {preview} · cap {cap}")
    for target, p in (rec.get("proofs") or {}).items():
        tid, uid = target.split(":")
        proof = read_proof(p["sha256"])
        if proof is None:
            lines.append(f"breaker uid {p['uid']} · {target} proof {p['sha256'][:12]}… no longer stored, not checked")
            continue
        _require(hashlib.sha256(proof).hexdigest() == p["sha256"], f"{target}: a different proof was served")
        got = prove.check_source(_task(by_id[tid]).c_src, by_id[tid]["translations"][uid]["rust"], proof)
        _require(got["bytes"] == p["bytes"], f"{target}: the proof covers another length")
        lines.append(f"breaker uid {p['uid']} · {target} proof checked · matches the C on every input of up to {p['bytes']} bytes")
    return lines


def run(block=None):
    path = str(block) if block is not None else "latest"
    with urllib.request.urlopen(f"{DASHBOARD}/api/replay/{path}", timeout=30) as response:
        raw = response.read(MAX_BYTES + 1)
    _require(len(raw) <= MAX_BYTES, "replay bundle too large")
    data = json.loads(raw)
    if "error" in data:
        raise ValueError(data["error"])
    return check(data, block)
