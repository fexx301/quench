"""One scoring round, as pure functions so every validator computes the same result.

Flow: translators commit then reveal Rust -> safe-Rust gate -> hidden tests (inputs seeded by a
block hash that did not exist at commit time) -> survivors plus a canary go to breakers ->
witnesses checked in priority order (shortest first, then a salt lottery), first valid break per
target wins -> scores.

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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import backdoors, build, fuzz, harvest, judge, sandbox
from .tasks import FAMILIES, Task, hidden_inputs

HIDDEN_TESTS = 120
TRANSLATOR_SHARE = 0.6
BREAKER_SHARE = 0.4
CANARY_VALUE = 0.25          # a canary kill is worth a quarter of a real kill
INVALID_WITNESS_PENALTY = 0.1  # per UB/malformed witness submitted by a breaker
CANARY_ID = "canary"
BREAK_WINDOW = 20            # rounds a survivor stays open before it pays; scripts/withholding.py row Q-emission: W=3 lets hiding pay up to q≈0.1, W=20 only below q≈0.02
AUDIT_RLIMIT = 20_000_000    # z3 resource units per solve in the pre-payout audit (92/92 held-out backdoors at 2M)
AUDIT_EXECS = 3000           # seeded fuzz executions per audited translation, as in scripts/determinism.py


@dataclass
class TranslationResult:
    verdict: str
    survived_hidden: bool = False
    wasm: bytes | None = None
    detail: str = ""
    wasm_sha256: str = ""
    mean_fuel: int = 0
    wasm_bytes: int = 0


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
        total_fuel = valid_n = 0
        for (d, cap), c_out in zip(cases, c_outcomes):
            if c_out.trapped:
                continue
            r_out = r_run.run(d, cap)
            verdict = judge.compare_outcomes(c_out, r_out)
            if verdict.code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
                failed = verdict
                break
            total_fuel += r_out.fuel
            valid_n += 1
        out[uid] = TranslationResult(
            judge.SEMANTIC_DIVERGENCE_CAUGHT if failed else judge.ACCEPTED,
            survived_hidden=failed is None,
            wasm=wasm,
            detail=failed.detail if failed else "",
            wasm_sha256=hashlib.sha256(wasm).hexdigest(),
            mean_fuel=(total_fuel // valid_n) if valid_n else 0,
            wasm_bytes=len(wasm),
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
    hit = None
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
    the symbolic tier and a seeded fuzz on it itself. Budgets are counts (z3 rlimit, fuzz executions)
    and the fuzz seed comes from the round salt, so every validator reaches the same verdict.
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


def settle(pending: list[dict], kills: dict[str, tuple[int, str]], breakers: list[int],
           window: int = BREAK_WINDOW, live: bool = True,
           audited: frozenset[str] | set[str] = frozenset(),
           invalid: dict[int, int] | None = None) -> tuple[dict[int, float], list[dict], list[dict]]:
    """Break-window settlement (design C in emission form).

    `pending` holds surviving translations, each {"id", "uid", "age", ...}, already including this
    round's new survivors at age 0. A survivor that lasts `window` rounds unbroken matures and pays
    its translator. A kill inside the window pays the breaker instead: the translator's pending reward
    moves to the killer, so hiding a bug you found forfeits it. Canary kills pay CANARY_VALUE, which
    keeps breakers working when real bugs are rare.
    A round is `live` only if some breaker found its canary, which proves the break market was
    working; a round that isn't live ages nothing, so knocking breakers offline (or running only lazy
    ones) can't run out a backdoor's window.
    `audited` holds due survivors the validator's own audit broke: they leave the pool unpaid and still
    count in the maturity split, so a co-maturing translator doesn't collect their share.

    The translator share is split per distinct compiled translation: entries with the same
    `wasm_sha256` (copies) share one slot instead of each taking one. When two or more distinct
    translations mature together, 80% of the share is split equally and 20% in proportion to inverse
    mean fuel on the hidden tests (faster code earns more). `invalid` counts a breaker's malformed or
    out-of-domain witnesses; each costs INVALID_WITNESS_PENALTY of its kill tally (floored at 0).
    Returns (scores, still_pending, matured)."""
    killed = {e["id"] for e in pending if e["id"] in kills}
    ripe = due(pending, kills, live, window)
    matured = [e for e in ripe if e["id"] not in audited]
    if live:
        still = [{**e, "age": e["age"] + 1} for e in pending if e["id"] not in killed and e["age"] < window]
    else:
        still = [e for e in pending if e["id"] not in killed]
    tally: dict[int, float] = {b: 0.0 for b in breakers}
    for target, (b, _) in kills.items():
        tally[b] = tally.get(b, 0.0) + (CANARY_VALUE if target == CANARY_ID else 1.0)
    if invalid:
        for b, cnt in invalid.items():
            if cnt > 0 and b in tally:
                tally[b] = max(0.0, tally[b] - INVALID_WITNESS_PENALTY * cnt)
    scores: dict[int, float] = {e["uid"]: 0.0 for e in pending} | {b: 0.0 for b in breakers}
    if ripe:
        # Cluster ripe entries by compiled WASM digest (when recorded) to prevent identical-copy Sybil dilution
        clusters: dict[str, list[dict]] = {}
        for e in ripe:
            key = e.get("wasm_sha256") or e["id"]
            clusters.setdefault(key, []).append(e)
        # Optional efficiency weight (80% base + 20% inverse fuel) when multiple distinct clusters mature
        has_fuel = len(clusters) > 1 and all(c[0].get("mean_fuel", 0) > 0 for c in clusters.values())
        if has_fuel:
            inv_fuels = {k: 1.0 / max(1, cs[0]["mean_fuel"]) for k, cs in clusters.items()}
            inv_sum = sum(inv_fuels.values())
            cluster_share = {
                k: TRANSLATOR_SHARE * (0.8 / len(clusters) + 0.2 * inv_fuels[k] / inv_sum)
                for k in clusters
            }
        else:
            cluster_share = {k: TRANSLATOR_SHARE / len(clusters) for k in clusters}
        for k, cs in clusters.items():
            per_entry = cluster_share[k] / len(cs)
            for e in cs:
                if e["id"] not in audited:
                    scores[e["uid"]] += per_entry
    total = sum(tally.values())
    for b, k in tally.items():
        if total:
            scores[b] += BREAKER_SHARE * k / total
    return scores, still, matured
