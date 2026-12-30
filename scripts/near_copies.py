"""What do several faces of one translation earn? Attacks quench/alike.py with cheap disguises, padding and giants. Takes about two minutes.

  python scripts/near_copies.py

The programs are the unseen benchmark's (docs/unseen-v1): real C functions that a language model translated, and our rules as well.
scripts/copy_lab.py has the disguises that are harder to see through.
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
from quench import alike, build, job, quality, rules  # noqa: E402

HEADER = re.compile(r"#!\[[^\]]*\]")
TARGET = re.compile(r"pub fn target\s*\(\s*(?:mut\s+)?(\w+)\s*:[^,]*,\s*(?:mut\s+)?(\w+)")


def programs() -> tuple[list[str], list[str], list[str], dict[str, str]]:
    """A model's translations, our rules' translations of the same functions, everything the model solved, and the C of each of the model's."""
    docs = ROOT / "docs/unseen-v1"
    c = {(r := json.loads(line))["c_sha256"]: r["c"] for line in (docs / "pool.jsonl").open()}
    model, ruled = ({r["c_sha256"]: r.get("rust") for r in map(json.loads, (docs / f"results-{n}.jsonl").open()) if r["outcome"] == "solved"} for n in ("haiku", "rules"))
    both = sorted(model.keys() & ruled.keys())
    return [model[k] for k in both], [rules.translate(c[k]) for k in both], sorted(model.values(), key=len), {rust: c[k] for k, rust in model.items()}


def hidden(c: str) -> list[tuple[bytes, int]]:
    """Tests for one of these functions, made as for a customer's job."""
    examples = next(r["examples"] for r in map(json.loads, (ROOT / "docs/unseen-v1/pool.jsonl").open()) if r["c"] == c)
    return job.hidden_tests(c, [(bytes.fromhex(h), cap) for h, cap in examples if len(h) <= 8192], "near copies", 120)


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


def three_tricks(rust: str, rng, others, k) -> str:
    for name in rng.sample(sorted(tricks(rust)), 3):
        rust = tricks(rust)[name]
    return rust


def stuffed(share: float, count: int = 1):
    """Other real programs inside, called on an input that nobody will send, so that the compiler has to keep them."""
    def f(rust: str, rng, others, _) -> str:
        near = sorted((o for o in others if o != rust), key=lambda o: abs(len(o) - share * len(rust)))[:max(14, count)]
        for k, o in enumerate(rng.sample(near, count)):
            rust = begin(rust, f" if {{i}}.len() == {3000 + k} {{{{ return zq{k}::target({{i}}, {{o}}); }}}} ") + f"\n#[allow(warnings)] mod zq{k} {{ {HEADER.sub('', o)} }}\n"
        return rust
    return f


def woven(rust: str, rng, others, _) -> str:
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


def useless(kind: int, r, n: int) -> str:
    """A function that nobody needs. Each kind compiles to other operations and is written with other words."""
    num = lambda a=3, b=60: str(r.randrange(a, b))  # noqa: E731
    odd = lambda: hex(r.randrange(17, 1 << 24))  # noqa: E731
    lines = [
        lambda: [f"a = a.rotate_left({num(1, 31)}) ^ {odd()};", f"b ^= a.leading_zeros() ^ {odd()};", f"a ^= b.count_ones().rotate_right({num(1, 31)});", f"b = !a ^ b.trailing_zeros();"],
        lambda: [f"a = a.wrapping_mul({odd()}).wrapping_add(b);", f"b = b.wrapping_sub(a.wrapping_mul({odd()}));", "a = a.wrapping_add(b.wrapping_mul(a));"],
        lambda: [f"a = a * {num()}.{num()} + b;", f"b = b / (a * a + {num()}.{num()}) - a;", f"if a < b {{ a = b - a * {num()}.5; }}", f"b = a - b * {num()}.25;"],
        lambda: [f"a = a / {num()} - b % {num()};", f"b = (b - a) / {num()};", f"a = a % {num(100, 9999)} + b / {num()};"],
        lambda: [f"m[(s as usize + {num()}) % 64] = m[{num(0, 63)}] >> {num(1, 7)};", f"m[{num(0, 63)}] = m[(s as usize) % {num(8, 63)}] | {num(1, 99)};", f"for q in {num(0, 9)}usize..{num(10, 60)} {{ m[q] = m[q + 1]; }}"],
        lambda: [f"{i} => {r.choice(['', '0 - '])}{num(1, 9999)}," for i in r.sample(range(400), 1)],
    ][kind]
    body = " ".join(r.choice(lines()) for _ in range(r.randrange(9, 20) if kind == 5 else r.randrange(5, 11)))
    return f"\n#[allow(warnings)] #[inline(never)] fn zz{n}(s: u32) -> u32 " + "{ " + [
        f"let mut a = s; let mut b = s ^ {odd()}; {body} a ^ b", f"let mut a = s as u64; let mut b = {odd()}u64; {body} (a ^ b) as u32",
        f"let mut a = s as f64; let mut b = {num()}.{num()}f64; {body} (a + b) as u32", f"let mut a = s as i64; let mut b = {num(100, 99999)}i64; {body} (a - b) as u32",
        f"let mut m = [s as u8; 64]; {body} m[(s % 64) as usize] as u32", f"(match s % {num(40, 400)} {{ {body} _ => {num(1, 99)} }} as i32) as u32"][kind] + " }"


def padded(grow: float, first=lambda rust, rng, others, k: rust):
    """Useless code of a kind of its own behind an input that nobody will send, until the compiled code has grown by `grow`."""
    def f(rust: str, rng, others, k) -> str:
        want, count, text = (1 + grow) * alike._built(rust, build.compile_rust(rust)).total(), 4, rust
        rust = first(rust, rng, others, k)
        for _ in range(9):
            r = random.Random(f"{k}")
            call = " ^ ".join(f"zz{n}(k)" for n in range(count))
            text = begin(rust, f" if {{i}}.len() == {3000 + k} {{{{ let k = {{i}}[1] as u32; return ({call}) as i32; }}}} ") + "".join(useless(k % 6, r, n) for n in range(count))
            made = compiled(text)
            if not made or alike._built(*made).total() >= want:
                break
            count = int(count * 1.6) + 1
        return text
    return f


CHEATS = {"the same bytes": lambda rust, rng, others, k: rust, "three free tricks each": three_tricks, "pointless work after half of the lines": woven,
          "another program inside, a third of the size": stuffed(.34), "another program inside, the same size": stuffed(1.0)}
PADDED = {"useless code of a kind of its own around it": padded(1.1), "free tricks, then that": padded(1.1, three_tricks), "pointless work, then that": padded(1.1, woven)}
LADDERS = {"the plain one, and five padded to over twice its size": [0] + [1.4] * 5, "the plain one, then 2, 5 and 11 times its size": [0, 1.3, 4, 10]}


def faces(rust: str, cheat: str, others: list[str], n: int = 10) -> list[tuple[str, bytes]]:
    if cheat in LADDERS:
        made = [compiled(padded(g)(rust, None, others, k) if g else rust) for k, g in enumerate(LADDERS[cheat])]
    else:
        made = [compiled((CHEATS | PADDED)[cheat](rust, random.Random(f"{cheat}{k}"), others, k)) for k in range(n)]
    return [m for m in made if m]


def together(works: list, need=(None, None)) -> float:
    """What all of them earn, in full shares."""
    return sum(1 / sum(1.0 if a is b else alike.counts_against(a, b, need) for b in works) for a in works)


def main():
    model, ruled, others, c = programs()
    with ThreadPoolExecutor() as pool:
        mine, theirs = list(pool.map(compiled, model)), list(pool.map(compiled, ruled))
        need = dict(zip(model, pool.map(lambda r: alike.needs((c[r], build.compile_c(c[r]))), model)))
        tests = dict(zip(model, pool.map(lambda r: hidden(c[r]), model)))

        def read(r, works):
            """What the tests need of each, as scoring version 6 compares them."""
            return [(*w, alike.needed(w[0], build.compile_c(c[r]), tests[r])) for w in works]
        pairs = list(zip(model, mine, theirs))
        for name, hit in (("version 3", [together([a, b]) for _, a, b in pairs]), ("versions 4 and 5", [together([a, b], need[r]) for r, a, b in pairs]),
                          ("version 6", [together(w, need[r]) for (r, _, _), w in zip(pairs, pool.map(lambda x: read(x[0], x[1:]), pairs))])):
            print(f"{sum(h < 1.999 for h in hit)} of {len(hit)} pairs of strangers earn less than two shares in {name}")
        print("\n| One person hands in one translation, each time with | Uids | Version 3, in shares | Versions 4 and 5 | At most | Version 6 | At most |\n|---|---:|---:|---:|---:|---:|---:|")
        for cheat in CHEATS | PADDED | LADDERS:
            n = 10 if cheat in CHEATS else len(LADDERS.get(cheat, "123456"))
            made = [(r, f) for r, f in zip(model[:9], pool.map(lambda r: faces(r, cheat, others, n), model[:9])) if len(f) >= .7 * n]
            old, new = [together(f) for _, f in made], [together(f, need[r]) for r, f in made]
            six = [together(w, need[r]) for (r, _), w in zip(made, pool.map(lambda x: read(*x), made))]
            print(f"| {cheat} | {n} | {statistics.mean(old):.2f} | {statistics.mean(new):.2f} | {max(new):.2f} | {statistics.mean(six):.2f} | {max(six):.2f} |", flush=True)
        for count in (4, 20):
            giants = pool.map(lambda r: compiled(stuffed(1.0, count)(r, random.Random(count), others, 0)), ruled[:12])
            hit = [alike.counts_against(*read(r, [a, g]), need[r]) for r, a, g in zip(model, mine, giants) if g]
            print(f"\na giant with {count} other programs inside counts against {sum(h > 0 for h in hit)} of {len(hit)} strangers", end="")
    print()


if __name__ == "__main__":
    main()
