"""Prove every translation a testnet job paid for, and publish the proofs.

  python scripts/prove_jobs.py [--seconds 120] [--sweep 120] [--only NAME ...]

For each job in docs/jobs this writes docs/proofs/<name>/ with the C, the paid Rust and proof.qp.z, then the table in
docs/proofs/README.md. Two kinds of proof:

  short inputs   every input of up to N bytes, at every output capacity. N climbs until the time runs out.
  long inputs    each of the job's examples, with every stretch of 4 bytes in turn allowed to be anything at all.

Check one yourself:  python -m quench check-proof docs/proofs/dns_parse/job.c docs/proofs/dns_parse/job.rs docs/proofs/dns_parse/proof.qp.z
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from quench import build, judge, prove  # noqa: E402

JOBS = ("redis_crc16", "dn_comp-q2", "ns_parse", "dns_parse", "fnmatch-v3", "picohttpparser_chunked_v4_run3")
LENGTHS = (*range(1, 9), *range(10, 33, 2), *range(36, 65, 4), 80, 96, 128, 192, 256)
OUT = ROOT / "docs" / "proofs"
MAX_FILE = 1_500_000  # what goes into the repository, compressed. Longer lengths are named but not stored


def paid(name: str) -> tuple[str, str, list[tuple[bytes, int]]]:
    """The C, the Rust that survived and was paid, and the customer's examples, from a job's public record."""
    r = json.loads((ROOT / "docs" / "jobs" / f"{name}.json").read_text())
    if "translations" in r:
        rust = r["translations"][next(k for k, b in r["bonds"].items() if b.get("state") == "Survived")]
    else:
        rust = json.loads(next(iter(r["proofs"].values()))["reveal"]["response"])["rust"]
    rows = r["examples"]
    rows = [x.split()[:2] for x in rows.splitlines() if x.strip() and x[0] != "#"] if isinstance(rows, str) else rows
    return r["c_src"], rust, [(bytes.fromhex("" if h == "-" else h), int(cap)) for h, cap in rows]


def ladder(name: str, seconds: float) -> dict:
    c_src, rust, examples = paid(name)
    c, r = build.compile_c(c_src), judge.admit_translation(rust)[1]
    end, best, longest, failed = time.monotonic() + seconds, None, 0, 0
    for n in LENGTHS:
        got = prove.search(c, r, n, seconds=max(1, end - time.monotonic()), examples=examples)
        if got["result"] == "broken":
            raise RuntimeError(f"{name}: BROKEN by {got}")
        failed = 0 if got["result"] == "proved" else failed + 1
        if failed == 2 or time.monotonic() > end:
            break
        if failed:
            continue
        longest, packed = n, zlib.compress(got["proof"], 9)
        if len(packed) <= MAX_FILE:
            best = got | {"packed": packed}
    folder = OUT / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "job.c").write_text(c_src)
    (folder / "job.rs").write_text(rust)
    (folder / "proof.qp.z").write_bytes(best["packed"])
    checked = prove.check(c, r, zlib.decompress(best["packed"]))
    lengths = sorted(len(d) for d, _ in examples)
    return dict(name=name, bytes=best["bytes"], longest=longest, lemmas=best["lemmas"], gates=best["gates"], file=len(best["packed"]),
                ms=checked["ms"], examples=len(examples), median=lengths[len(lengths) // 2], maximum=lengths[-1])


def stretches(name: str, seconds: float, part: int, parts: int) -> dict:
    c_src, rust, examples = paid(name)
    c, r = build.compile_c(c_src), judge.admit_translation(rust)[1]
    got = prove.sweep(c, r, examples, seconds=seconds, each=5, part=part, parts=parts)
    if got["result"] == "broken":
        raise RuntimeError(f"{name}: BROKEN by {got}")
    if len(prove.check_all(c, r, got["proofs"])) != got["proved"]:
        raise RuntimeError(f"{name}: a proof is missing")
    return dict(name=name, proved=got["proved"], stopped=got["stopped"], skipped=got["skipped"])


def run(task: tuple) -> dict:
    return globals()[task[0]](*task[1:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=120, help="for the short-input proof of each job")
    ap.add_argument("--sweep", type=float, default=120, help="for the long inputs of each job, on every worker")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 5))
    ap.add_argument("--only", nargs="*", default=JOBS)
    a = ap.parse_args()
    index = OUT / "index.json"
    rows = {r["name"]: r for r in json.loads(index.read_text())} if index.exists() else {}
    tasks = [("ladder", n, a.seconds) for n in a.only if a.seconds] + [
        ("stretches", n, a.sweep, i, a.workers) for n in a.only if a.sweep for i in range(a.workers)]
    if a.sweep:
        for n in a.only:
            rows.setdefault(n, {}).update(proved=0, stopped=0, skipped=0)
    with multiprocessing.get_context("spawn").Pool(a.workers) as pool:
        for got in pool.imap_unordered(run, tasks):
            row = rows.setdefault(got["name"], {})
            if "bytes" in got:
                row.update(got)
                print(got, flush=True)
            else:
                for k in ("proved", "stopped", "skipped"):
                    row[k] = row.get(k, 0) + got[k]
    rows = [rows[n] for n in JOBS if n in rows]
    index.write_text(json.dumps(rows, indent=1) + "\n")
    table = "\n".join(
        f"| [`{r['name']}`]({r['name']}/) | {r['bytes']} bytes | {r['lemmas']:,} | {r['ms']} ms | {r['longest']} bytes | "
        f"{r.get('proved', 0):,} | {r.get('stopped', 0):,} | {r.get('skipped', 0):,} |" for r in rows)
    (OUT / "README.md").write_text(f"""# Proofs for the paid testnet jobs

Written by `python scripts/prove_jobs.py`. Do not edit by hand. What a proof does and does not say is in
[../proofs.md](../proofs.md).

| Job | Proven for every input up to | Steps in the proof | Time to check | Longest reached | Stretches proven | Too hard | Not tried |
|---|---|---|---|---|---:|---:|---:|
{table}

- **Every input up to N bytes** means every value of every byte, every length from 0 to N and every output capacity.
- **Longest reached** can be larger than what is stored here, because the file for it was over {MAX_FILE / 1e6:g} MB.
- **Stretches** cover longer inputs. Take one of the job's own examples, let 4 neighbouring bytes be anything at all, keep the
  rest, and prove that the Rust still matches the C. Too hard means not settled in 5 seconds. None was found wrong.

Check one yourself. It compiles both sides on your machine and searches for nothing:

```
cargo build --release --offline --manifest-path prover/Cargo.toml
python -m quench check-proof docs/proofs/dns_parse/job.c docs/proofs/dns_parse/job.rs docs/proofs/dns_parse/proof.qp.z
```
""")


if __name__ == "__main__":
    main()
