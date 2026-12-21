"""V5 DNS batch evidence. The original translations come from three public v3 certificates."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from eth_utils import keccak

from . import build, job, judge, round as rnd, v4_votes, v5
from .v4_jobs import require

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("dn_comp-q2", "dns_parse", "ns_parse")
MASK = 7
FEE = 10**15
BOND = 10**16
TTL, WINDOW, AUDIT = 10, 12, 16
CONTROL = "#![no_std]\npub fn target(_: &[u8], _: &mut [u8]) -> i32 { -999 }\n"


def sha(src):
    return hashlib.sha256(src.encode()).digest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def material():
    crate = ROOT / "migrations/quench-dns"
    items = []
    manifest = json.loads((crate / "provenance.json").read_text())
    for name, entry in zip(NAMES, manifest, strict=True):
        raw = (ROOT / "docs/jobs" / (name + ".json")).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == entry["certificate_sha256"], "source certificate changed")
        rec = json.loads(raw)
        src = rec["c_src"]
        rust = rec["translations"]["1"]
        module = name.split("-")[0]
        require(
            rec["audited"]["survivors"] == ["1"]
            and rec["bonds"]["1"]["state"] == "Survived"
            and sha(rust).hex() == rec["bonds"]["1"]["rust_sha256"] == entry["rust_sha256"]
            and sha(src).hex() == entry["source_sha256"],
            "unexpected source",
        )
        require(
            src == (ROOT / "examples/jobs" / module / "job.c").read_text()
            and rust == "#![no_std]\n" + (crate / "src" / (module + ".rs")).read_text(),
            "crate differs",
        )
        items.append((src, rust, [(bytes.fromhex(d), cap) for d, cap in rec["examples"]]))
    return items


def roots(items):
    return tuple(v5.tree([sha(pair[i]) for pair in items])[0] for i in (0, 1))


def review(items, salt):
    modules = []
    for c, rust, examples in items:
        tests = job.hidden_tests(c, examples, salt)
        gate, fail = job.run_tests(c, rust, tests)
        require(len(tests) == 400 and gate.code == judge.ACCEPTED and fail is None, "DNS review failed")
        modules.append(hashlib.sha256(build.compile_rust(rust)).digest())
    return modules


def task_id(chain, escrow, batch, index):
    return f"v5:{chain}:{escrow}:{batch}:0:{index}"


def coverage(items, record):
    """Rebuild the three coverage leaves from signed, request-bound responses."""
    leaves = []
    for i, (c, rust, examples) in enumerate(items):
        task = task_id(record["chain_id"], record["escrow"], record["batch"], i)
        proofs = record["responses"][str(i)]
        require(set(proofs) == {"2", "5"}, "incomplete breaker cohort")
        for uid, item in proofs.items():
            require(
                record["review_block"] <= item["block"] <= item["returned"] < record["end"],
                "response outside the break window",
            )
            hits = v4_votes.check_response(
                item["transcript"],
                record["caller"],
                record["hotkeys"][uid],
                task,
                c,
                examples,
                rust,
                CONTROL,
                item["block_hash"],
            )
            require("paid" not in hits and "control" in hits, "coverage not earned")
        leaves.append(keccak(canonical([task, proofs])))
    return v5.tree(leaves)[0]


def audit(items, salt):
    for name, (c, rust, examples) in zip(NAMES, items, strict=True):
        entry = dict(id=name, task_id=name, rust=rust)
        require(
            not rnd.audit([entry], {name: SimpleNamespace(c_src=c)}, salt, corpus=examples),
            "DNS audit failed",
        )
