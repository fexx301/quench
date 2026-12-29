"""Does the C behave the same as a normal 64-bit program and in our reference build, where `long`, `size_t` and pointers have 32 bits?

  python scripts/unseen_native.py          the 48 unseen functions, and which side the recorded Rust agrees with
  python scripts/unseen_native.py pool     all functions they were drawn from
  python scripts/unseen_native.py extract  the same functions taken in by `quench extract`, with and without --bits 64. About a minute

Needs a C compiler for this machine (`cc`). Runs the public functions of docs/unseen-v1/pool.jsonl natively, each input in a process of its own.
"""
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, extract, job, rules, sandbox  # noqa: E402

DOCS = ROOT / "docs/unseen-v1"
TESTS = 1000
MAIN = r"""
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>
static int digit(int c) { return c <= '9' ? c - '0' : c - 'a' + 10; }
int main(void) {
  static char line[20000]; static unsigned char in[8192], out[8192];
  while (fgets(line, sizeof line, stdin)) {
    char *space = strchr(line, ' '); unsigned cap = 0, n = (unsigned)(space - line) / 2; sscanf(space, "%u", &cap);
    for (unsigned i = 0; i < n; i++) in[i] = (unsigned char)(digit(line[2 * i]) * 16 + digit(line[2 * i + 1]));
    fflush(stdout);
    pid_t child = fork();
    if (!child) {
      alarm(5);
      int r = target(in, n, out, cap); printf("%d ", r);
      for (int i = 0; i < r && i < (int)cap; i++) printf("%02x", out[i]);
      printf("\n"); fflush(stdout); _exit(0);
    }
    int status; waitpid(child, &status, 0); if (status) printf("trap\n");
  }
}
"""


def rows(name):
    return {(r := json.loads(line))["c_sha256"]: r for line in (DOCS / name).open()}


def native(c, cases):
    """What each case gives in a program built for this machine, or None if it does not build here."""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "t.c").write_text("#include <stdint.h>\n#include <stddef.h>\n#include <string.h>\n" + c + MAIN)
        if subprocess.run(["cc", "-w", "-O1", "-fwrapv", "-fno-builtin", "-D_FORTIFY_SOURCE=0", "-o", f"{tmp}/t", f"{tmp}/t.c"], capture_output=True).returncode:
            return None
        text = "".join(f"{data.hex()} {cap}\n" for data, cap in cases)
        return subprocess.run([f"{tmp}/t"], input=text, capture_output=True, text=True).stdout.splitlines()


def ours(wasm, cases):
    run = sandbox.Runner(wasm)
    return ["trap" if (o := run.run(*case)).trapped or o.out_of_fuel else f"{o.rc} {o.output[:max(0, o.rc)].hex()}" for case in cases]


def differ(a, b):
    return sum("trap" not in (x, y) and x != y for x, y in zip(a, b))


def compare(row, results):
    examples = [(bytes.fromhex(h), cap) for h, cap in row["examples"]]
    cases = examples + job.hidden_tests(row["c"], examples, "native", TESTS)
    cases += [(bytes.fromhex(r["witness"][0]), r["witness"][1]) for r in results.values() if r.get("witness")]
    real = native(row["c"], cases)
    if real is None:
        return None
    build32 = ours(build.compile_c(row["c"]), cases)
    out = {"runs": len(cases), "32-bit build": differ(real, build32)}
    for name, r in results.items():
        rust = r.get("rust") or (rules.translate(row["c"]) if name == "rules" and r["outcome"] == "solved" else None)
        if rust:
            got = ours(build.compile_rust(rust), cases)
            out[name] = f"{r['outcome']}, differs from the 64-bit program {differ(real, got)} times and from the 32-bit build {differ(build32, got)} times"
    return out


def taken_in(row):
    """How often a job made by `quench extract` differs from the 64-bit program: {bits: (runs that differ, runs)}, or why there is no such job."""
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "x.c"
        file.write_text(row["c"].split("static const uint8_t *q_in;")[0])  # without the old harness
        for bits in (32, 64):
            source = extract.Source(file, bits=bits)
            try:
                made = extract.make(source, row["function"])
            except extract.Unsupported as e:
                out[bits] = str(e)
                continue
            with patch.multiple(extract, wide=lambda c: c, HEAD_64=""):
                real = native(source.job(row["function"], made["linked"])["c"], cases := job.hidden_tests(made["c"], made["examples"], "native", 400))
            out[bits] = (differ(real, ours(build.compile_c(made["c"]), cases)), len(cases)) if real else "not built on this machine"
    return out


def by_extract(pool):
    with ProcessPoolExecutor() as workers:
        found = list(zip(pool.values(), workers.map(taken_in, pool.values())))
    for bits in (32, 64):
        jobs = [(row["function"], f[bits]) for row, f in found if isinstance(f[bits], tuple)]
        print(f"--bits {bits}: {sum(not n for _, (n, _) in jobs)} of {len(jobs)} jobs behave exactly like the 64-bit program ({sum(runs for _, (_, runs) in jobs)} runs). "
              f"The others: {', '.join(name for name, (n, _) in jobs if n)}")


def main():
    if sys.argv[1:] == ["extract"]:
        return by_extract(rows("pool.jsonl"))
    pool, runs = rows("pool.jsonl"), {n: rows(f"results-{n}.jsonl") for n in ("haiku", "rules")}
    keys = list(pool if sys.argv[1:] == ["pool"] else runs["haiku"])
    with ThreadPoolExecutor(8) as threads:
        found = list(threads.map(lambda k: compare(pool[k], {} if keys == list(pool) else {n: r[k] for n, r in runs.items()}), keys))
    done = [(pool[k], f) for k, f in zip(keys, found) if f]
    print(f"{sum(not f['32-bit build'] for _, f in done)} of {len(done)} functions behave the same as a 64-bit program and in our 32-bit build ({sum(f['runs'] for _, f in done)} runs)")
    for row, f in done:
        if f["32-bit build"] or any(not str(f.get(n, "solved")).startswith("solved") for n in ("haiku", "rules")):
            print(f"{row['repo']} {row['function']}: {f}")
    print("not built on this machine:", [pool[k]["function"] for k, f in zip(keys, found) if not f])


if __name__ == "__main__":
    main()
