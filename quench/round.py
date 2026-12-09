"""One scoring round, as pure functions so every validator computes the same result.

Flow: translators commit then reveal Rust -> safe-Rust gate -> hidden tests (inputs seeded by a
block hash that did not exist at commit time) -> survivors plus a canary go to breakers ->
witnesses checked in submission order, first valid break per target wins -> scores.

Emission rounds only: the bonded bounty (translator bond paid to the breaker) settles in
QuenchEscrow for customer jobs, not here.
"""
from __future__ import annotations

import hashlib
import os
import random
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import backdoors, build, fuzz, harvest, judge
from .tasks import FAMILIES, Task, hidden_inputs

HIDDEN_TESTS = 120
TRANSLATOR_SHARE = 0.6
BREAKER_SHARE = 0.4
CANARY_VALUE = 0.25          # a canary kill is worth a quarter of a real kill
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


@dataclass
class RoundResult:
    translations: dict[int, TranslationResult]
    kills: dict[str, tuple[int, str]] = field(default_factory=dict)   # target -> (breaker uid, witness hex)
    invalid_witnesses: dict[int, int] = field(default_factory=dict)
    scores: dict[int, float] = field(default_factory=dict)


def evaluate_translations(task: Task, subs: dict[int, str], hidden_salt: str) -> dict[int, TranslationResult]:
    c_wasm = build.compile_c(task.c_src)
    cases = hidden_inputs(task, HIDDEN_TESTS, salt=hidden_salt)
    out: dict[int, TranslationResult] = {}
    with ThreadPoolExecutor(max(1, min(len(subs), os.cpu_count() or 4))) as pool:  # each compile is its own rustc process
        admitted = dict(zip(subs, pool.map(judge.admit_translation, subs.values())))
    for uid, src in subs.items():
        v, wasm = admitted[uid]
        if wasm is None:
            out[uid] = TranslationResult(v.code, detail=judge.public_detail(v.detail))
            continue
        verdicts = (judge.check_witness(c_wasm, wasm, d, cap) for d, cap in cases)
        failed = next((v for v in verdicts if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT), None)
        out[uid] = TranslationResult(judge.SEMANTIC_DIVERGENCE_CAUGHT if failed else judge.ACCEPTED,
                                     survived_hidden=failed is None, wasm=wasm,
                                     detail=failed.detail if failed else "")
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


def canary(task: Task, salt: str, base_src: str | None = None, tries: int = 48) -> tuple[str, bytes]:
    """A fresh wrong translation per round: a mutant of a surviving submission (else the reference),
    chosen to pass the visible hidden tests but differ from C somewhere, so it looks like a survivor."""
    rng = random.Random(f"canary:{salt}")
    base = base_src or task.render(FAMILIES[task.family].rust_reference)
    c_wasm = build.compile_c(task.c_src)
    cases = hidden_inputs(task, HIDDEN_TESTS, salt=salt)
    probe = hidden_inputs(task, 600, salt=salt + ":probe")
    if rng.random() < 0.5:  # half the canaries are planted backdoors, drawn from several shapes
        name, guard, trig = rng.choice(backdoors.shapes(rng))
        src = backdoors.plant(base, guard)
        _, wasm = judge.admit_translation(src)
        fired = [(t, cap) for d, cap in probe if (t := trig(d)) is not None]
        if wasm and any(judge.check_witness(c_wasm, wasm, t, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT
                        for t, cap in fired):
            return src, wasm
    fallback = None
    for _ in range(tries):
        src = _mutate(base, rng)
        if not src:
            continue
        _, wasm = judge.admit_translation(src)
        if wasm is None:
            continue
        diverges = [judge.check_witness(c_wasm, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in probe]
        if not any(diverges):
            continue  # equivalent mutant, or one too subtle to confirm
        if not any(judge.check_witness(c_wasm, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in cases):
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
    """`witnesses` = [(breaker_uid, target_id, input_hex, cap)] in submission order.
    Returns (kills, invalid_count_by_breaker)."""
    c_wasm = build.compile_c(task.c_src)
    kills: dict[str, tuple[int, str]] = {}
    invalid: dict[int, int] = {}
    for breaker, target, hexdata, cap in witnesses:
        if target not in targets or target in kills:
            continue
        try:
            if not isinstance(hexdata, str):
                raise TypeError(judge.WITNESS_NOT_REVEALED)
            data = bytes.fromhex(hexdata)
            v = judge.check_witness(c_wasm, targets[target], data, int(cap))
        except (ValueError, TypeError):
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
    canary = [p for p in pids if back.get(p) == CANARY_ID]
    rest = sorted((p for p in pids if back.get(p) != CANARY_ID), key=lambda p: hashlib.sha256(f"{salt}|{p}".encode()).digest())
    k = max(1, int(round_s // per_target) - len(canary))
    if len(rest) <= k:
        return {b: set(pids) for b in breakers}
    order = sorted(breakers, key=lambda b: hashlib.sha256(f"{salt}|breaker{b}".encode()).digest())
    return {b: set(canary) | {rest[(j * k + i) % len(rest)] for i in range(k)} for j, b in enumerate(order)}


def due(pending: list[dict], kills: dict, live: bool, window: int = BREAK_WINDOW) -> list[dict]:
    """Survivors that mature this round unless the audit breaks them."""
    return [e for e in pending if e["id"] not in kills and e["age"] >= window] if live else []


def audit(entries: list[dict], tasks: dict[str, Task], salt: str,
          corpus: list[tuple[bytes, int]] | None = None) -> dict[str, tuple[str, int]]:
    """Pre-payout audit. Breakers have had the whole window; before a survivor pays, the validator runs
    the symbolic tier and a seeded fuzz on it itself. Budgets are counts (z3 rlimit, fuzz executions)
    and the fuzz seed comes from the round salt, so every validator reaches the same verdict.
    `corpus` replaces the family generator's seeds (a customer job has no family: its examples).
    Returns {entry id: (witness hex, cap)}; a translation broken here pays nobody (see settle)."""
    out = {}
    for e in entries:
        task = tasks[e["task_id"]]
        _, wasm = judge.admit_translation(e["rust"])
        if wasm is None:
            continue
        c = build.compile_c(task.c_src)
        seeds = corpus if corpus is not None else hidden_inputs(task, 64, salt=f"audit:{salt}:{e['id']}")
        seed = int(hashlib.sha256(f"{salt}|audit|{e['id']}".encode()).hexdigest()[:8], 16)
        with harvest.Z3_LOCK:
            harvest.z3.z3._main_ctx = None  # a fresh z3 context: models depend on a context's history, and a replay starts clean
            cands = harvest.candidates(e["rust"], seeds, rlimit=AUDIT_RLIMIT)
        found = [(d, cap) for d, cap in cands
                 if judge.check_witness(c, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT]
        hit = found[0] if found else fuzz.find_divergence(c, wasm, budget_s=1e9, seed=seed, corpus=seeds,
                                                          tokens=fuzz.constants(wasm, e["rust"]), max_execs=AUDIT_EXECS)
        if hit:
            out[e["id"]] = (hit[0].hex(), hit[1])
    return out


def settle(pending: list[dict], kills: dict[str, tuple[int, str]], breakers: list[int],
           window: int = BREAK_WINDOW, live: bool = True,
           audited: frozenset[str] | set[str] = frozenset()) -> tuple[dict[int, float], list[dict], list[dict]]:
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
    scores: dict[int, float] = {e["uid"]: 0.0 for e in pending} | {b: 0.0 for b in breakers}
    for e in matured:
        scores[e["uid"]] += TRANSLATOR_SHARE / len(ripe)
    total = sum(tally.values())
    for b, k in tally.items():
        if total:
            scores[b] += BREAKER_SHARE * k / total
    return scores, still, matured
