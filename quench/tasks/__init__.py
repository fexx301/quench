"""Task families. Each round draws fresh parameters, so the C target (and its correct
translation) changes every round and answers can't be memorised across rounds."""
from __future__ import annotations

import random
from dataclasses import dataclass
from string import Template
from typing import Callable

from . import (b64tool, calc, crc32, csv_norm, fmt, forth, glob_match, hexdump, inflate, ini, json_min, leb128, lz77, rle,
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

    def render(self, rust_template: str) -> str:
        return Template(rust_template).substitute(self.params)


FAMILIES: dict[str, Family] = {
    m.NAME: Family(m.NAME, m.C, m.RUST_REFERENCE, m.RUST_NAIVE, m.params, m.inputs)
    for m in (wire_frame, rle, crc32, leb128, lz77, tlv, vm, fmt, calc, ini, csv_norm, json_min, utf8_conv, inflate, glob_match, forth,
              b64tool, hexdump, tar_list, url_norm)
}


def make_task(family: str, seed: int) -> Task:
    """Deterministic: the same (family, seed) gives the same task on every validator.
    On chain the seed comes from a finalized block hash."""
    fam = FAMILIES[family]
    params = fam.params(random.Random(f"{family}:{seed}"))
    return Task(family, seed, params, Template(fam.c_template).substitute(params))


def hidden_inputs(task: Task, n: int, salt: str = "hidden") -> list[tuple[bytes, int]]:
    rng = random.Random(f"{task.family}:{task.seed}:{salt}")
    out: list[tuple[bytes, int]] = []
    while len(out) < n:
        out += FAMILIES[task.family].inputs(rng, task.params)
    return out[:n]
