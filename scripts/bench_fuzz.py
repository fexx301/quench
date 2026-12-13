"""Fuzzer throughput: executions per second of the Python fuzzer (exact count, as the audit runs it)
and of the native engine (engine/, wall-clock mode, as breakers run it) on 1 thread and on every core,
against the correct reference of three families, so the whole budget is spent searching.
Then one-shot sandbox.run against a reused sandbox.Runner on 600 inputs.

  cargo build --manifest-path engine/Cargo.toml --release --offline
  python scripts/bench_fuzz.py
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, ".")
from quench import build, fuzz, judge
from quench.tasks import FAMILIES, make_task, hidden_inputs
from wasmtime import _ffi
for fam in ("crc32", "json_min", "inflate"):
    t = make_task(fam, 77)
    c = build.compile_c(t.c_src); _, r = judge.admit_translation(t.render(FAMILIES[fam].rust_reference))
    seeds = hidden_inputs(t, 64, salt="bench")
    n = 3000; t0 = time.time()
    fuzz.find_divergence(c, r, budget_s=1e9, seed=1, corpus=seeds, max_execs=n, use_native=False)
    py = n / (time.time() - t0)
    res = {}
    for th in (1, os.cpu_count()):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td); (d / "c.wasm").write_bytes(c); (d / "r.wasm").write_bytes(r)
            cfg = {"libwasmtime": str(_ffi.filename), "c_wasm": str(d / "c.wasm"), "r_wasm": str(d / "r.wasm"), "budget_ms": 5000,
                   "seed": 1, "threads": th, "corpus": [[b.hex(), cap] for b, cap in seeds], "tokens": []}
            (d / "cfg.json").write_text(json.dumps(cfg))
            out = subprocess.run([str(fuzz.native_fuzzer_bin()), str(d / "cfg.json")], capture_output=True, text=True, timeout=60).stdout
            j = json.loads(out.strip().splitlines()[-1]); res[th] = j
    e1 = res[1].get("execs"); en = res[os.cpu_count()].get("execs")
    print(f"{fam}: python {py:,.0f}/s | native 1 thread {e1/5:,.0f}/s ({e1/5/py:.0f}x) | native {os.cpu_count()} threads {en/5:,.0f}/s ({en/5/py:.0f}x) | found={res[1].get('found')}")
from quench import sandbox  # noqa: E402
for fam in ("crc32", "json_min"):
    t = make_task(fam, 77); _, r = judge.admit_translation(t.render(FAMILIES[fam].rust_reference))
    cases = hidden_inputs(t, 600, salt="b")
    t0 = time.time(); [sandbox.run(r, d, cap) for d, cap in cases]; per = time.time() - t0
    run = sandbox.Runner(r); t0 = time.time(); [run.run(d, cap) for d, cap in cases]; reuse = time.time() - t0
    print(f"{fam}: sandbox.run {len(cases)/per:,.0f}/s, reused Runner {len(cases)/reuse:,.0f}/s ({per/reuse:.1f}x)")
