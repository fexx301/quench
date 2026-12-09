"""Task families. Each round draws fresh family parameters and wraps the family program in a freshly
generated output stage (quench/gen.py), both from a seed revealed only after the round. The parameters
alone are visible literals; the stage is what a miner can't rebuild from this repo."""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from string import Template
from typing import Callable

from .. import gen

from . import (b64tool, calc, crc32, csv_norm, dn_expand, fmt, forth, glob_match, hexdump, inet_pton, inflate, ini, json_min, leb128, lz77, rle, siphash,
               tar_list, tlv, url_norm, utf8_conv, vm, wire_frame)


@dataclass(frozen=True)
class Family:
    name: str
    c_template: str
    rust_reference: str     # a correct translation (baseline miner, tests)
    rust_naive: str         # a plausible wrong translation (tests, canary seed)
    params: Callable[[random.Random], dict]
    inputs: Callable[[random.Random, dict], list[tuple[bytes, int]]]


@dataclass(frozen=True)
class Task:
    family: str
    seed: int
    params: dict
    c_src: str
    stage: dict | None = None  # None only for bare family programs (family acceptance checks)

    def render(self, rust_template: str) -> str:
        """The family's Rust for this task's parameters, wrapped in this task's stage."""
        core = Template(rust_template).substitute(self.params)
        return gen.wrap_rust(core, self.stage) if self.stage else core


FAMILIES: dict[str, Family] = {
    m.NAME: Family(m.NAME, m.C, m.RUST_REFERENCE, m.RUST_NAIVE, m.params, m.inputs)
    for m in (wire_frame, rle, crc32, leb128, lz77, tlv, vm, fmt, calc, ini, csv_norm, json_min, utf8_conv, inflate, glob_match, forth,
              b64tool, hexdump, tar_list, url_norm, dn_expand, inet_pton, siphash)
}


def make_task(family: str, seed: int, staged: bool = True) -> Task:
    """Deterministic: the same (family, seed) gives the same task on every validator.
    Live, the seed mixes validator-private randomness (committed a round ahead) with a block hash."""
    fam = FAMILIES[family]
    params = fam.params(random.Random(f"{family}:{seed}"))
    core = Template(fam.c_template).substitute(params)
    if not staged:
        return Task(family, seed, params, core)
    s = gen.stage(random.Random(f"stage:{family}:{seed}"))
    return Task(family, seed, params, gen.wrap_c(core, s), s)


def seed_commit(secret: str) -> str:
    """What record n publishes about the secret round n+1 will use."""
    return hashlib.sha256(f"quench-seed|{secret}".encode()).hexdigest()


# The families live rounds picked from before records named their list (Dec 9, 2026). Adding a family
# changes `h % len`, so each record stores the list it used and re-checks pick from that list.
FAMILIES_V1 = ["b64tool", "calc", "crc32", "csv_norm", "fmt", "forth", "glob_match", "hexdump", "inflate", "ini", "json_min",
               "leb128", "lz77", "rle", "tar_list", "tlv", "url_norm", "utf8_conv", "vm", "wire_frame"]


def pick_task(secret: str, block_hash: str, families: list[str] | None = None) -> Task:
    """The round's task: the validator's secret (committed a round earlier, revealed in this round's record)
    mixed with the round's block hash, so neither miners (no secret) nor the validator (no block hash when
    it committed) can choose or foresee it. 64-bit seeds: too many to search for one whose stage matches."""
    h = int.from_bytes(hashlib.sha256(f"quench-task|{secret}|{block_hash}".encode()).digest(), "big")
    fams = families or sorted(FAMILIES)
    return make_task(fams[h % len(fams)], h >> 64 & (2 ** 64 - 1))


def hidden_inputs(task: Task, n: int, salt: str = "hidden") -> list[tuple[bytes, int]]:
    rng = random.Random(f"{task.family}:{task.seed}:{salt}")
    out: list[tuple[bytes, int]] = []
    while len(out) < n:
        out += FAMILIES[task.family].inputs(rng, task.params)
    return out[:n]
