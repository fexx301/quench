"""One scoring round, as pure functions so every validator computes the same result.

Flow: translators commit then reveal Rust -> safe-Rust gate -> hidden tests (inputs seeded by a
block hash that did not exist at commit time) -> survivors plus a canary go to breakers ->
witnesses checked in submission order, first valid break per target wins -> scores.

Emission rounds only: the bonded bounty (translator bond paid to the breaker) settles in
QuenchEscrow for customer jobs, not here.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import build, judge
from .tasks import FAMILIES, Task, hidden_inputs

HIDDEN_TESTS = 120
TRANSLATOR_SHARE = 0.6
BREAKER_SHARE = 0.4
CANARY_VALUE = 0.25          # a canary kill is worth a quarter of a real kill
CANARY_ID = "canary"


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
    for uid, src in subs.items():
        v, wasm = judge.admit_translation(src)
        if wasm is None:
            out[uid] = TranslationResult(v.code, detail=v.detail[:500])
            continue
        verdicts = (judge.check_witness(c_wasm, wasm, d, cap) for d, cap in cases)
        failed = next((v for v in verdicts if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT), None)
        out[uid] = TranslationResult(judge.SEMANTIC_DIVERGENCE_CAUGHT if failed else judge.ACCEPTED,
                                     survived_hidden=failed is None, wasm=wasm,
                                     detail=failed.detail if failed else "")
    return out


def canary(task: Task) -> bytes:
    """A plausible wrong translation the validator plants among real ones.
    shortcut: one fixed bug per family (public in this repo); generate random mutants per round in Stage 3."""
    _, wasm = judge.admit_translation(task.render(FAMILIES[task.family].rust_naive))
    return wasm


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


def score(translations: dict[int, TranslationResult], kills: dict[str, tuple[int, str]],
          breakers: list[int]) -> dict[int, float]:
    """Translators who survive hidden tests and every breaker share TRANSLATOR_SHARE;
    breakers share BREAKER_SHARE by kills (canary kills at CANARY_VALUE)."""
    survivors = [u for u, t in translations.items() if t.survived_hidden and str(u) not in kills]
    tally: dict[int, float] = {b: 0.0 for b in breakers}
    for target, (b, _) in kills.items():
        tally[b] = tally.get(b, 0.0) + (CANARY_VALUE if target == CANARY_ID else 1.0)
    scores = {u: 0.0 for u in translations} | {b: 0.0 for b in breakers}
    for u in survivors:
        scores[u] += TRANSLATOR_SHARE / len(survivors)
    total = sum(tally.values())
    for b, k in tally.items():
        if total:
            scores[b] += BREAKER_SHARE * k / total
    return scores
