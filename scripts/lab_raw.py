"""Only on the test branch: what the reader finds in every copy of the attack lab, saved so that any rule can be tried on it. python scripts/lab_raw.py K/N"""
import pickle
import statistics
import sys
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import alike, build, prove  # noqa: E402
from quench.c_adapter import prepare  # noqa: E402
from scripts import copy_lab as lab  # noqa: E402

BUILDS = "z", "plain"


def read(rust, c_wasm, tests):
    out = {}
    for b in BUILDS:
        try:
            wasm = build.compile_rust(alike.INLINING.sub("", rust), b)
        except build.CompileError:
            wasm = build.compile_rust(rust, b)
        try:
            r = prove.needed(c_wasm, wasm, alike._library(b), tests)
            out[b] = {k: r[k] for k in ("needed", "origins", "flow", "own", "steps")}
        except ValueError as e:
            out[b] = str(e)
    return out


def c_plain(src):
    """The C, not optimised and without checks."""
    prefix, body = prepare(src)
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        (d / "ref.c").write_text(prefix + body + build.C_HARNESS)
        for cmd in ([*build._zig_cc(), "-mbulk-memory", "-fno-builtin", "-O0", "-fno-sanitize=all", "-nostdlib", "-c", str(d / "ref.c"), "-o", str(d / "ref.o")],
                    [build._rust_lld(), "-flavor", "wasm", "--no-entry", "--export-dynamic", "--strip-all", f"-zstack-size={build.WASM_STACK_BYTES}", str(d / "ref.o"), "-o",
                     str(d / "ref.wasm")]):
            r = build._run(cmd, d)
            assert not r.returncode, r.stderr[-600:]
        return (d / "ref.wasm").read_bytes()


def one(todo):
    name, (program, rust, c, tests) = todo
    c_wasm = build.compile_c(c)
    made, marks = lab.copies(name, rust, c, tests)
    r = prove.needed(c_wasm, c_plain(c), alike._library("plain"), tests)
    return {k: r[k] for k in ("origins", "flow", "own")}, name, program, marks, [t for t, _ in made], alike.needs((c, c_wasm)), [read(t, c_wasm, tests) for t, _ in made]


if __name__ == "__main__":
    k, n = map(int, sys.argv[1].split("/"))
    began = time.time()
    todo = [(name, base) for name in lab.DISGUISES for base in lab.bases()][k::n]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(one, todo))
    out = ROOT / ".cache" / "copy_lab" / f"raw-{k}.bin"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(zlib.compress(pickle.dumps(rows), 6))
    print(len(rows), "attacks", f"{time.time() - began:.0f} s", out.stat().st_size, "bytes", "marks", statistics.mean(m for r in rows for m in r[2]))
