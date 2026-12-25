"""Customer jobs: arbitrary C (one `target` entry point) plus the customer's example inputs.

A family task has a structure-aware generator for its hidden tests. A customer's C has none, so a
job's hidden tests are the customer's examples plus seeded mutations of them (byte inserts, deletes,
overwrites, using bytes the examples contain), keeping only inputs on which the C is defined. They are
a pure function of (C, examples, salt); new jobs use a block hash strictly after bonding, so translators can't see them first and anyone can regenerate them. Generic tests are weaker
than a family's, which is why `mutation_score` measures them against the accepted translation.
C's outcomes are computed once and reused; mutants compile in parallel.
"""
from __future__ import annotations

import hashlib
import os
import random
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from . import build, fuzz, judge, round as rnd, sandbox

# A job has no structure-aware generator, so it gets more tests than a family's 120. On fnmatch, 400 lift the
# mutation score from 104/200 to 110/200 (1000: 111/200); most mutants left are equivalent or need deeper search.
HIDDEN_TESTS = 400
ESCROW_V2 = "0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA"  # jobs 0-2 (docs/escrow-deployments.md)
ESCROW_V3 = "0x62501B4843fA9Add2D9a3D96182CD10304B86522"  # quorum 1 (job 3)
ESCROW_V3_Q2 = "0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd"  # same v3 code, quorum 2: validators uid 0 and uid 3
V3_ESCROWS = {ESCROW_V3.lower(), ESCROW_V3_Q2.lower()}


def load_examples(text: str) -> list[tuple[bytes, int]]:
    """One example per line: `<hex input or -> [cap]`; blank lines and lines starting with # are skipped."""
    out = []
    for ln in text.splitlines():
        if ln.strip() and not ln.lstrip().startswith("#"):
            hx, *cap = ln.split()
            out.append((bytes.fromhex("" if hx == "-" else hx), int(cap[0]) if cap else 4096))
    return out


def hidden_tests(c_src: str, examples: list[tuple[bytes, int]], salt: str, n: int = HIDDEN_TESTS) -> list[tuple[bytes, int]]:
    c_run = sandbox.Runner(build.compile_c(c_src))
    rng = random.Random(hashlib.sha256(f"job-hidden|{salt}".encode()).digest())
    tokens = [bytes([b]) for b in sorted({b for d, _ in examples for b in d})]
    out = [(d, cap) for d, cap in examples if not c_run.run(d, cap).trapped]
    for _ in range(50 * n):  # bounded: a C that traps on almost everything yields fewer tests, never a hang
        if len(out) >= n or not examples:
            break
        base, cap = rng.choice(examples)
        d = fuzz._mutate(rng, base, tokens)
        if not c_run.run(d, cap).trapped:
            out.append((d, cap))
    return out


def run_tests(c_src: str, rust: str, tests: list[tuple[bytes, int]],
              c_outcomes: list[sandbox.Outcome] | None = None) -> tuple[judge.Verdict, judge.Verdict | None]:
    """(gate verdict, first failing test's verdict or None). A translation passes if the gate admits it
    and no test shows a divergence."""
    v, wasm = judge.admit_translation(rust)
    if wasm is None:
        return v, None
    r_run = sandbox.Runner(wasm)
    if c_outcomes is None:
        c_run = sandbox.Runner(build.compile_c(c_src))
        c_outcomes = [c_run.run(d, cap) for d, cap in tests]
    fail = None
    for (d, cap), c_out in zip(tests, c_outcomes):
        if c_out.trapped:
            continue
        w = judge.compare_outcomes(c_out, r_run.run(d, cap))
        if w.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            fail = w
            break
    return v, fail


def mutation_score(c_src: str, rust: str, tests: list[tuple[bytes, int]], limit: int = 200) -> tuple[int, int]:
    """(caught, compiled): every single-site slip from round.MUTATIONS applied to the translation, pattern
    by pattern up to `limit`; a mutant counts if it compiles, and is caught if a test tells it from C.
    Some uncaught mutants are equivalent to the original, so this is a lower bound on test strength.
    Mutants compile in parallel and are tested against C outcomes computed once."""
    body_at = rust.index("{")  # every function body; the first signature stays as is
    head, body = rust[:body_at], rust[body_at:]
    c_run = sandbox.Runner(build.compile_c(c_src))
    c_outcomes = [c_run.run(d, cap) for d, cap in tests]
    mutants = []
    for pat, rep in rnd.MUTATIONS:
        for m in re.finditer(pat, body):
            r = rep if rep is not None else str(int(m.group(1)) + 1)
            mutants.append(head + body[:m.start()] + r + body[m.end():])
            if len(mutants) >= limit * 2:
                break
        if len(mutants) >= limit * 2:
            break
    caught = compiled = 0
    with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        for v, wasm in pool.map(judge.admit_translation, mutants):
            if v.code != judge.ACCEPTED or wasm is None:
                continue
            compiled += 1
            r_run = sandbox.Runner(wasm)
            for (d, cap), c_out in zip(tests, c_outcomes):
                if not c_out.trapped and r_run.run(d, cap).observable() != c_out.observable():
                    caught += 1
                    break
            if compiled >= limit:
                break
    return caught, compiled


def escrow_call(escrow: str, sig: str, *args) -> str:
    """Read QuenchEscrow on the Bittensor EVM testnet (Foundry's `cast`)."""
    from .anchor import RPC
    cast = shutil.which("cast") or "cast"
    return subprocess.check_output([cast, "call", escrow, sig, *map(str, args), "--rpc-url", RPC], text=True, timeout=60).strip()


def _replay_kill(c_src, rust, kill):
    try:
        data, cap = bytes.fromhex(kill["hex"]), kill["cap"]
    except (KeyError, TypeError, ValueError):
        return False
    if len(data) > 4096 or type(cap) is not int or not 0 <= cap <= 4096:
        return False
    _, wasm = judge.admit_translation(rust)
    return wasm is not None and judge.check_witness(
        build.compile_c(c_src), wasm, data, cap
    ).code == judge.SEMANTIC_DIVERGENCE_CAUGHT


def check(rec: dict, read_chain=None, read_receipt=None) -> list[tuple[str, bool, str]]:
    """Replay survivors and kills. With --anchor also verify the testnet settlement."""
    out = []
    add = lambda name, ok, detail="": out.append((name, bool(ok), detail))  # noqa: E731
    c_src, salt = rec["c_src"], rec["salt"]["hash"]
    ex = [(bytes.fromhex(hx), int(cap)) for hx, cap in rec["examples"]]
    tests = hidden_tests(c_src, ex, salt)
    escrow, jid, bonds = rec["escrow"], rec["job"], rec["bonds"]
    add("job record", rec.get("kind") == "job", f"job {jid} on {escrow}, code {str(rec.get('code'))[:12]}")
    add("complete hidden test set", len(tests) >= HIDDEN_TESTS, str(len(tests)))
    indices = sorted(b["idx"] for b in bonds.values())
    add("one translation per bond", indices == list(range(len(bonds))) and set(bonds) == set(rec["translations"]))
    survived = [u for u, b in bonds.items() if b.get("state") == "Survived"]
    add("a translation survived", survived, f"uid {', '.join(survived)}" if survived else "none")
    for u, b in bonds.items():
        rust = rec["translations"].get(u, "")
        add(f"uid {u}: Rust matches bond hash", hashlib.sha256(rust.encode()).hexdigest() == b["rust_sha256"])
        if b["state"] == "Killed":
            add(f"uid {u}: kill witness reproduces", _replay_kill(c_src, rust, b.get("killed")))
            continue
        if u not in survived:
            add(f"uid {u}: final state", b["state"] in ("Expired", "Rejected") and "killed" not in b)
            continue
        v, fail = run_tests(c_src, rust, tests)
        add(f"uid {u}: re-run safe-Rust gate and {len(tests)} hidden tests", v.code == judge.ACCEPTED and not fail,
            f"salted by block {rec['salt']['block']}")
        found = rnd.audit([{"id": f"{jid}:{u}", "task_id": f"job{jid}", "rust": rust}],
                          {f"job{jid}": type("T", (), {"c_src": c_src})}, salt, corpus=ex)
        add(f"uid {u}: re-run pre-payout audit finds nothing", not found)
        add(f"uid {u}: never broken", "killed" not in b)

    if not read_chain or not all(ok for _, ok, _ in out):
        return out
    from . import receipts
    from .escrow_poller import BOND_STATES
    v3 = escrow.lower() in V3_ESCROWS
    if not (v3 or escrow.lower() == ESCROW_V2.lower()) or type(jid) is not int or jid < 0:
        add("known testnet escrow and job ID", False)
        return out
    sig = ("jobs(uint256)(address,bytes32,uint256,uint32,uint32,uint64,bool)" if v3
           else "jobs(uint256)(address,bytes32,uint256,uint32,uint64,bool)")
    got = read_chain(escrow, sig, jid).splitlines()
    add("C matches closed job", got[1].split()[0] == "0x" + hashlib.sha256(c_src.encode()).hexdigest()
        and got[-1].strip() == "true" and rec.get("closed") is True)
    add("break and audit windows", int(got[3].split()[0]) == rec["window"]
        and (int(got[4].split()[0]) if v3 else 0) == rec.get("audit_window", 0))
    add("validator quorum", int(read_chain(escrow, "quorum()(uint8)").split()[0]) == rec.get("quorum", 1))
    add("all bonds present", int(read_chain(escrow, "bondCount(uint256)(uint256)", jid).split()[0]) == len(bonds))
    for u, b in bonds.items():
        got = read_chain(escrow, "bonds(uint256,uint256)(address,bytes32,uint256,uint64,uint8)", jid, b["idx"]).splitlines()
        add(f"uid {u}: on-chain hash and {b['state']}", got[1].split()[0] == "0x" + b["rust_sha256"]
            and int(got[4].split()[0]) == BOND_STATES.index(b["state"]), f"bond {b['idx']}")
    try:
        detail = receipts.verify(rec, v3=v3, read=read_receipt or receipts.read_receipt)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError) as e:
        add("escrow receipts", False, str(e))
    else:
        add("escrow receipts", True, detail)
    return out
