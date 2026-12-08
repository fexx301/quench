"""Deterministic verdicts. AI proposes (miners); this code decides."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import build, sandbox

# Machine-readable verdicts
UNSAFE_RUST_REJECTED = "UNSAFE_RUST_REJECTED"
COMPILE_FAILED = "COMPILE_FAILED"
C_UB_OUT_OF_DOMAIN = "C_UB_OUT_OF_DOMAIN"          # the witness makes C itself undefined: not a valid break
SEMANTIC_DIVERGENCE_CAUGHT = "SEMANTIC_DIVERGENCE_CAUGHT"
NO_DIVERGENCE = "NO_DIVERGENCE"
ACCEPTED = "ACCEPTED"
REVEAL_MISMATCH = "REVEAL_MISMATCH"                  # revealed Rust doesn't hash to the translator's commitment
WITNESS_NOT_REVEALED = "WITNESS_NOT_REVEALED"        # a kill claim without a well-formed input to replay
INSUFFICIENT_VALIDATOR_CONSENSUS = "INSUFFICIENT_VALIDATOR_CONSENSUS"  # escrow: fewer than `quorum` validators attested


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
        return Verdict(UNSAFE_RUST_REJECTED if e.unsafe else COMPILE_FAILED, e.log), None


def check_witness(c_wasm: bytes, rust_wasm: bytes, data: bytes, cap: int = 4096) -> Verdict:
    """Does `data` prove the translation differs from C?
    Valid only if C runs without undefined behaviour and within fuel."""
    c = sandbox.run(c_wasm, data, cap)
    if c.trapped:
        return Verdict(C_UB_OUT_OF_DOMAIN, "C reference traps (UB or fuel) on this input", c=c)
    r = sandbox.run(rust_wasm, data, cap)
    if r.observable() != c.observable():
        return Verdict(SEMANTIC_DIVERGENCE_CAUGHT, f"C={c.observable()!r} Rust={r.observable()!r}", c=c, rust=r)
    return Verdict(NO_DIVERGENCE, c=c, rust=r)
