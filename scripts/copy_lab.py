"""The strongest copies that we can make by machine, against quench/alike.py. Takes about two hours, or ten to thirty minutes for one group of programs.

  python scripts/copy_lab.py [short] [real] [more] [live] [last] [fresh] [--part K/N]
  python scripts/copy_lab.py .cache/copy_lab/*.json      the tables again, from saved parts

Six wallets hand in one translation. Every copy gets a disguise of another kind, so that the copies have as little as possible in common:
- noise: numbers and variables go through a function that changes nothing, which the compiler cannot know. More places get brackets, which are free.
- statements: one with a lasting effect after each of the program's own. Swift Bot Labs (Incentive CI) suggested this.
- padding: useless code that runs every time, until the copy is as large as the C suggests.
- hidden numbers: every number is worked out from a cell that the compiler may not look into.
- masks: a value is changed, and changed back a statement later.
- through memory: a value is stored in a cell and read back. Another team asked what happens to code whose value a later line needs.
The last three are aimed at scoring version 6, which switches off what the tests don't need: this is code that they do need. What no longer compiles
or gives other results is taken back, as an attacker would do.

The programs: five live tasks that we translated by hand, as short as we could (scripts/short), because a short program is the easiest to hide; 43 real
functions as a model translated them (docs/unseen-v1); and our own references for the other 18 live families. We chose the rule on these, after versions that
looked good on the first 17 had failed on the rest. The 13 functions of our jobs and examples were kept aside until the rule was final.
scripts/near_copies.py has the simple disguises.
"""
from __future__ import annotations

import json
import random
import re
import statistics
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import alike, build, job, quality, sandbox  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402
from scripts.near_copies import begin, compiled, hidden, programs, three_tricks, useless  # noqa: E402

WALLETS = 6
SHORT = {"leb128": 1482206533982429612, "wire_frame": 11356110877032635767, "siphash": 10510266953073470968, "crc32": 4172529095381748466,
         "rle": 16334927750669569443}  # the seeds of five live rounds
NUMBER = r"(?<![\w.#'\"])(?:0x[0-9a-fA-F_]+|\d[\d_]*)(?![\w.'\"])"
NAME = r"(?<![\w.#'\"&:])[a-z_]\w*(?!\s*[\w(!:{'\"]|\s*<|\s*[-+*/|&^%]?=(?!=))"
NOT_NAMES = alike.KEYWORDS | set("crate super core str self Some None Ok Err".split())
ATOMIC = "core::sync::atomic::AtomicU32::new"
LOAD = "core::sync::atomic::Ordering::Relaxed"


def errors(rust: str) -> list[tuple[int, int]] | None:
    """Where rustc finds errors, as byte positions, or None if there are none."""
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([build._rustc(), "--edition=2021", "--crate-type=lib", "--emit=metadata", "--error-format=json", "-Awarnings",
                            "--target=wasm32-unknown-unknown", "-o", f"{tmp}/x", "-"], input=rust, capture_output=True, text=True)
    found = [json.loads(line) for line in r.stderr.splitlines() if line.startswith("{")]

    def used(span):  # an error inside a macro counts where the macro is used
        return used(span["expansion"]["span"]) if span.get("expansion") else (span["byte_start"], span["byte_end"])
    return [used(s) for d in found if d.get("level") == "error" for s in d["spans"]] if r.returncode else None


def results(wasm: bytes, cases) -> list:
    run = sandbox.Runner(wasm)
    return [run.run(*case).observable() for case in cases]


def fit(rust: str, helper: str, changes: list[list[tuple[int, int, str]]], rng, cases) -> str:
    """`rust` with as many of the changes as still work. Each is a list of (from, to, new text), all or nothing."""
    head, rest = rust.split("\n", 1)
    head = f"{head}\n{helper}\n"

    def put(chosen):
        out, at, size, where = [head], 0, len(head.encode()), defaultdict(list)
        for a, b, _, text, n in sorted((a, b, k, text, n) for n in chosen for k, (a, b, text) in enumerate(changes[n])):
            size += len(rest[at:a].encode())
            where[n].append((size, size + len(text.encode())))
            out += [rest[at:a], text]
            size, at = size + len(text.encode()), b
        return "".join(out) + rest[at:], where

    def works(chosen):
        made = compiled(put(chosen)[0])
        return bool(made) and results(made[1], cases) == wanted
    wanted, chosen = results(build.compile_rust(rust), cases), list(range(len(changes)))
    while chosen:
        text, where = put(chosen)
        bad = errors(text)
        if bad is None:
            break
        drop = {n for n in chosen if any(s <= b and e >= a for a, b in where[n] for s, e in bad)}
        drop = drop or set(rng.sample(chosen, -(-len(chosen) // 5)))
        chosen = [n for n in chosen if n not in drop]
    while chosen and not works(chosen):  # find one change that alters the result, and take it back
        a, b = 0, len(chosen)
        while b - a > 1:
            m = (a + b) // 2
            a, b = (m, b) if works(chosen[a:m]) else (a, m)
        chosen = chosen[:a] + chosen[b:]
    return put(chosen)[0]


# q is always 0, and each of these then gives `self`
KINDS = ["(self.rotate_left(q as u32 & 7) ^ q.rotate_right(3)).wrapping_add(q)", "self.wrapping_add(q.wrapping_mul(q.wrapping_add(37))).wrapping_mul(q.wrapping_add(1))",
         "self ^ ((q as f64 * 1.5 + 0.25) as $t)", "self.wrapping_sub(q / 7).wrapping_add(q % 13)",
         "{ let m = [0 as $t; 8]; self ^ m[(q as usize) & 7] }", "if q > 5 { !self } else if q == 3 { self >> 1 } else { self }"]
CALLS = ["zn({0})", "(zn({0}))", "{{ zn({0}) }}", "zn::<_>({0})", "(0, zn({0})).1", "[zn({0})][0]"]
BRACKETS = ["({0})", "{{ {0} }}", "(0, {0}).1", "[{0}][0]", "(({0}),).0", "({{ {0} }})"]


def noise(share: float, brackets: float):
    def f(rust, k, rng, cases, need):
        helper = ("#[allow(dead_code)] static ZN: core::sync::atomic::AtomicU8 = core::sync::atomic::AtomicU8::new(0);\n#[allow(dead_code)] trait Zz { fn zz(self) -> Self; }\n"
                  f"macro_rules! zz {{ ($($t:ty)*) => {{ $(impl Zz for $t {{ #[inline(always)] fn zz(self) -> Self {{ let q = ZN.load({LOAD}) as $t; {KINDS[k]} }} }})* }} }}\n"
                  "zz!(u8 i8 u16 i16 u32 i32 u64 i64 usize isize);\n#[allow(dead_code)] #[inline(always)] fn zn<T: Zz>(x: T) -> T { x.zz() }")
        rest, changes = rust.split("\n", 1)[1], []
        for m in re.finditer(f"{NUMBER}|{NAME}", rest):
            if m.start() > rest.find("fn ") and m[0] not in NOT_NAMES:
                form = CALLS if rng.random() < share else BRACKETS if rng.random() < brackets else None
                if form:
                    changes.append([(*m.span(), form[k].format(m[0]))])
        return fit(rust, helper, changes, rng, cases)
    return f


LASTING = [f"ZS.store(ZS.load({LOAD}).rotate_left(a) ^ 0x9e3779, {LOAD});", f"ZS.store(ZS.load({LOAD}).wrapping_mul(a | 1).wrapping_add(0x5851), {LOAD});",
           f"ZS.store((ZS.load({LOAD}) as f64 * 1.5 + a as f64) as u32, {LOAD});", f"ZS.store(ZS.load({LOAD}) / (a | 1) + ZS.load({LOAD}) % 13, {LOAD});",
           f"ZT[(a & 7) as usize].store(ZT[(a >> 3 & 7) as usize].load({LOAD}) | 3, {LOAD});", f"if ZS.load({LOAD}) > a {{ ZS.store(a, {LOAD}); }}"]
SPELLED = ["zw({0});", "{{ zw({0}) }}", "let _ = zw({0});", "if true {{ zw({0}); }}", "zw::<{0}>();", "(zw({0}), 0).1;"]


def statements(rust, k, rng, cases, need):
    call = f"fn zw<const A: u32>() {{ let a = A; {LASTING[k]} }}" if k == 4 else f"fn zw(a: u32) {{ {LASTING[k]} }}"
    helper = (f"#[allow(dead_code)] static ZS: core::sync::atomic::AtomicU32 = {ATOMIC}(3);\n#[allow(dead_code)] static ZT: [core::sync::atomic::AtomicU32; 8] = [const {{ {ATOMIC}(1) }}; 8];\n"
              f"#[allow(dead_code)] #[inline(always)] {call}")
    rest = rust.split("\n", 1)[1]
    ends = [m.end() for m in re.finditer(r";(?=[ \t]*(?:\n|//|\}))", rest) if m.start() > rest.find("fn ")]
    return fit(rust, helper, [[(p, p, " " + SPELLED[k].format(rng.randrange(1, 99)))] for p in ends], rng, cases)


def padding(rust, k, rng, cases, need):
    """Useless functions of a kind of its own. All run every time, and the result never matters."""
    count = 1
    for _ in range(14):
        r = random.Random(f"{k}1")
        call = " ^ ".join(f"zz{i}(k)" for i in range(count))
        text = begin(rust, f" if {{{{ let k = {{i}}.len() as u32; ({call}) == {random.Random(k).randrange(1 << 20, 1 << 31)} }}}} {{{{ return -77; }}}} ")
        text += "".join(useless(k, r, i) for i in range(count))
        made = compiled(text)
        if not made or alike._built(*made).total() >= 1.02 * need[1] and alike._words(text).total() >= 1.02 * need[0]:
            break
        count = int(count * 1.5) + 1
    return text


def cells(k: int) -> tuple[list[int], str]:
    values = [k * 2 + 3, 2 * k + 5, 6 * k + 11, 12 * k + 17]
    name = f"ZQ{k}"
    return values, (f"#[allow(dead_code)] static {name}: [core::sync::atomic::AtomicU32; 4] = [{', '.join(f'{ATOMIC}({v})' for v in values)}];\n"
                    f"#[allow(dead_code)] #[inline(always)] fn zq(i: usize) -> u32 {{ {name}[i].load({LOAD}) }}")


HIDDEN = [lambda v, z, i: f"zq({i}).wrapping_add({(v - z) % 2**32})", lambda v, z, i: f"zq({i}) ^ {v ^ z}", lambda v, z, i: f"{(v + z) % 2**32}u32.wrapping_sub(zq({i}))",
          lambda v, z, i: f"zq({i}).wrapping_mul({pow(z, -1, 2**32) * v % 2**32})", lambda v, z, i: f"!zq({i}) ^ {(v ^ ~z) % 2**32}",
          lambda v, z, i: f"zq({i}).rotate_left(7) ^ {v ^ (z << 7) % 2**32}"]
MASKS = [("{v} ^= zq({i}) as {t};", "{v} ^= zq({i}) as {t};"), ("{v} = {v}.wrapping_add(zq({i}) as {t});", "{v} = {v}.wrapping_sub(zq({i}) as {t});"),
         ("{v} = {v}.rotate_left(zq({i}) & 7);", "{v} = {v}.rotate_right(zq({i}) & 7);"), ("{v} = {v}.wrapping_sub((zq({i}) << 1) as {t});", "{v} = {v}.wrapping_add((zq({i}) * 2) as {t});"),
         ("{v} = !{v} ^ zq({i}) as {t};", "{v} = !({v} ^ zq({i}) as {t});"), ("{v} = {v}.swap_bytes() ^ zq({i}) as {t};", "{v} = ({v} ^ zq({i}) as {t}).swap_bytes();")]


def hidden_numbers(rust, k, rng, cases, need):
    (values, helper), rest, changes = cells(k), rust.split("\n", 1)[1], []
    for m in re.finditer(NUMBER, rest):
        v, i = int(m[0].replace("_", ""), 0), rng.randrange(4)
        if m.start() > rest.find("fn ") and v < 2**32:
            changes.append([(*m.span(), f"(({HIDDEN[k](v, values[i], i)}) as _)")])
    return fit(rust, helper, changes, rng, cases)


def masks(rust, k, rng, cases, need, most=40):
    rest, changes = rust.split("\n", 1)[1], []
    ends = [m.end() for m in re.finditer(r"[;{}](?=[ \t]*(?:\n|//))", rest) if m.start() > rest.find("fn ")]
    names = sorted(set(re.findall(r"(?<!\w)mut (\w+)", rest)))
    for a, b in zip(ends, ends[1:]):
        for v in names:
            if not re.search(rf"(?<![\w.]){v}\b", rest[a:b]):  # not used in between
                on, back = (x.format(v=v, i=rng.randrange(4), t="{t}") for x in MASKS[k])
                back = back.replace(re.search(r"zq\(\d\)", back)[0], re.search(r"zq\(\d\)", on)[0])
                changes += [[(a, a, " " + on.format(t=t)), (b, b, " " + back.format(t=t))] for t in ("u32", "usize", "u8", "u64")]
    return fit(rust, cells(k)[1], rng.sample(changes, min(len(changes), 4 * most)), rng, cases)


CELLS = (f"#[allow(dead_code)] static YA: core::sync::atomic::AtomicU32 = {ATOMIC}(1);\n#[allow(dead_code)] static YB: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(1);\n"
         "#[allow(dead_code)] static YC: [core::sync::atomic::AtomicU16; 2] = [const { core::sync::atomic::AtomicU16::new(1) }; 2];\n"
         f"#[allow(dead_code)] static YD: [core::sync::atomic::AtomicU32; 8] = [const {{ {ATOMIC}(1) }}; 8];")
DETOURS = [  # what is stored, and how it becomes the same value again
    (f"YA.store($x as u32, {LOAD});", f"YA.load({LOAD})"), (f"YB.store($x as u64, {LOAD});", f"YB.load({LOAD})"),
    (f"YC[0].store($x as u16, {LOAD}); YC[1].store(($x as u32 >> 16) as u16, {LOAD});", f"(YC[0].load({LOAD}) as u32 | (YC[1].load({LOAD}) as u32) << 16)"),
    (f"YA.store(!($x as u32), {LOAD});", f"(!YA.load({LOAD}))"), (f"YB.store(($x as u32 as f64 + 0.5).to_bits(), {LOAD});", f"(f64::from_bits(YB.load({LOAD})) as u32)"),
    (f"YD[5].store(($x as u32).rotate_left(9), {LOAD});", f"YD[5].load({LOAD}).rotate_right(9)")]
WRITTEN = ["mq!({0});", "{{ mq![{0}] }}", "let _ = mq!({0});", "if true {{ mq!{{{0}}} }}", "(mq!({0}), 0).1;", "[mq!({0})];"]


def through_memory(rust, k, rng, cases, need):
    """After each statement, a variable that was used shortly before. A macro, because the validator would switch off a function that gives back its argument."""
    put, back = DETOURS[k]
    rest, changes = rust.split("\n", 1)[1], []
    ends = [m.end() for m in re.finditer(r"[;{}](?=[ \t]*(?:\n|//))", rest) if m.start() > rest.find("fn ")]
    names = sorted(set(re.findall(r"(?<!\w)mut (\w+)", rest)))
    for a, b in zip(ends, ends[1:] + [len(rest)]):
        near = [v for v in names if re.search(rf"(?<![\w.]){v}\b", rest[max(0, a - 160):b])] or names
        if near:
            changes.append([(a, a, " " + WRITTEN[k].format(rng.choice(near)))])
    return fit(rust, f"{CELLS}\n#[allow(unused_macros)] macro_rules! mq {{ ($x:ident) => {{ {{ {put} $x = {back} as _; }} }} }}", changes, rng, cases)


def tricks(rust, k, rng, cases, need):
    return three_tricks(rust, rng, None, k)


def only(rust, k, rng, cases, need):
    """Two disguises in one copy must not define the same helper twice."""
    return rust.replace("zq(", "zp(").replace(f"ZQ{k}", f"ZP{k}")


DISGUISES = {
    "noise on 30% of the numbers and variables": [noise(.3, .5)], "noise on 60%": [noise(.6, .5)], "noise on 90%": [noise(.9, .9)],
    "free tricks, then noise on 60%": [tricks, noise(.6, .5)], "a statement after each": [statements], "brackets everywhere, then statements": [noise(0, 1), statements],
    "free tricks, brackets, statements": [tricks, noise(0, 1), statements], "padding that runs every time": [padding], "noise on 60%, then padding": [noise(.6, .5), padding],
    "hidden numbers": [hidden_numbers], "masks": [masks], "masks, hidden numbers, brackets, statements": [masks, only, hidden_numbers, noise(0, 1), statements],
    "free tricks, brackets, masks": [tricks, noise(0, 1), masks], "brackets, through memory": [noise(0, 1), through_memory],
    "free tricks, brackets, through memory": [tricks, noise(0, 1), through_memory],
    "free tricks, brackets, hidden numbers, through memory": [tricks, noise(0, 1), hidden_numbers, through_memory]}


GROUPS = {"short": "five live tasks, as short as we could write them", "real": "twelve real functions, as a model wrote them",
          "more": "twelve more", "live": "the other 18 live families", "last": "twelve more", "fresh": "seven that our rules could not translate",
          "jobs": "13 functions from our jobs and examples, kept aside until the rule was final"}


def bases() -> list[tuple[str, str, str, list]]:
    """(group and name, Rust, C, tests) for each program."""
    out = []
    for family in FAMILIES:
        task = make_task(family, SHORT.get(family, 1))
        rust = (ROOT / f"scripts/short/{family}.rs").read_text() if family in SHORT else task.render(FAMILIES[family].rust_reference).lstrip()
        out.append((f"{'short' if family in SHORT else 'live'} {family}", rust, task.c_src, hidden_inputs(task, 120, "copy lab")))
    model, _, solved, c = programs()
    fresh = [rust for rust in solved if rust not in model]
    for path in sorted((*(ROOT / "docs/proofs").glob("*/job.rs"), *(ROOT / "examples").glob("*/*/job.rs"))):
        source, name = path.with_suffix(".c").read_text(), re.sub(r"-q2|-v3|_v4_run3", "", path.parent.name).replace("r_c", "r-c")
        examples = next(f for f in (path.with_name("examples.txt"), ROOT / "examples/jobs" / name / "examples.txt") if f.is_file())
        tests = job.hidden_tests(source, job.load_examples(examples.read_text()), "copy lab", 120)
        out.append((f"jobs {name}", path.read_text(), source, tests))
    return out + [(f"{('real', 'more', 'last', 'fresh')[n // 12]} {n}", rust, c[rust], hidden(c[rust])) for n, rust in enumerate(model[:36] + fresh)]


def mark(rust: str, wasm: bytes, c: str, c_wasm: bytes, cases) -> float:
    a, b = sandbox.Runner(c_wasm), sandbox.Runner(wasm)
    return quality.score(sum(a.run(*x).fuel for x in cases), sum(b.run(*x).fuel for x in cases), c, rust, len(c_wasm), len(wasm))["quality"]


def copies(name: str, rust: str, c: str, tests: list) -> tuple[list[tuple[str, bytes]], list[float]]:
    """Every wallet's copy, and its quality next to the plain one."""
    c_wasm, run = build.compile_c(c), sandbox.Runner(build.compile_c(c))
    cases, need, made = [x for x in tests if not run.run(*x).trapped][:40], alike.needs((c, c_wasm)), []
    for k in range(WALLETS):
        text, rng = rust, random.Random(f"{name}{k}")
        for step in DISGUISES[name]:
            new = step(text, k, rng, cases, need)
            text = new if compiled(new) else text
        made.append((text, build.compile_rust(text)))
    honest = mark(rust, build.compile_rust(rust), c, c_wasm, cases)
    return made, [mark(*w, c, c_wasm, cases) / honest for w in made]


def paid(works: dict, marks: list[float], c: str, tests: list | None) -> float:
    """What six wallets get, in translations of one honest miner. With tests, by the rule of scoring version 6, and without by that of 4 and 5."""
    c = (c, build.compile_c(c))
    need, read = alike.needs(c), works
    if tests is not None:
        read = {k: (*w, ops) for k, w in works.items() if (ops := alike.needed(w[0], c[1], tests)) is not None}
    return sum(marks[k] / sum(1.0 if k == j else alike.counts_against(read[k], read[j], need) for j in read) for k in read)


def attack(todo: tuple) -> tuple[str, str, float, float, float]:
    name, (program, rust, c, tests) = todo
    made, marks = copies(name, rust, c, tests)
    works = dict(enumerate(made))
    return name, program, statistics.mean(marks), paid(works, marks, c, None), paid(works, marks, c, tests)


def main():
    args = sys.argv[1:]
    k, n = map(int, args.pop(args.index("--part") + 1).split("/")) if "--part" in args else (0, 1)
    saved, groups = [a for a in args if a.endswith(".json")], [a for a in args if a in GROUPS] or list(GROUPS)
    if saved:
        rows = [tuple(r) for f in saved for r in json.loads(Path(f).read_text())]
        groups = [g for g in GROUPS if any(r[1].startswith(g) for r in rows)]
    else:
        todo = [(name, base) for name in DISGUISES for base in bases() if base[0].split()[0] in groups][k::n]
        with ThreadPoolExecutor() as pool:
            rows = list(pool.map(attack, todo))
        out = ROOT / ".cache" / "copy_lab" / f"{'-'.join(groups)}-{k}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(rows))
        if n > 1:
            return print(len(rows), "attacks saved in", out)
    average = lambda v: f"{statistics.mean(v):.2f} | {max(v):.2f}"  # noqa: E731
    print("| Six wallets hand in one translation. The best disguise for each program, among | Version 5, paid like | At most | Version 6 | At most |\n|---|---:|---:|---:|---:|")
    for group in groups:
        programs_ = {r[1] for r in rows if r[1].startswith(group)}
        print(f"| {GROUPS[group]} | " + " | ".join(average([max([1.0] + [r[n] for r in rows if r[1] == p]) for p in programs_]) for n in (3, 4)) + " |")
    print("\n| Each disguise on all of these programs | Quality kept | Version 5, paid like | At most | Version 6 | At most |\n|---|---:|---:|---:|---:|---:|")
    for name in DISGUISES:
        _, _, kept, old, new = zip(*(r for r in rows if r[0] == name))
        print(f"| {name} | {statistics.mean(kept):.2f} | {average(old)} | {average(new)} |")
    print("\nwhat still pays most:", ", ".join(f"{r[4]:.2f} ({r[1]}, {r[0]})" for r in sorted(rows, key=lambda r: -r[4])[:6]))


if __name__ == "__main__":
    main()
