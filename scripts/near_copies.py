"""What do ten faces of one translation earn? Attacks quench/alike.py with cheap disguises, padding and a giant. Takes about a minute.

  python scripts/near_copies.py

The programs are the unseen benchmark's (docs/unseen-v1): real C functions that a language model translated, and our rules as well.
"""
from __future__ import annotations

import json
import random
import re
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import alike, build, quality, rules  # noqa: E402

HEADER = re.compile(r"#!\[[^\]]*\]")
TARGET = re.compile(r"pub fn target\s*\(\s*(?:mut\s+)?(\w+)\s*:[^,]*,\s*(?:mut\s+)?(\w+)")


def programs() -> tuple[list[str], list[str], list[str]]:
    """A model's translations, our rules' translations of the same functions, and everything the model solved."""
    docs = ROOT / "docs/unseen-v1"
    c = {(r := json.loads(line))["c_sha256"]: r["c"] for line in (docs / "pool.jsonl").open()}
    model, ruled = ({r["c_sha256"]: r.get("rust") for r in map(json.loads, (docs / f"results-{n}.jsonl").open()) if r["outcome"] == "solved"} for n in ("haiku", "rules"))
    both = sorted(model.keys() & ruled.keys())
    return [model[k] for k in both], [rules.translate(c[k]) for k in both], sorted(model.values(), key=len)


def compiled(rust: str):
    try:
        return rust, build.compile_rust(rust)
    except build.CompileError:
        return None


def begin(rust: str, line: str) -> str:
    """`line` as the first thing that target() does, with {i} and {o} for its arguments."""
    m = TARGET.search(rust)
    at = rust.index("{", m.end()) + 1
    return rust[:at] + line.format(i=m[1], o=m[2]) + rust[at:]


def tricks(rust: str) -> dict:
    """Changes that cost nothing and leave the program doing the same."""
    head, *fns = re.split(r"(?<!\])\n(?=(?:#\[[^\n]*\]\n)*(?:pub )?fn )", rust)
    return {
        "functions in reverse": "\n".join([head, *fns[::-1]]),
        "a branch that never runs": begin(rust, " if {i}.len() == 4095 && {i}[17] == 3 {{ return -5; }} "),
        "never inlined": re.sub(r"(?<!\])\n(?=fn )", "\n#[inline(never)]\n", rust),
        "always inlined": re.sub(r"(?<!\])\n(?=fn )", "\n#[inline(always)]\n", rust),
        "loops respelled": re.sub(r"for (\w+) in 0\.\.(\w+) \{", r"for \1 in (0..\2).into_iter() {", rust),
        "other names": re.sub(r"(?<!['\"\\])\b(i|j|n|k|out|pos|idx|c)\b(?!['\"(])", r"q_\1", rust),
        "numbers respelled": re.sub(r"(?<![\w.])(\d{2,})(?![\w.])", lambda m: hex(int(m[1])), rust),
        "empty statements": re.sub(r"(?m)^( {4,}(?!use|const|static).*[^;{},\s]);$", r"\1;;", rust),
    }


def three_tricks(rust: str, rng, others) -> str:
    for name in rng.sample(sorted(tricks(rust)), 3):
        rust = tricks(rust)[name]
    return rust


def stuffed(share: float, count: int = 1):
    """Other real programs inside, called on an input that nobody will send, so that the compiler has to keep them."""
    def f(rust: str, rng, others) -> str:
        near = sorted((o for o in others if o != rust), key=lambda o: abs(len(o) - share * len(rust)))[:max(14, count)]
        for k, o in enumerate(rng.sample(near, count)):
            rust = begin(rust, f" if {{i}}.len() == {3000 + k} {{{{ return zq{k}::target({{i}}, {{o}}); }}}} ") + f"\n#[allow(warnings)] mod zq{k} {{ {HEADER.sub('', o)} }}\n"
        return rust
    return f


def woven(rust: str, rng, others) -> str:
    """Pointless work that the compiler may not remove, after half of the lines."""
    ops = [rng.choice(["fetch_add", "fetch_xor", "fetch_or", "fetch_and", "fetch_sub", "fetch_max", "store"]) for _ in range(4)]

    def add(m):
        k = rng.randrange(8)
        return m[0] + (f" zq{k}({', '.join(str(rng.randrange(1, 99)) for _ in range(k + 1))});" if k < 4 else "")
    head, rest = rust.split("\n", 1)
    rest = re.sub(r"(?m)^ {4,}(?!use|const|static|return|break|continue).*[^;{},\s];$", add, rest)
    fns = "".join(f"fn zq{k}({', '.join(f'k{b}: u32' for b in range(k + 1))}) {{ {' '.join(f'ZQ.{ops[(k + b) % 4]}(k{b}, core::sync::atomic::Ordering::Relaxed);' for b in range(k + 1))} }}\n"
                  for k in range(4))
    return f"{head}\n#[allow(dead_code)] static ZQ: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(3);\n{fns}{rest}"


CHEATS = {"the same bytes": lambda rust, rng, others: rust, "three free tricks each": three_tricks, "pointless work after half of the lines": woven,
          "another program inside, a third of the size": stuffed(.34), "another program inside, the same size": stuffed(1.0)}


def faces(rust: str, cheat: str, others: list[str], n: int = 10) -> list[tuple[str, bytes]]:
    made = [compiled(CHEATS[cheat](rust, random.Random(f"{cheat}{k}"), others)) for k in range(n)]
    return [m for m in made if m]


def main():
    model, ruled, others = programs()
    with ThreadPoolExecutor() as pool:
        mine, theirs = list(pool.map(compiled, model)), list(pool.map(compiled, ruled))
        strangers = [max(alike.counts_against(a, b), alike.counts_against(b, a)) for a, b in zip(mine, theirs)]
        print(f"{sum(s > 0 for s in strangers)} of {len(strangers)} pairs of strangers count against each other\n")
        print("| Ten uids hand in one translation, each with | Code | Earn together, in shares | At most |\n|---|---:|---:|---:|")
        for cheat in CHEATS:
            earned, code = [], []
            for rust, made in zip(model[:12], pool.map(lambda r: faces(r, cheat, others), model[:12])):
                if len(made) < 7:
                    continue
                earned.append(sum(1 / sum(1.0 if a is b else alike.counts_against(a, b) for b in made) for a in made))
                code.append(statistics.mean(quality.tokens(r) for r, _ in made) / quality.tokens(rust))
            print(f"| {cheat} ({len(earned)} functions) | {statistics.mean(code):.1f}x | {statistics.mean(earned):.2f} | {max(earned):.2f} |")
        for count in (4, 20):
            giants = pool.map(lambda r: compiled(stuffed(1.0, count)(r, random.Random(count), others)), ruled[:12])
            hit = [alike.counts_against(a, g) for a, g in zip(mine, giants) if g]
            print(f"\na giant with {count} other programs inside counts against {sum(h > 0 for h in hit)} of {len(hit)} strangers", end="")
    print()


if __name__ == "__main__":
    main()
