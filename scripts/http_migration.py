"""Check the picohttpparser migration against the pinned upstream C. Offline, no model, wallet or network.

  python scripts/http_migration.py                  run every check
  python scripts/http_migration.py --bench          also time upstream's bench.c on both, one at a time
  python scripts/http_migration.py --write          regenerate the Quench job and provenance first
  python scripts/http_migration.py --bundle x.zip   write the downloadable crate
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, fuzz, job, judge, sandbox  # noqa: E402

CRATE = ROOT / "migrations/quench-http"
UP = CRATE / "upstream"
JOB = ROOT / "examples/jobs/picohttpparser"
CHUNKED = ROOT / "examples/jobs/picohttpparser-chunked"
COMMIT = "dd573d8fa9264c646a400e96ce9f07dea6f156e4"
SALT = "picohttpparser-" + COMMIT  # a public label, not a block hash: these cases are not blind
HASHES = {
    "picohttpparser.c": "8aacb701e60a3a5c600f51845d9554463773eafed88f9c4f47472ed5dac6a942",
    "picohttpparser.h": "1fc9074dd12418b2b91e55ef3a8279bccf8d3577b790dea6f2f908ab2a157f1c",
    "test.c": "8d1022f83a389f64fe6036774b5709b5dfef964bc93a6e7fa275110b87bdb42f",
    "bench.c": "cf44504db5908792d4f7c6355a7a05ba80cf2411efb85995fc6e2933ec9feca7",
    "picotest/picotest.c": "72120332672545ec7ea481652fb423d3e3c958cff82239eeb3afb052ec37ed66",
    "picotest/picotest.h": "e5bbe9d14f4b7083328f61d3c27387fd24bd810961d2042800ebac95056625b6",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def job_c():
    """Upstream's .c with its own header inlined, system headers replaced, and the entry point appended."""
    src = (UP / "picohttpparser.c").read_text()
    # The judge has no SSE4.2, so only the include of its intrinsics goes. Function bodies are untouched.
    for old, new in ((r"#ifdef __SSE4_2__\n#ifdef _MSC_VER\n#include.*?#endif\n#endif\n", ""),
                     (r"#include <assert\.h>\n", "#define assert(x) ((x) ? (void)0 : __builtin_trap())\n"),
                     (r'#include "picohttpparser\.h"\n', lambda _: (UP / "picohttpparser.h").read_text())):
        src, n = re.subn(old, new, src, count=1, flags=re.S)
        assert n == 1, old
    src = src.replace("#include <sys/types.h>\n", "typedef __PTRDIFF_TYPE__ ssize_t;\n")
    return src + (JOB / "harness.c").read_text()


def chunked_c():
    """The chunked decoder alone, small enough for a live miner. Same input and output format as the full job."""
    def cut(text, start, end):
        at = text.index(start)
        return text[at:text.index(end, at)]
    full, harness, header = job_c(), (JOB / "harness.c").read_text(), (UP / "picohttpparser.h").read_text()
    branch = cut(harness, "        struct phr_chunked_decoder d", "    } else {")
    return "".join((
        f"/* Chunked decoder of picohttpparser {COMMIT[:8]}, MIT, see migrations/quench-http/PICOHTTPPARSER-COPYRIGHT */\n",
        "#include <stddef.h>\n#include <string.h>\ntypedef __PTRDIFF_TYPE__ ssize_t;\n",
        "#define assert(x) ((x) ? (void)0 : __builtin_trap())\n",
        cut(header, "/* should be zero-filled", "/* the function rewrites"),
        cut(full, "enum {\n    CHUNKED_IN_CHUNK_SIZE", "#undef CHECK_EOF"),
        cut(harness, "static uint8_t *q_out", "static void q_span"),
        cut(harness, "int32_t target", "    static struct phr_header"),
        cut(harness, "    if (n < 4)", "    if ((in[0] & 3) == 3)"),
        re.sub(r"^    ", "", branch, flags=re.M),
        "    return q_pos > cap ? -2 : (int32_t)q_pos;\n}\n"))


def candidate():
    """The crate's parser.rs, unmodified, plus the entry point."""
    return "#![no_std]\n" + (CRATE / "src/parser.rs").read_text() + (JOB / "harness.rs").read_text()


def examples():
    """Every input literal in upstream's test.c, in the harness format."""
    def raw(s):
        return s.encode("latin-1").decode("unicode_escape").encode("latin-1")
    lit = r'"((?:\\.|[^"\\])*)"'
    text = (UP / "test.c").read_text(encoding="latin-1")
    out = []
    for mode, name in enumerate(("test_request", "test_response", "test_headers")):
        body = text.split(f"static void {name}(void)")[1].split("#undef PARSE")[0]
        for s, last in re.findall(rf"PARSE\({lit}, (.*?), -?\d, ", body):
            data = raw(s)
            hint = len(data) - 1 if last.startswith("strlen") else int(last)
            out.append(bytes([mode, 4]) + hint.to_bytes(2, "little") + data)
    for trailer, s in re.findall(rf"\[i\]\(__LINE__, (\d), {lit}", text):
        out += [bytes([3, int(trailer) | step << 2, 0, 0]) + raw(s) for step in (0, 1)]
    out += [bytes([3, step << 2, 0, 0]) + raw(s)
            for s in re.findall(rf"test_chunked_failure\(__LINE__, {lit}", text) for step in (0, 1)]
    # Upstream reaches the overhead limit with a million chunks. Start near it instead.
    out += [bytes([3, 2 | 1 << 2]) + n.to_bytes(2, "little") + b"1\r\na\r\n1\r\nb" for n in (25599, 25600, 25855)]
    # Mutation testing showed upstream's inputs miss multi-digit sizes and both exact edges of that limit.
    out += [bytes([3, step << 2, 0, 0]) + b"1A\r\n" + b"x" * 26 + b"\r\n102\r\n" + b"y" * 258 + b"\r\n0\r\n\r\n"
            for step in (0, 7)]
    out += [bytes([3, 2]) + n.to_bytes(2, "little") + b"1;" + b"a" * k
            for n, k in ((25472, 509), (25472, 510), (25478, 997), (25478, 998), (25478, 999), (25478, 1002))]
    request = "".join(re.findall(lit, (UP / "bench.c").read_text().split("#define REQ")[1].split("int main")[0]))
    out.append(bytes([0, 16, 0, 0]) + raw(request))
    return [(data, 4096) for data in out] + [(out[0], 8)]


def generated():
    c, ex = job_c(), examples()
    yield JOB / "job.c", c.encode()
    yield JOB / "examples.txt", "".join(f"{d.hex()} {cap}\n" for d, cap in ex).encode()
    yield CHUNKED / "job.c", chunked_c().encode()
    yield CHUNKED / "examples.txt", "".join(f"{d.hex()} {cap}\n" for d, cap in ex if d[0] & 3 == 3).encode()
    yield CRATE / "provenance.json", (json.dumps(dict(
        upstream="https://github.com/h2o/picohttpparser", commit=COMMIT, files=HASHES,
        translator="Claude Opus 5.6 in an interactive Claude Code session. Not a subnet submission.",
        parser_sha256=sha((CRATE / "src/parser.rs").read_bytes()), job_sha256=sha(c.encode()),
        candidate_sha256=sha(candidate().encode())), indent=2) + "\n").encode()


# Each check below is independent, returns one line, and raises on any difference.

def wasm_cases(n):
    c, rust = job_c(), candidate()
    tests = job.hidden_tests(c, examples(), SALT, n)
    if len(tests) != n:
        raise ValueError(f"only {len(tests)} cases")
    verdict, wasm = judge.admit_translation(rust)
    if wasm is None:
        raise ValueError(f"{verdict.code}: {verdict.detail}")
    c_run, r_run = sandbox.Runner(build.compile_c(c)), sandbox.Runner(wasm)
    fuel = {}
    idle = [[run.run(bytes([mode, 0, 0, 0])).fuel for run in (c_run, r_run)] for mode in range(4)]
    for data, cap in tests:
        a, b = c_run.run(data, cap), r_run.run(data, cap)
        if a.observable() != b.observable():
            raise ValueError(f"differs on {data.hex()} cap {cap}: {a.observable()} {b.observable()}")
        if len(data) >= 4:
            row = fuel.setdefault(("request", "response", "headers", "chunked")[data[0] & 3], [0, 0, 0])
            for i, v in enumerate((1, a.fuel - idle[data[0] & 3][0], b.fuel - idle[data[0] & 3][1])):
                row[i] += v
    detail = ", ".join(f"{k} {v[0]} cases fuel C {v[1]:,} Rust {v[2]:,}" for k, v in fuel.items())
    return f"sandbox: {n} cases match ({len(set(tests))} distinct). Net of an empty call, {detail}"


def wasm_fuzz(seconds):
    c, rust = build.compile_c(job_c()), candidate()
    wasm = build.compile_rust(rust)
    if not fuzz.native_fuzzer_bin():
        raise ValueError("build engine/ first: cargo build --release --offline --manifest-path engine/Cargo.toml")
    hit = fuzz.find_divergence(c, wasm, budget_s=seconds, seed=7, corpus=examples(),
                               tokens=fuzz.constants(wasm, rust), threads=2)
    if hit:
        raise ValueError(f"fuzzer found {hit[0].hex()} cap {hit[1]}")
    return f"coverage fuzzer: nothing found in {seconds} s on 2 threads"


def mutants():
    c, rust = job_c(), candidate()
    caught, compiled = job.mutation_score(c, rust, job.hidden_tests(c, examples(), SALT))
    return f"test strength: 400 cases catch {caught} of {compiled} single-site mutants (some are equivalent)"


def upstream_suite(tmp):
    """test.c, unmodified, linked once with the C and once with the Rust."""
    taps = []
    for name, lib in (("c", UP / "picohttpparser.c"), ("rust", CRATE / "target/release/libphr.a")):
        exe = Path(tmp, "suite-" + name)
        subprocess.run([os.environ.get("CC", "cc"), "-Wall", "-fsanitize=address,undefined", "-o", exe, "test.c",
                        "picotest/picotest.c", lib, "-lpthread", "-ldl", "-lm"], cwd=UP, check=True, capture_output=True)
        r = subprocess.run([exe], cwd=UP, capture_output=True, text=True,
                           env={**os.environ, "UBSAN_OPTIONS": "halt_on_error=1"})
        if r.returncode or re.search(r"^\s*not ok", r.stdout, re.M):
            raise ValueError(f"upstream suite failed with {name}\n{r.stdout[-2000:]}{r.stderr[-2000:]}")
        taps.append(r.stdout)
    if taps[0] != taps[1]:
        raise ValueError("upstream suite output differs")
    return f"upstream test.c: {len(re.findall(r'^ +ok', taps[1], re.M))} assertions pass on Rust, output identical to C"


class Hdr(C.Structure):
    _fields_ = [("name", C.c_void_p), ("name_len", C.c_size_t), ("value", C.c_void_p), ("value_len", C.c_size_t)]


class Dec(C.Structure):
    _fields_ = [("left", C.c_size_t), ("trailer", C.c_char), ("hex", C.c_char), ("state", C.c_char),
                ("read", C.c_uint64), ("overhead", C.c_uint64)]


def observe(lib, data):
    """One call through the native 64-bit C ABI. Pointers become offsets and unused slots must stay untouched."""
    mode, opt, arg, body = data[0] & 3, data[1], data[2] | data[3] << 8, data[4:]
    buf = C.create_string_buffer(body, len(body) + 1)
    base = C.addressof(buf)
    if mode == 3:
        d, at, ready, log, step = Dec(trailer=opt & 1), 0, 0, [], opt >> 2 or len(body) or 1
        if opt & 2:
            d.overhead, d.read = arg * 4, arg * 4 + (arg & 255) * 256
        while True:
            size = C.c_size_t(min(step, len(body) - at))
            C.memmove(base + ready, body[at:at + size.value], size.value)
            at += size.value
            ret = lib.phr_decode_chunked(C.byref(d), C.c_void_p(base + ready), C.byref(size))
            ready += size.value
            log.append((ret, size.value, bytes(d), lib.phr_decode_chunked_is_in_data(C.byref(d))))
            if ret != -2 or at == len(body):
                return log, buf.raw[:ready + max(ret, 0)]
    off = lambda p: None if p is None else p - base  # noqa: E731
    n = C.c_size_t(opt % 17)
    hs = (Hdr * 17)()
    C.memset(hs, 0xA5, C.sizeof(hs))
    a, b, al, bl, minor, status = C.c_void_p(), C.c_void_p(), C.c_size_t(), C.c_size_t(), C.c_int(), C.c_int()
    size, last, r = C.c_size_t(len(body)), C.c_size_t(arg % (len(body) + 1)), C.byref
    if mode == 0:
        ret = lib.phr_parse_request(buf, size, r(a), r(al), r(b), r(bl), r(minor), hs, r(n), last)
    elif mode == 1:
        ret = lib.phr_parse_response(buf, size, r(minor), r(status), r(a), r(al), hs, r(n), last)
    else:
        ret = lib.phr_parse_headers(buf, size, hs, r(n), last)
    # C may leave a half-written header at index n after an error, which the documentation excludes.
    return (ret, off(a.value), al.value, off(b.value), bl.value, minor.value, status.value,
            [(off(h.name), h.name_len, off(h.value), h.value_len) for h in hs[:n.value]], bytes(hs)[32 * (n.value + 1):])


def native(tmp, seed, n):
    ext = "dylib" if sys.platform == "darwin" else "so"
    libs = [C.CDLL(str(p)) for p in (Path(tmp, "libc-phr." + ext), CRATE / f"target/release/libphr.{ext}")]
    for lib in libs:
        lib.phr_decode_chunked.restype = C.c_ssize_t
    rng, pool = random.Random(seed), [e for e in examples() if e[1] == 4096]
    tokens = [b"\r\n", b"\r\n\r\n", b"\n", b" ", b"\t", b":", b"\0", b"\x7f", b"\xff", b"HTTP/1.1", b"0\r\n", b"f" * 16]
    for i in range(n):
        data = pool[i][0] if i < len(pool) else fuzz._mutate(rng, rng.choice(pool)[0], tokens, pool)
        if len(data) >= 4 and (x := observe(libs[0], data)) != (y := observe(libs[1], data)):
            raise ValueError(f"native ABI differs on {data.hex()}\nC    {x}\nRust {y}")
    return n


def bench(tmp):
    """Upstream's bench.c, one process at a time in alternating order. Run on an otherwise idle machine."""
    times = {"c": [], "rust": []}
    for name, lib in (("c", UP / "picohttpparser.c"), ("rust", CRATE / "target/release/libphr.a")):
        subprocess.run([os.environ.get("CC", "cc"), "-O3", "-o", Path(tmp, "bench-" + name), UP / "bench.c", lib,
                        "-lpthread", "-ldl", "-lm"], check=True, capture_output=True)
    for i in range(6):
        for name in ("c", "rust") if i % 2 else ("rust", "c"):
            start = time.perf_counter()
            subprocess.run([Path(tmp, "bench-" + name)], check=True)
            times[name].append((time.perf_counter() - start) * 100)  # 10 million requests, so ns each
    return "upstream bench.c, median ns per request (min to max): " + ", ".join(
        f"{k} {statistics.median(v):.0f} ({min(v):.0f} to {max(v):.0f})" for k, v in times.items())


def members():
    """(file, name in the ZIP) for the crate and its Quench job. No build outputs."""
    paths = [p for p in sorted(CRATE.rglob("*")) if p.is_file() and "target" not in p.relative_to(CRATE).parts
             and not p.name.startswith(".")]
    paths += [JOB / name for name in ("job.c", "harness.c", "harness.rs", "examples.txt")]
    return [(p, "quench-http/" + p.relative_to(CRATE if p.is_relative_to(CRATE) else ROOT).as_posix()) for p in paths]


def bundle(destination):
    with zipfile.ZipFile(destination, "w") as archive:
        for path, name in members():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    print(destination, sha(destination.read_bytes()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--bundle", type=Path)
    ap.add_argument("--seconds", type=int, default=30, help="coverage fuzzing time")
    a = ap.parse_args()
    for name, want in HASHES.items():
        if sha((UP / name).read_bytes()) != want:
            raise SystemExit(f"upstream/{name} is not the pinned file")
    for path, data in generated():
        if a.write:
            path.write_bytes(data)
        if not path.exists() or path.read_bytes() != data:
            raise SystemExit(f"{path.relative_to(ROOT)} is stale, review the change and run --write")
    subprocess.run(["cargo", "build", "--release", "--offline", "--locked", "-q", "-p", "quench-http-capi"],
                   cwd=CRATE, check=True)
    with tempfile.TemporaryDirectory() as tmp:
        ext = "dylib" if sys.platform == "darwin" else "so"
        subprocess.run([os.environ.get("CC", "cc"), "-O2", "-shared", "-fPIC", "-o", Path(tmp, "libc-phr." + ext),
                        UP / "picohttpparser.c"], check=True)
        build.compile_c(job_c()), build.compile_rust(candidate())  # fill the cache once before the pool
        with ProcessPoolExecutor(6) as pool:
            runs = [pool.submit(upstream_suite, tmp), pool.submit(wasm_cases, 4000), pool.submit(mutants),
                    pool.submit(wasm_fuzz, a.seconds)]
            diffs = [pool.submit(native, tmp, seed, 100_000) for seed in range(2)]
            for run in runs:
                print(run.result(), flush=True)
            print(f"native 64-bit ABI: {sum(d.result() for d in diffs):,} calls match", flush=True)
        if a.bench:
            print(bench(tmp))
    if a.bundle:
        bundle(a.bundle)


if __name__ == "__main__":
    main()
