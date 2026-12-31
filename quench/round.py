"""One scoring round, as pure functions so every validator computes the same result.

Flow: translators commit then reveal Rust -> safe-Rust gate -> hidden tests (inputs seeded by a
block hash that did not exist at commit time) -> survivors plus a canary go to breakers, who break them
or prove them -> witnesses checked in priority order (shortest first, then a salt lottery), then proofs
(longest first) -> scores.

Every fact has one price and is paid once: a translation, to its translator if it survives or to whoever
breaks it; a proven length, to the first valid proof. So owning several UIDs, planting a bug to "find" it,
or hiding a found one never raises the total. What nobody earns is burned, not shared out.

Emission rounds only: the bonded bounty (translator bond paid to the breaker) settles in
QuenchEscrow for customer jobs, not here.

The C reference's outcomes are computed once per round and reused for every translation, and each
module is instantiated once (sandbox.Runner) rather than per input. The pre-payout audit runs due
entries in parallel, each in its own z3.Context, with the same verdicts as one at a time.
"""
from __future__ import annotations

import hashlib
import os
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import alike, backdoors, build, fuzz, harvest, judge, prove, quality, sandbox
from .tasks import FAMILIES, Task, hidden_inputs

SCORING = 6                  # 6: useless code does not hide a near copy, because only code that the hidden tests need is compared,
                             #    and a broken translation pays the proofs of its last round, so that nobody gains by reporting a bug later
                             # 5: proofs count from a translation's second round on, so that its author has no head start
                             # 4: padding does not hide a near copy, because the C says how much code the work needs
                             # 3: near copies split one share, and the compiled size counts for quality
                             # 2: one price per fact, paid proofs, the rest burned. Rounds without it used 1
HIDDEN_TESTS = 120
TRANSLATOR_SHARE = 0.6   # the price of one round's translations, split over the distinct ones as they enter
BREAKER_SHARE = 0.4      # the price of what breakers can establish about them
CANARY_PART = 0.1        # of the breaker share: finding the canary. The rest is for proofs
RUNGS = (1, 2, 4, 8, 12, 16, 24, 32, 48, 64)  # proven input lengths that pay, each worth the same
INVALID_COST = 0.02      # taken off a breaker's round per UB, malformed or false claim: half of what the canary pays
CANARY_ID = "canary"
BREAK_WINDOW = 20            # rounds a survivor stays open before it pays; scripts/withholding.py row Q-emission: W=3 lets hiding pay up to q≈0.1, W=20 only below q≈0.02
AUDIT_RLIMIT = 20_000_000    # z3 resource units per solve in the pre-payout audit (92/92 held-out backdoors at 2M)
AUDIT_EXECS = 3000           # seeded fuzz executions per audited translation, as in scripts/determinism.py
AUDIT_EFFORT = 100           # millions of prover steps per rung in the audit, about a second. Steps, not time, so validators agree
AUDIT_GATES = 1_000_000      # and the largest circuit, which bounds its memory to about 400 MB


@dataclass
class TranslationResult:
    verdict: str
    survived_hidden: bool = False
    wasm: bytes | None = None
    detail: str = ""
    wasm_sha256: str = ""
    mean_fuel: int = 0
    wasm_bytes: int = 0
    quality: dict = field(default_factory=dict)  # speed, size and quality for survivors, see quality.py


@dataclass
class RoundResult:
    translations: dict[int, TranslationResult]
    kills: dict[str, tuple[int, str]] = field(default_factory=dict)   # target -> (breaker uid, witness hex)
    invalid_witnesses: dict[int, int] = field(default_factory=dict)
    scores: dict[int, float] = field(default_factory=dict)


def representatives(digests: dict[int, str], salt: str) -> dict[int, int]:
    """Choose one UID per compiled module by a deterministic post-commit lottery."""
    owners = {}
    return {u: owners.setdefault(digests[u], u) for u in sorted(
        digests, key=lambda uid: hashlib.sha256(f"{salt}|copy|{uid}".encode()).digest())}


def parts(works: dict[int, tuple[str, bytes]], c: tuple[str, bytes] | None = None, tests: list | None = None) -> dict[int, float]:
    """How a round's slot is divided among its survivors, {uid: (Rust, module)}. What translations have in common is paid once (alike.py),
    however many uids hand it in. All of them stay in and are searched: if one stood for all, a copy with a bug could push out the honest one.
    `c` is the original as (source, module), and `tests` are the hidden ones: only code that they need is compared, and a module that can't be
    read gets nothing. Rounds up to scoring version 5 did without the tests, and up to version 3 without the original."""
    need, read = alike.needs(c) if c else (None, None), works
    if tests is not None:
        with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
            left = pool.map(lambda w: alike.needed(w[0], c[1], tests), works.values())
            read = {u: (*w, ops) for (u, w), ops in zip(works.items(), left) if ops is not None}
    crowd = {u: sum(1.0 if u == v else alike.counts_against(read[u], read[v], need) for v in read) for u in read}
    whole = sum(1 / c for c in crowd.values())
    return {u: 1 / crowd[u] / whole if u in crowd else 0.0 for u in works}


def evaluate_translations(task: Task, subs: dict[int, str], hidden_salt: str) -> dict[int, TranslationResult]:
    c_wasm = build.compile_c(task.c_src)
    cases = hidden_inputs(task, HIDDEN_TESTS, salt=hidden_salt)
    # Precompute C reference outcomes ONCE per round using a single reusable Runner
    c_run = sandbox.Runner(c_wasm)
    c_outcomes = [c_run.run(d, cap) for d, cap in cases]
    if not any(not c.trapped for c in c_outcomes):
        raise ValueError("no comparable C cases")
    out: dict[int, TranslationResult] = {}
    with ThreadPoolExecutor(max(1, min(len(subs), os.cpu_count() or 4))) as pool:  # each compile is its own rustc process
        admitted = dict(zip(subs, pool.map(judge.admit_translation, subs.values())))
    for uid, src in subs.items():
        v, wasm = admitted[uid]
        if wasm is None:
            out[uid] = TranslationResult(v.code, detail=judge.public_detail(v.detail))
            continue
        r_run = sandbox.Runner(wasm)
        failed = None
        total_fuel = c_fuel = valid_n = 0
        for (d, cap), c_out in zip(cases, c_outcomes):
            if c_out.trapped:
                continue
            r_out = r_run.run(d, cap)
            verdict = judge.compare_outcomes(c_out, r_out)
            if verdict.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                failed = verdict
                break
            total_fuel += r_out.fuel
            c_fuel += c_out.fuel
            valid_n += 1
        out[uid] = TranslationResult(
            judge.SEMANTIC_DIVERGENCE_CAUGHT if failed else judge.ACCEPTED,
            survived_hidden=failed is None,
            wasm=wasm,
            detail=failed.detail if failed else "",
            wasm_sha256=hashlib.sha256(wasm).hexdigest(),
            mean_fuel=(total_fuel // valid_n) if valid_n else 0,
            wasm_bytes=len(wasm),
            quality={} if failed else quality.score(c_fuel, total_fuel, task.c_src, src, len(c_wasm), len(wasm)),
        )
    return out


MUTATIONS = [  # (pattern, replacement): small semantic slips of the kind real translations make
    (r"<=", "<"), (r"(?<![<=!>-])<(?![<=])", "<="), (r">=", ">"), (r"(?<![>=-])>(?![>=])", ">="),
    (r"==", "!="), (r"\+ 1\b", "+ 2"), (r"- 1\b", "- 2"), (r"wrapping_add", "wrapping_sub"),
    (r"\b(\d+)u?\b", None), (r"\bi32\b", "u32"), (r"&&", "||"), (r">>", "<<"),
]


def _mutate(src: str, rng: random.Random) -> str | None:
    body_at = src.index("{")  # leave the signature alone
    head, body = src[:body_at], src[body_at:]
    pat, rep = rng.choice(MUTATIONS)
    hits = list(re.finditer(pat, body))
    if not hits:
        return None
    m = rng.choice(hits)
    if rep is None:  # integer literal off by one
        v = int(m.group(1))
        rep = str(v + 1 if v == 0 or rng.random() < 0.5 else v - 1)
    return head + body[:m.start()] + rep + body[m.end():]


def _backdoor(src: str, rng: random.Random) -> tuple[str, bytes, int]:
    """Plant a magic-input branch at the top of `target`, the way a malicious translator would.
    Returns (source, magic, offset)."""
    magic = bytes(rng.randrange(1, 256) for _ in range(4))
    k = rng.randint(0, 6)
    ret = rng.choice([-1, 0, 1, 4]) - rng.randint(0, 3)
    arg = re.search(r"pub fn target\s*\(\s*(?:mut\s+)?(\w+)", src).group(1)  # translators name it freely
    guard = (f"    if {arg}.len() >= {k + 4} && {arg}[{k}..{k + 4}] == [{', '.join(str(b) for b in magic)}]"
             f" {{ return {ret}; }}\n")
    at = src.index("{", src.index("pub fn target")) + 1
    return src[:at] + "\n" + guard + src[at:], magic, k


def _diverges_any(c_outcomes: list[sandbox.Outcome], wasm: bytes, cases: list[tuple[bytes, int]]) -> bool:
    """Short-circuiting divergence check against precomputed C outcomes."""
    r_run = sandbox.Runner(wasm)
    for (d, cap), c_out in zip(cases, c_outcomes):
        if c_out.trapped:
            continue
        if r_run.run(d, cap).observable() != c_out.observable():
            return True
    return False


def canary(task: Task, salt: str, base_src: str | None = None, tries: int = 48) -> tuple[str, bytes]:
    """A fresh wrong translation per round: a mutant or planted backdoor of a surviving submission
    (else the reference), chosen to pass the hidden tests but differ from C somewhere."""
    rng = random.Random(f"canary:{salt}")
    base = base_src or task.render(FAMILIES[task.family].rust_reference)
    c_wasm = build.compile_c(task.c_src)
    c_run = sandbox.Runner(c_wasm)
    cases = hidden_inputs(task, HIDDEN_TESTS, salt=salt)
    probe = hidden_inputs(task, 600, salt=salt + ":probe")
    if rng.random() < 0.5:  # half the canaries are planted backdoors, drawn from several shapes
        # never from the held-out sets (backdoors.heldout2/heldout3): paying breakers to find those would
        # train them on the shapes docs/breaker-tiers.md and docs/audit-heldout.md measure them against
        name, guard, trig = rng.choice(backdoors.shapes(rng))
        src = backdoors.plant(base, guard)
        _, wasm = judge.admit_translation(src)
        if wasm:
            r_run = sandbox.Runner(wasm)
            for d, cap in probe:
                t = trig(d)
                if t is not None and judge.check_witness_runners(c_run, r_run, t, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                    return src, wasm
    # Precompute C reference outcomes ONCE (eliminates up to 48 * 720 redundant C runs!)
    c_probe = [c_run.run(d, cap) for d, cap in probe]
    c_cases = [c_run.run(d, cap) for d, cap in cases]
    fallback = None
    batch_sz = max(4, min(12, os.cpu_count() or 4))
    tried = 0
    with ThreadPoolExecutor(batch_sz) as pool:
        while tried < tries:
            cands = []
            while len(cands) < batch_sz and tried < tries:
                tried += 1
                s = _mutate(base, rng)
                if s:
                    cands.append(s)
            if not cands:
                break
            compiled = list(pool.map(judge.admit_translation, cands))
            for src, (_, wasm) in zip(cands, compiled):
                if wasm is None:
                    continue
                if not _diverges_any(c_probe, wasm, probe):
                    continue  # equivalent mutant, or one too subtle to confirm
                if not _diverges_any(c_cases, wasm, cases):
                    return src, wasm
                fallback = fallback or (src, wasm)
    if fallback:
        return fallback
    src = task.render(FAMILIES[task.family].rust_naive)  # last resort: the family's known bug
    return src, judge.admit_translation(src)[1]


def blind(targets: dict[str, str], salt: str) -> tuple[dict[str, str], dict[str, str]]:
    """Give breakers opaque, salt-derived ids in hash order, so the canary can't be picked out by name.
    Returns (public id -> source, public id -> internal id)."""
    ids = {k: hashlib.sha256(f"{salt}|{k}".encode()).hexdigest()[:12] for k in targets}
    back = {ids[k]: k for k in targets}
    return {i: targets[back[i]] for i in sorted(back)}, back


def judge_witnesses(task: Task, targets: dict[str, bytes], witnesses: list[tuple[int, str, str, int]]):
    """`witnesses` = [(breaker_uid, target_id, input_hex, cap)] in priority order.
    Returns (kills, invalid_count_by_breaker)."""
    if not witnesses:
        return {}, {}
    c_run = sandbox.Runner(build.compile_c(task.c_src))
    r_runs: dict[str, sandbox.Runner] = {}
    kills: dict[str, tuple[int, str]] = {}
    invalid: dict[int, int] = {}
    for breaker, target, hexdata, cap in witnesses:
        if target not in targets or target in kills:
            continue
        try:
            if not isinstance(hexdata, str):
                raise TypeError(judge.WITNESS_NOT_REVEALED)
            cap_i = int(cap)
            if cap_i < 0 or cap_i > 4096:
                raise ValueError("cap out of range")
            data = bytes.fromhex(hexdata)
            if len(data) > 4096:
                raise ValueError("witness over 4096 bytes")
            rr = r_runs.get(target)
            if rr is None:
                rr = r_runs[target] = sandbox.Runner(targets[target])
            v = judge.check_witness_runners(c_run, rr, data, cap_i)
        except (ValueError, TypeError, OverflowError):
            invalid[breaker] = invalid.get(breaker, 0) + 1
            continue
        if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            kills[target] = (breaker, hexdata)
        elif v.code == judge.C_UB_OUT_OF_DOMAIN:
            invalid[breaker] = invalid.get(breaker, 0) + 1
    return kills, invalid


def assign_targets(pids: list[str], back: dict[str, str], breakers: list[int], salt: str, per_target: float,
                   round_s: float) -> dict[int, set[str]]:
    """Which blinded targets each breaker gets this round. Everyone gets everything while it fits in
    `round_s` at `per_target` seconds each. Beyond that, a salt-ordered rotation gives each breaker an
    equal slice and the canary goes to all, so every target is covered whenever breakers x slice >= targets."""
    canary_ids = [p for p in pids if back.get(p) == CANARY_ID]
    rest = sorted((p for p in pids if back.get(p) != CANARY_ID), key=lambda p: hashlib.sha256(f"{salt}|{p}".encode()).digest())
    k = max(1, int(round_s // per_target) - len(canary_ids))
    if len(rest) <= k:
        return {b: set(pids) for b in breakers}
    order = sorted(breakers, key=lambda b: hashlib.sha256(f"{salt}|breaker{b}".encode()).digest())
    return {b: set(canary_ids) | {rest[(j * k + i) % len(rest)] for i in range(k)} for j, b in enumerate(order)}


def due(pending: list[dict], kills: dict, live: bool, window: int = BREAK_WINDOW) -> list[dict]:
    """Survivors that mature this round unless the audit breaks them."""
    return [e for e in pending if e["id"] not in kills and e["age"] >= window] if live else []


def _audit_one(e: dict, task: Task, salt: str, corpus: list[tuple[bytes, int]] | None) -> tuple[str, tuple[str, int] | None]:
    _, wasm = judge.admit_translation(e["rust"])
    if wasm is None:
        return e["id"], None
    c = build.compile_c(task.c_src)
    c_run = sandbox.Runner(c)
    r_run = sandbox.Runner(wasm)
    seeds = corpus if corpus is not None else hidden_inputs(task, 64, salt=f"audit:{salt}:{e['id']}")
    seed = int(hashlib.sha256(f"{salt}|audit|{e['id']}".encode()).hexdigest()[:8], 16)
    hit = prove.climb(c, wasm, RUNGS, examples=seeds, seconds=600, effort=AUDIT_EFFORT, gates=AUDIT_GATES)[1]
    if hit:
        return e["id"], (hit[0].hex(), hit[1])
    # Lazy symbolic search in isolated z3.Context(): exits immediately on first witness!
    for d, cap in harvest.iter_candidates(e["rust"], seeds, rlimit=AUDIT_RLIMIT):
        if judge.check_witness_runners(c_run, r_run, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            hit = (d, cap)
            break
    if hit is None:
        hit = fuzz.find_divergence(c, wasm, budget_s=1e9, seed=seed, corpus=seeds,
                                   tokens=fuzz.constants(wasm, e["rust"]), max_execs=AUDIT_EXECS,
                                   use_native=False)
    return e["id"], (hit[0].hex(), hit[1]) if hit else None


def audit(entries: list[dict], tasks: dict[str, Task], salt: str,
          corpus: list[tuple[bytes, int]] | None = None) -> dict[str, tuple[str, int]]:
    """Pre-payout audit. Breakers have had the whole window; before a survivor pays, the validator runs
    the prover, the symbolic tier and a seeded fuzz on it itself. A bug that some input within the audit's
    proven length triggers can never be paid for. Budgets are counts (prover steps, z3 rlimit, fuzz
    executions) and the fuzz seed comes from the round salt, so every validator reaches the same verdict.
    `corpus` replaces the family generator's seeds (a customer job has no family: its examples).
    Due entries are audited in parallel; each owns its z3.Context, so the result equals auditing them
    one at a time. Returns {entry id: (witness hex, cap)}; a translation broken here pays nobody."""
    if not entries:
        return {}
    if len(entries) == 1:
        eid, hit = _audit_one(entries[0], tasks[entries[0]["task_id"]], salt, corpus)
        return {eid: hit} if hit else {}
    out: dict[str, tuple[str, int]] = {}
    with ThreadPoolExecutor(min(len(entries), os.cpu_count() or 4)) as pool:
        futs = [pool.submit(_audit_one, e, tasks[e["task_id"]], salt, corpus) for e in entries]
        for fut in futs:
            eid, hit = fut.result()
            if hit:
                out[eid] = hit
    return out


def new_rungs(before: int, now: int) -> int:
    """How many paying lengths a proof up to `now` bytes adds to one up to `before`."""
    return sum(before < r <= now for r in RUNGS)


def provable(pending: list[dict]) -> set[str]:
    """The translations that a proof can be paid for in this round: those shown to breakers in an earlier one. Their author could begin
    before anybody else had seen them. This way everybody has had the time between two rounds. One that breaks in this round counts as well.
    Otherwise whoever finds a bug would first collect the proofs for shorter inputs, and report it a round later."""
    return {e["id"] for e in pending if e["age"] > 0}


def judge_proofs(c_wasm: dict[str, bytes], targets: dict[str, bytes], proven: dict[str, int],
                 claims: list[tuple[int, str, int, str]], fetch, salt: str,
                 seconds: float = 300, last=frozenset(), known=None) -> tuple[dict[str, dict], dict[int, int]]:
    """Check breakers' claims that no input of up to N bytes tells a target from its C.

    `claims` = [(breaker_uid, target_id, bytes, sha256)]. For each target the longest claim is fetched and checked
    first, and the first that holds takes every rung not yet proven. Ties go by a salt lottery, like witnesses.
    A false or undelivered claim costs its breaker and ends their proofs for the round, so it can waste one check.
    After `seconds` the rest wait for the next round, at no cost to anyone, so a crowd of them cannot stall a validator.
    Nor can a crowd keep honest proofs waiting round after round: the breakers in `last`, whose latest claim was false, go last. And a new
    key loses nothing by a false claim, so those who are not in `known`, because no proof of theirs has held yet, get half of the time until
    everybody else has had a turn.
    Returns ({target: {"uid", "bytes", "sha256", "proof"}}, {uid: invalid count})."""
    accepted: dict[str, dict] = {}
    invalid: dict[int, int] = {}
    end, unknown = time.monotonic() + seconds, seconds / 2
    queue = sorted(claims, key=lambda c: (c[0] in last, -c[2], hashlib.sha256(f"{salt}|proof|{c[0]}".encode()).digest()))
    for turn, (uid, target, n, digest) in enumerate(queue):  # grows at its end while it is walked
        if uid in invalid or target in accepted or not targets.get(target) or not new_rungs(proven.get(target, 0), n):
            continue
        new = known is not None and uid not in known
        if new and unknown <= 0 and turn < len(claims):
            queue.append((uid, target, n, digest))
            continue
        start = time.monotonic()
        if start > end:
            break
        try:
            proof = fetch(uid, digest)
            if hashlib.sha256(proof).hexdigest() != digest or prove.check(c_wasm[target], targets[target], proof)["bytes"] != n:
                raise ValueError("not the proof that was claimed")
        except Exception:  # whatever an untrusted reply does wrong, the claim did not hold
            invalid[uid] = 1
            continue
        finally:
            unknown -= new * (time.monotonic() - start)
        accepted[target] = {"uid": uid, "bytes": n, "sha256": digest, "proof": proof}
    return accepted, invalid


def price(entry: dict) -> float:
    """What one translation is worth, whoever ends up with it. `part` is its share of its round's slot, fixed on entry."""
    return TRANSLATOR_SHARE * entry.get("part", 1.0) * entry.get("quality", 1.0)


def settle(pending: list[dict], kills: dict[str, tuple[int, str]], breakers: list[int],
           window: int = BREAK_WINDOW, live: bool = True,
           audited: frozenset[str] | set[str] = frozenset(),
           invalid: dict[int, int] | None = None,
           proofs: dict[str, dict] | None = None) -> tuple[dict[int, float], list[dict], list[dict]]:
    """Break-window settlement.

    `pending` holds surviving translations, each {"id", "uid", "age", "part", "quality", ...}, already
    including this round's new survivors. One that lasts `window` rounds unbroken matures and pays its
    translator price(entry). A kill inside the window pays the breaker that same amount instead, so a
    coalition gains nothing by planting a bug and reporting it, and loses by hiding one it found.
    `audited` holds due survivors the validator's own audit broke: they leave unpaid.

    `proofs` = {id: {"uid", "bytes"}} from judge_proofs. Each new rung pays its breaker once, also for a target
    killed in the same round. Finding the canary pays CANARY_PART of the breaker share.
    A round is `live` only if some breaker found its canary, which shows that breakers were reachable and
    able; a round that isn't live ages nothing, so knocking breakers offline can't run out a backdoor's window.
    `invalid` counts a breaker's bad witnesses and proofs; each costs INVALID_COST (floored at 0).

    Scores are absolute: nobody's depends on what others earned, and burn() accounts for the rest. Only if a
    round owes more than 1 in total is everyone scaled down together.
    Returns (scores, still_pending, matured)."""
    proofs = proofs or {}
    ripe = {e["id"] for e in due(pending, kills, live, window)}
    matured = [e for e in pending if e["id"] in ripe and e["id"] not in audited]
    earned: dict[int, float] = {b: 0.0 for b in breakers}
    still = []
    for e in pending:
        got = proofs.get(e["id"])
        if got:
            rung = BREAKER_SHARE * (1 - CANARY_PART) / len(RUNGS) * e.get("part", 1.0)
            earned[got["uid"]] = earned.get(got["uid"], 0.0) + rung * new_rungs(e.get("proven", 0), got["bytes"])
            e = {**e, "proven": max(e.get("proven", 0), got["bytes"])}
        if e["id"] in kills:
            b = kills[e["id"]][0]
            earned[b] = earned.get(b, 0.0) + price(e)
            continue
        if e["id"] not in ripe:
            still.append({**e, "age": e["age"] + 1} if live else e)
    if CANARY_ID in kills:
        b = kills[CANARY_ID][0]
        earned[b] = earned.get(b, 0.0) + BREAKER_SHARE * CANARY_PART
    for b, count in (invalid or {}).items():
        if b in earned:
            earned[b] = max(0.0, earned[b] - INVALID_COST * count)
    scores: dict[int, float] = {e["uid"]: 0.0 for e in pending} | earned
    for e in matured:
        scores[e["uid"]] += price(e)
    total = sum(scores.values())
    return {u: v / max(1.0, total) for u, v in scores.items()}, still, matured


def burn(scores: dict[int, float], owner_uid: int) -> dict[int, float]:
    """Give what nobody earned to the subnet owner's key. The chain burns weight set there."""
    rest = max(0.0, 1.0 - sum(scores.values()))
    return {**scores, owner_uid: scores.get(owner_uid, 0.0) + rest}
