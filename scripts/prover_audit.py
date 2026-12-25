"""Try to catch the prover lying.

  python scripts/prover_audit.py [--seconds 60] [--rounds rounds] [--json out.json]

Three attacks, on all 23 program families as they are served live, on every real job, and with --rounds on the
translations miners submitted in recorded rounds:

  circuit     The proof is about a circuit. Is it the same program? Both sides run on random inputs, in the circuit and in
              the real sandbox, and must agree on every trap, return value and byte.
  exhaustive  The program itself and small wrong versions of it (mutants), for inputs of up to 2 bytes. There are only 65,793
              of those, so after a claimed proof every one is tried in the sandbox.
  sampled     The same at longer lengths. A claimed break must reproduce. A claimed proof must pass the checker and then
              survive random attack.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import prove_jobs  # noqa: E402
from quench import build, judge, prove, round as rnd, sandbox  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402

# a length each program reaches in a second or two, so that most of the time goes on finding out whether it is right
LENGTH = dict(wire_frame=16, tar_list=32, dns_parse=20, ns_parse=13, fmt=5, url_norm=3, leb128=5, tlv=5, utf8_conv=4, inet_pton=5,
              dn_expand=4, **{"dn_comp-q2": 3, "fnmatch-v3": 3, "picohttpparser_chunked_v4_run3": 5}, redis_crc16=8, crc32=3, lz77=4, glob_match=4, calc=1, rle=1)


def submitted(folder: Path) -> dict[str, tuple[str, str, list]]:
    """Translations that passed the hidden tests in recorded rounds, one per distinct source."""
    out = {}
    for path in sorted(folder.glob("[0-9]*.json")):
        r = json.loads(path.read_text())
        task = make_task(r["family"], r["seed"], staged=r.get("staged", False))
        for rust in {t["rust"] for t in r["translations"].values() if t["survived_hidden"]}:
            out[f"{r['family']}@{path.stem}/{len(out)}"] = (task.c_src, rust, hidden_inputs(task, 100))
    return out


def programs() -> dict[str, tuple[str, str, list]]:
    out = {}
    for name, fam in FAMILIES.items():
        task = make_task(name, 2026, staged=True)
        out[name] = (task.c_src, task.render(fam.rust_reference), hidden_inputs(task, 200))
    out |= {name: prove_jobs.paid(name) for name in prove_jobs.JOBS}
    return out


def every(n: int = 2):
    yield b""
    for a in range(256):
        yield bytes([a])
    if n > 1:
        for a in range(65536):
            yield a.to_bytes(2, "big")


def audit(job: tuple) -> dict:
    name, c_src, rust, examples, seconds, seed = job
    rng, t0 = random.Random(f"{name}{seed}"), time.monotonic()
    c, (_, r) = build.compile_c(c_src), judge.admit_translation(rust)
    n = LENGTH.get(name.split("@")[0], 2)
    alphabet = bytes({b for d, _ in examples for b in d} | {0, 1, 127, 128, 192, 255})
    row = dict(name=name, bytes=n, circuit=0, mismatches=0, exhaustive=0, inputs=0, sampled=0, broken=0, proved=0, undecided=0, lies=0, notes=[])

    def inputs(k):
        for _ in range(k):
            m = n if rng.random() < .7 else rng.randrange(n + 1)
            kind = rng.random()
            d = (bytes(rng.randrange(256) for _ in range(m)) if kind < .3 or not examples else
                 bytes(rng.choice(alphabet) for _ in range(m)) if kind < .6 else rng.choice(examples)[0][:m])
            yield d, rng.choice([4096, 4096, 0, 1, 2, 3, 5, 8, rng.randrange(64), rng.randrange(4097), 4097, 70000])

    cr, rr = sandbox.Runner(c), sandbox.Runner(r)
    xs = list(inputs(600))
    try:
        rows = prove.evaluate(c, r, n, xs)
    except ValueError as e:  # too slow to build at this length, so nothing is claimed about it
        row["notes"].append(f"not covered at {n}: {e}")
        return row
    for (d, cap), (a, b) in zip(xs, rows):
        p, q = cr.run(d, cap), rr.run(d, cap)
        want = [None if o.trapped else [o.rc, o.output.hex()] for o in (p, q)]
        row["circuit"] += 1
        if a != want[0] or (want[0] is not None and b != want[1]):  # the Rust is modelled only where the C is defined
            row["mismatches"] += 1
            row["notes"].append(f"circuit {d.hex()} {cap}: {[a, b]} is not {want}")
    truth = {}
    seen = set()
    for turn in range(10_000):
        if turn and time.monotonic() - t0 > seconds:
            break
        src = rnd._mutate(rust, rng) if turn else rust
        wasm = src and judge.admit_translation(src)[1]
        if not wasm or wasm in seen:
            continue
        seen.add(wasm)
        length = min(n, 2) if turn % 2 == 0 else n
        got = prove.search(c, wasm, length, seconds=5, examples=[e for e in examples if len(e[0]) <= length][:200])
        m = sandbox.Runner(wasm)
        if got["result"] == "broken":
            row["broken"] += 1
            d, cap = bytes.fromhex(got["hex"]), min(got["cap"], 5000)
            a = cr.run(d, cap)
            if a.trapped or a.observable() == m.run(d, cap).observable():
                row["lies"] += 1
                row["notes"].append(f"false break {got}")
        elif got["result"] == "proved":
            row["proved"] += 1
            prove.check(c, wasm, got["proof"])
            if length <= 2:
                if length not in truth:
                    small = [(d, 4096) for d in every(length)] + [(d, rng.randrange(9)) for d in every(length)]
                    truth[length] = [(x, cr.run(*x).observable()) for x in small]
                row["exhaustive"] += 1
                row["inputs"] += len(truth[length])
                tests = truth[length]
            else:
                row["sampled"] += 1
                tests = ((x, cr.run(*x).observable()) for x in inputs(3000))
            for (d, cap), want in tests:
                if want[0] != "trap" and m.run(d, cap).observable() != want:
                    row["lies"] += 1
                    row["notes"].append(f"FALSE PROOF at {length}: {d.hex()} {cap}\n{src}")
                    break
        else:
            row["undecided"] += 1
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 4))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--rounds", type=Path, help="attack the translations in these round records instead")
    ap.add_argument("--json")
    a = ap.parse_args()
    jobs = [(k, *v, a.seconds, a.seed) for k, v in (submitted(a.rounds) if a.rounds else programs()).items()
            if not a.only or k in a.only]
    rows = []
    with multiprocessing.get_context("spawn").Pool(a.workers) as pool:
        for row in pool.imap_unordered(audit, jobs):
            rows.append(row)
            print("{name:30} n={bytes:<3} circuit {circuit}, wrong {mismatches} | broken {broken}, proved {proved} ({exhaustive} by trying everything), "
                  "undecided {undecided} | lies {lies}".format(**row), *row["notes"][:2], flush=True)
    total = {k: sum(r[k] for r in rows) for k in ("circuit", "mismatches", "broken", "proved", "exhaustive", "inputs", "sampled", "undecided", "lies")}
    print(len(rows), "programs", total)
    if a.json:
        Path(a.json).write_text(json.dumps(dict(seed=a.seed, seconds=a.seconds, total=total, rows=sorted(rows, key=lambda r: r["name"])), indent=1))
    return 1 if total["lies"] or total["mismatches"] else 0


if __name__ == "__main__":
    sys.exit(main())
