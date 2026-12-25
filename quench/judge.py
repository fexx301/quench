"""Deterministic verdicts. AI proposes (miners); this code decides."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import build, sandbox

# Machine-readable verdicts
UNSAFE_RUST_REJECTED = "UNSAFE_RUST_REJECTED"
COMPILE_FAILED = "COMPILE_FAILED"
C_FUEL_EXHAUSTED = "C_FUEL_EXHAUSTED"
C_UB_OUT_OF_DOMAIN = "C_UB_OUT_OF_DOMAIN"          # the witness makes C itself undefined: not a valid break
SEMANTIC_DIVERGENCE_CAUGHT = "SEMANTIC_DIVERGENCE_CAUGHT"
NO_DIVERGENCE = "NO_DIVERGENCE"
ACCEPTED = "ACCEPTED"
REVEAL_MISMATCH = "REVEAL_MISMATCH"                  # revealed Rust doesn't hash to the translator's commitment
WITNESS_NOT_REVEALED = "WITNESS_NOT_REVEALED"        # a kill claim without a well-formed input to replay
INSUFFICIENT_VALIDATOR_CONSENSUS = "INSUFFICIENT_VALIDATOR_CONSENSUS"  # escrow: fewer than `quorum` validators attested
FORBIDDEN_CONSTRUCT = "FORBIDDEN_CONSTRUCT"          # source could read the judge's files or environment at compile time
PROOF_REJECTED = "PROOF_REJECTED"                    # a proof claim that did not hold, or never arrived
ALREADY_PROVEN = "ALREADY_PROVEN"                    # each length is paid once
NO_GAIN = "NO_GAIN"                                  # an attack that is allowed, and earns nothing


@dataclass
class Verdict:
    code: str
    detail: str = ""
    c: sandbox.Outcome | None = None
    rust: sandbox.Outcome | None = None
    extra: dict = field(default_factory=dict)


def admit_translation(rust_src: str) -> tuple[Verdict, bytes | None]:
    """Gate a translator submission: must compile as safe Rust."""
    try:
        return Verdict(ACCEPTED), build.compile_rust(rust_src)
    except build.CompileError as e:
        code = FORBIDDEN_CONSTRUCT if e.forbidden else UNSAFE_RUST_REJECTED if e.unsafe else COMPILE_FAILED
        return Verdict(code, e.log), None


def public_detail(log: str, n: int = 500) -> str:
    """The part of a compiler log that goes into the published round record: the error lines only,
    never quoted source or file contents."""
    return "\n".join(l for l in log.splitlines() if re.match(r"(error|forbidden)\b", l))[:n]


def reference_trap(c: sandbox.Outcome) -> Verdict:
    if c.out_of_fuel:
        return Verdict(C_FUEL_EXHAUSTED, "C exceeded the execution budget", c=c)
    return Verdict(C_UB_OUT_OF_DOMAIN, "C reference trapped outside the comparison domain", c=c)


def compare_outcomes(c: sandbox.Outcome, r: sandbox.Outcome) -> Verdict:
    """Compare already-computed C and Rust outcomes."""
    if c.trapped:
        return reference_trap(c)
    if r.observable() != c.observable():
        return Verdict(SEMANTIC_DIVERGENCE_CAUGHT, f"C={c.observable()!r} Rust={r.observable()!r}", c=c, rust=r)
    return Verdict(NO_DIVERGENCE, c=c, rust=r)


def check_witness_runners(c_runner: sandbox.Runner, rust_runner: sandbox.Runner,
                          data: bytes, cap: int = 4096) -> Verdict:
    """Fast witness check using pre-instantiated reusable WASM runners (bit-identical to `check_witness`)."""
    c = c_runner.run(data, cap)
    if c.trapped:
        return reference_trap(c)
    r = rust_runner.run(data, cap)
    return compare_outcomes(c, r)


def check_witness(c_wasm: bytes, rust_wasm: bytes, data: bytes, cap: int = 4096) -> Verdict:
    """Does `data` prove the translation differs from C?
    Valid only if C runs without undefined behaviour and within fuel."""
    c = sandbox.run(c_wasm, data, cap)
    if c.trapped:
        return reference_trap(c)
    r = sandbox.run(rust_wasm, data, cap)
    return compare_outcomes(c, r)
