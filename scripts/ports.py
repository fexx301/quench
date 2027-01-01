"""Published Rust packages against C code for the same job: do they give the same answers?

  python scripts/ports.py [package ...] [--write | --fixed]

Downloads 19 packages from crates.io and the C code, each in one fixed version with its checksum. The Rust is compiled as it was published,
with its default features. The C gets the few changes that it needs to compile without a C library. Both run as WebAssembly in Quench's
sandbox: ordinary examples first, then 20 seconds of attack, then the prover, from short inputs to longer ones.

No code of a package runs outside the sandbox. What a package depends on is replaced by a stand-in of ours (scripts/stand_ins), and its
build scripts are not used. --write saves the results in docs/ports.json. docs/ports.md explains them. --fixed tests the versions that were
released after our reports instead.
"""
from __future__ import annotations

import hashlib
import io
import json
import random
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, fuzz, judge, prove, sandbox  # noqa: E402

CACHE = ROOT / ".cache" / "ports"
STAND_INS = ROOT / "scripts" / "stand_ins"
RESULTS = ROOT / "docs" / "ports.json"
ATTACK, PROVE = 20, 40  # seconds
CAP = 4096

PACKAGES = {  # version, and the checksum that crates.io gives for it
    "heatshrink": ("0.2.0", "8b94defcbbb6dc44a18c52fb872edc27fff6dad1c093e7b88ea3bc8f732e19f5"),
    "smaz": ("0.1.0", "1f9ecc6775a24d971affc5b0e8549207ff53cf80eb661592165d67e0170a1fb0"),
    "xxtea": ("0.2.0", "e52655abf007cc0520d91ac9e89d4fd34d5eb7462269d24b6c29edea6e47c29c"),
    "punycode": ("0.4.1", "e9e1dcb320d6839f6edb64f7a4a59d39b30480d4d1765b56873f7c858538a5fe"),
    "hashers": ("1.0.1", "b2bca93b15ea5a746f220e56587f71e73c6165eab783df9e26590069953e3c30"),
    "porter-stemmer": ("0.1.2", "b79930494aea54869101ef3fb694fdb53383c0c5bcecc7d729ddad85fe0fa338"),
    "half": ("2.7.1", "6ea2d84b969582b4b1864a92dc5d27cd2b77b622a8d79306834f1be5ba20d84b"),
    "qoi": ("0.4.1", "7f6d64c71eb498fe9eae14ce4ec935c555749aef511cca85b5568910d6e48001"),
    "siphasher": ("1.0.6", "cec46f711611ccc34f2e73b2c8a1ae785dc993c84467a374c7f9f70cc30acfb5"),
    "murmur3": ("0.6.1", "dd853d0889dbf1fad6095692319333d0291a259e9ba4c5dde5cd4ac753e2f6e8"),
    "murmurhash3": ("0.0.5", "a2983372caf4480544083767bf2d27defafe32af49ab4df3a0b7fc90793a3664"),
    "cobs": ("0.5.1", "dd93fd2c1b27acd030440c9dbd9d14c1122aad622374fe05a670b67a4bc034be"),
    "z85": ("3.0.7", "c6e61e59a957b7ccee15d2049f86e8bfd6f66968fcd88f018950662d9b86e675"),
    "lzf": ("1.0.0", "c034ef7ca69017088f8522e6f74301232f13ba43b5640941abc4dce26f530521"),
    "levenshtein": ("1.0.5", "db13adb97ab515a3691f56e4dbab09283d0b86cb45abd991d8634a9d6f501760"),
    "oorandom": ("11.1.5", "d6790f58c7ff633d8771f42965289203411a5e5c68388703c06e14f24770b41e"),
    "jumphash": ("0.1.10", "7966ce5dbb21020167cf2793be2e94e4e8ce32651648fd34ac5d2cc6fc1684e6"),
    "metrohash": ("1.0.7", "a84011bfadc339f60fbcc38181da8a0a91cd16375394dd52edf9da80deacd8c5"),
    "audio-codec-algorithms": ("0.8.1", "1254ebf6529f3763c491acfb5ab6e960809e3c75a38584cc664f8c5667fb7107"),
}
FIXED = {  # released after a report of ours
    "heatshrink": ("0.3.0", "7b5d4343294ecc51b33be1a724ca6fbf2152bb548ade87982f044f7e2d737ce0"),
}
NEEDS = {"smaz": ["lazy_static"], "hashers": ["fxhash"], "porter-stemmer": ["unicode_segmentation"], "half": ["cfg_if", "zerocopy"],
         "qoi": ["bytemuck"], "cobs": ["heapless", "thiserror"], "jumphash": ["rand", "siphasher"], "zerocopy": ["zerocopy_derive"]}
MACROS = {"thiserror", "zerocopy_derive"}  # these stand-ins run inside the compiler, so they are ours too, and make no code

GITHUB = "https://raw.githubusercontent.com/"
ORIGINALS = {
    "heatshrink_config.h": (GITHUB + "atomicobject/heatshrink/fa9f8f2f717c50c4333fe650a8edad10e269e32d/heatshrink_config.h",
                            "7e91307108451351dfe5631410c7344466ff153f3d2a2454dcf8d003325512ff"),
    "heatshrink_common.h": (GITHUB + "atomicobject/heatshrink/7d419e1fa4830d0b919b9b6a91fe2fb786cf3280/heatshrink_common.h",
                            "b64f5af3614f6f892d0e01cbe030bf13f1f781a018840a27b64ede82d6971ef3"),
    "heatshrink_decoder.h": (GITHUB + "atomicobject/heatshrink/196bfb2d1ccc964901813e5ec7f7858226823b69/heatshrink_decoder.h",
                             "2678f67add847b08b5debd234e2435135f3b83c8e5cee565789cf9f8c4887096"),
    "heatshrink_decoder.c": (GITHUB + "atomicobject/heatshrink/060f120a8c114f5f7aa5c0758fca2283bcd552a3/heatshrink_decoder.c",
                             "5ced6bb057741a5772edaf46f7c8466b5da1751d7e704ffdb79eedd5aadf7821"),
    "smaz.c": (GITHUB + "antirez/smaz/150e125cbae2e8fd20dd332432776ce13395d4d4/smaz.c",
               "bf293e4c530338069c451e76339560514ec8cd0ae3dca72aa0d9ffc5d26529f2"),
    "xxtea.c": (GITHUB + "xxtea/xxtea-c/7ec961540996934d939572d885ea1d5b21689688/xxtea.c",
                "3755977dfba830b82f204bcef7373e632ad72251f79c1ea08bc77f454367b25c"),
    "rfc3492.txt": ("https://www.rfc-editor.org/rfc/rfc3492.txt", "d1848b1b4f01e20708a64f42394e5f4b840141935bed7f09ad7baeb6693b8772"),
    "lookup3.c": ("http://burtleburtle.net/bob/c/lookup3.c", "364ddc3f9f0c8415e9468458350aff46748c2b8751b359cbe34411561ca122f0"),
    "porter.c": ("https://tartarus.org/martin/PorterStemmer/c_thread_safe.txt",
                 "53068906e459b9478662ca3417c2fe4fd564fce9590f5ef996005ce8cd2e24b7"),
    "porter-words.txt": ("https://tartarus.org/martin/PorterStemmer/voc.txt",
                         "59c1112775c40d8285096a1e064afe083be3e49aa5a33aa025e9858b36881072"),
    "halffloat.c": (GITHUB + "numpy/numpy/7653829fa0d409d5850566cda1c031d9fadc1c22/numpy/core/src/npymath/halffloat.c",
                    "090f713e93bff81043aee000e3b80d93967e34565ceb708b4a6ff82aba6a0b74"),
    "qoi.h": (GITHUB + "phoboslab/qoi/4ab68bbd20618a663255625160c40875713f5485/qoi.h",
              "7de6fca1a285b1c20d38f2723dec8b774eb9f144edb9710800a95feeea09375a"),
    "siphash.c": (GITHUB + "veorq/SipHash/eee7d0d84dc7731df2359b243aa5e75d85f6eaef/siphash.c",
                  "94b6c1f3a24072a8a5afc4fea7fb9e95c5fc2e99657b6b712d991029ffdaa88c"),
    "MurmurHash3.cpp": (GITHUB + "aappleby/smhasher/92cf3702fcfaadc84eb7bef59825a23e0cd84f56/src/MurmurHash3.cpp",
                        "30f121ed155ebf336af398aabb7d8d157afdfafc8d981e7b48d2a1ceb4b63e4e"),
    "cobs.h": (GITHUB + "cmcqueen/cobs-c/05b816ae778506a81c6901da1d58690723303db4/cobs.h",
               "44cf68ab511f2edf8ee1fd39989c2807e8454d12421bf04182aeb73111e1b04c"),
    "cobs.c": (GITHUB + "cmcqueen/cobs-c/952b08894083f30d6585079c4e9a7bcd50242bda/cobs.c",
               "42b1577b95740af441adb6074ea46d7e74edcb301e1e7b01d973acf2ff09b5a2"),
    "spec_32.c": (GITHUB + "zeromq/rfc/3d4c0cef87ed761fe09ab9abf8a6e5ea45df0e9f/src/spec_32.c",
                  "7d9ee8ad6d6a24737395397e97741bd7fe7ff0128befcbd887c9074e343cf04a"),
    "lzf_d.c": (GITHUB + "redis/redis/985430b4fca5ac55b121a98ac0407909c6767530/src/lzf_d.c",
                "5bc74a3cb8a2cf60e174a2e67dc32cc092b1c5dc4474f7bf88f81d30b0cfc194"),
    "levenshtein.c": (GITHUB + "wooorm/levenshtein.c/ca95fe5a48f7afdf5d333d8c0a7014c236171f77/levenshtein.c",
                      "3cca7b8462cf70e2e1c1f3a1878df6dd6fe5da21c1088d0b2abfeb1accbad5e2"),
    "pcg_basic.c": (GITHUB + "imneme/pcg-c-basic/405c6e3b3646b498b86c9167c9bc83db4e37d975/pcg_basic.c",
                    "b6582a071a8a090a293621523c063d125a532d772a2a1eb7d60b3e695fe47746"),
    "metrohash64.cpp": (GITHUB + "jandrewrogers/MetroHash/690a521d9beb2e1050cc8f273fdabc13b31bf8f6/src/metrohash64.cpp",
                        "3d8cdb0d63eef5311caefa1f7f5dbce383266a789f881d5fd763da4f7a321032"),
    "metrohash128.cpp": (GITHUB + "jandrewrogers/MetroHash/690a521d9beb2e1050cc8f273fdabc13b31bf8f6/src/metrohash128.cpp",
                         "d0b3f486bbc35c5da2a581c5bfdc3d10ed3c93535c9fab58a2eec03782e43b11"),
    "g711.c": (GITHUB + "openitu/STL/c7a690846ecb401df5fb518849108303ba1ff173/src/g711/g711.c",
               "bd95a6589fd4318abb156c747d2082b27529a0d43dd0eea2726114ce40f537a9"),
}


# ---- downloads

def fetch(url: str, sha256: str) -> bytes:
    """A file with a known checksum. It is downloaded once, and refused if anything about it changed."""
    kept = CACHE / sha256
    if not kept.is_file():
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=60) as answer:
            data = answer.read()
        verify(url, data, sha256)
        CACHE.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
    data = kept.read_bytes()
    verify(url, data, sha256)
    return data


def verify(url: str, data: bytes, sha256: str) -> None:
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"{url} is not the file that was tested: its checksum differs")


@lru_cache(maxsize=None)
def original(name: str) -> str:
    return fetch(*ORIGINALS[name]).decode("utf-8", "replace")


def plain(name: str) -> str:
    """C text without comments and #include lines."""
    text = re.sub(r'"(?:\\.|[^"\\\n])*"|/\*.*?\*/|//[^\n]*', lambda m: m[0] if m[0][0] == '"' else " ", original(name), flags=re.S)
    return re.sub(r"(?m)^\s*#\s*include[^\n]*", "", text)


def source(package: str) -> Path:
    """The folder of a published package, unpacked."""
    version, sha256 = PACKAGES[package]
    folder = CACHE / f"{package}-{version}"
    if not folder.is_dir():
        data = fetch(f"https://static.crates.io/crates/{package}/{package}-{version}.crate", sha256)
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp, tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            tar.extractall(tmp, filter="data")
            (Path(tmp) / folder.name).rename(folder)
    return folder


# ---- the Rust side

RUSTC = ("--target=wasm32-unknown-unknown", "-Copt-level=2", "-Cpanic=abort", "-Cembed-bitcode=no", "-Awarnings", "--cap-lints=allow")
RUST_FRAME = """
static mut IN: [u8; 4096] = [0; 4096];
static mut OUT: [u8; 4096] = [0; 4096];
#[no_mangle] pub extern "C" fn in_ptr() -> *mut u8 { &raw mut IN as *mut u8 }
#[no_mangle] pub extern "C" fn out_ptr() -> *mut u8 { &raw mut OUT as *mut u8 }
#[no_mangle] pub extern "C" fn run_case(len: u32, cap: u32) -> i32 {
    let (n, c) = (len as usize, cap as usize);
    if n > 4096 || c > 4096 { return -99; }
    unsafe { target(core::slice::from_raw_parts(&raw const IN as *const u8, n), core::slice::from_raw_parts_mut(&raw mut OUT as *mut u8, c)) }
}
/// The answer: a tag (0 is a result, 1 an error) and its bytes.
#[allow(dead_code)] fn put(out: &mut [u8], tag: u8, data: &[u8]) -> i32 {
    if out.len() < data.len() + 1 { return -1; }
    out[0] = tag;
    out[1..1 + data.len()].copy_from_slice(data);
    1 + data.len() as i32
}
#[allow(dead_code)] fn number(b: &[u8]) -> u64 { b.iter().rev().fold(0, |v, x| v << 8 | *x as u64) }
#[allow(dead_code)] fn ascii(b: &[u8]) -> String { b.iter().map(|x| (x & 127) as char).collect() }
"""


def rustc(*args: str) -> None:
    r = subprocess.run([build._rustc(), *args], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "CARGO_PKG_VERSION": "0"})
    if r.returncode:
        raise RuntimeError(f"rustc failed: {r.stderr[-1500:]}")


@lru_cache(maxsize=None)
def library(package: str, features: tuple[str, ...] = ()) -> tempfile.TemporaryDirectory:
    """A folder with the compiled package and what it needs."""
    folder = tempfile.TemporaryDirectory(prefix="quench-ports-")
    compile_into(folder.name, package, features)
    return folder


def compile_into(folder: str, package: str, features: tuple[str, ...] = ()) -> None:
    name, flags = package.replace("-", "_"), []
    for need in NEEDS.get(package, ()):
        compile_into(folder, need)
        flags += ["--extern", f"{need}={next(Path(folder).glob(f'lib{need}.*'))}"]
    if package in MACROS:
        ending = "dylib" if sys.platform == "darwin" else "so"
        return rustc("--edition=2021", "--crate-type=proc-macro", f"--crate-name={name}", str(STAND_INS / f"{name}.rs"),
                     "-o", f"{folder}/lib{name}.{ending}")
    root, edition = STAND_INS / f"{name}.rs", "2021"
    if package in PACKAGES:
        root = source(package) / "src" / "lib.rs"
        manifest = tomllib.loads((source(package) / "Cargo.toml").read_text())
        edition = manifest["package"].get("edition", "2015")
        known, on = manifest.get("features", {}), {"default", *features}
        while more := {f for o in on for f in known.get(o, ()) if f in known} - on:
            on |= more
        flags += [x for f in sorted(on & known.keys()) for x in ("--cfg", f'feature="{f}"')]
    return rustc(*RUSTC, f"--edition={edition}", "--crate-type=rlib", f"--crate-name={name}", "-L", folder, *flags, str(root),
                 "-o", f"{folder}/lib{name}.rlib")


def build_rust(test: Test) -> bytes:
    name, folder = test.package.replace("-", "_"), library(test.package, test.features).name
    text = f"fn target(i: &[u8], out: &mut [u8]) -> i32 {{\n    if i.len() < {test.least} {{ return -1; }}\n{test.rust}\n}}\n{RUST_FRAME}"
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "frame.rs").write_text(text)
        rustc(*RUSTC, "--edition=2021", "--crate-type=cdylib", "-Cstrip=symbols", f"-Clink-arg=-zstack-size={build.WASM_STACK_BYTES}",
              "-L", folder, "--extern", f"{name}={folder}/lib{name}.rlib", f"{tmp}/frame.rs", "-o", f"{tmp}/out.wasm")
        return (Path(tmp) / "out.wasm").read_bytes()


# ---- the C side

C_START = """
#include <limits.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define assert(x) do { if (!(x)) __builtin_trap(); } while (0)
#define memset(d, c, n) __builtin_memset(d, c, n)
#define memcpy(d, s, n) __builtin_memcpy(d, s, n)
#define memmove(d, s, n) __builtin_memmove(d, s, n)
static size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
static int memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = a, *y = b;
    for (size_t i = 0; i < n; i++) if (x[i] != y[i]) return x[i] - y[i];
    return 0;
}
static uint8_t heap[60000] __attribute__((aligned(16)));
static uint32_t used;
static void *malloc(size_t n) {
    n = (n + 15) & ~(size_t)15;
    if (n > sizeof heap - used) return 0;
    used += n;
    return heap + used - n;
}
static void *calloc(size_t a, size_t b) { void *p = malloc(a * b); if (p) memset(p, 0, a * b); return p; }
static void free(void *p) { (void)p; }
"""
C_FRAME = """
static int32_t put(uint8_t *out, uint32_t cap, uint8_t tag, const void *data, uint32_t n) {
    if (cap < n + 1) return -1;
    out[0] = tag;
    for (uint32_t i = 0; i < n; i++) out[1 + i] = ((const uint8_t *)data)[i];
    return (int32_t)n + 1;
}
static uint64_t number(const uint8_t *p, int bytes) { uint64_t v = 0; for (int i = 0; i < bytes; i++) v |= (uint64_t)p[i] << 8 * i; return v; }
"""


def build_c(test: Test) -> bytes:
    return build.compile_c(f"{C_START}{test.original}{C_FRAME}static int32_t test(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {{\n"
                           f"    if (n < {test.least}) return -1;\n{test.c}\n}}\n"
                           "int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) { used = 0; return test(in, n, out, cap); }\n")


# ---- running a test

@dataclass(frozen=True)
class Test:
    package: str
    what: str                     # what is compared
    original: str                 # the C code, prepared
    c: str                        # calls it with `in` and `n`
    rust: str                     # calls the package with `i`
    examples: tuple[bytes, ...]
    least: int = 0                # the shortest input
    lengths: tuple[int, ...] = () # what the prover tries
    whole: bool = False           # the function takes no longer input than that, so a proof covers all of it
    features: tuple[str, ...] = ()


def compare(c: bytes, rust: bytes, examples, lengths=(), attack: float = ATTACK) -> dict:
    """Looks for an input on which the C is well defined and the two disagree. If there is none, says how far the proof reaches."""
    a, b = sandbox.Runner(c), sandbox.Runner(rust)
    cases = [(data, CAP) for data in examples]
    differ = [case for case in cases if judge.check_witness_runners(a, b, *case).code == judge.SEMANTIC_DIVERGENCE_CAUGHT]
    result = {"examples": len(cases), "examples_that_differ": len(differ)}
    proof = None
    hit, by = (min(differ, key=lambda case: len(case[0])), "example") if differ else (None, None)
    if not hit:
        hit, by = fuzz.find_divergence(c, rust, budget_s=attack, seed=1, corpus=cases[:300], tokens=fuzz.constants(c)), "attack"
    if not hit and lengths:
        proof, hit = prove.climb(c, rust, lengths, examples=cases[:20], seconds=PROVE)
        by = "prover"
    if hit:
        data = fuzz.shrink(c, rust, *hit)
        x, y = a.run(data, hit[1]), b.run(data, hit[1])
        return result | {"result": "differs", "found_by": by, "input": data.hex(), "cap": hit[1], "c": shown(x), "rust": shown(y)}
    if proof:
        prove.check(c, rust, proof["proof"])  # raises if the proof does not hold
    return result | {"result": "same", "attack_seconds": attack, "proved_bytes": proof["bytes"] if proof else None}


def shown(outcome: sandbox.Outcome) -> str:
    return "crash" if outcome.trapped else f"{outcome.rc} {outcome.output[:max(0, outcome.rc or 0)].hex()}"


def run(test: Test) -> dict:
    began = time.monotonic()
    result = compare(build_c(test), build_rust(test), test.examples, test.lengths)
    if test.whole and result.get("proved_bytes"):
        result["every_input"] = True
    row = {"package": test.package, "version": PACKAGES[test.package][0], "test": test.what} | result
    print(describe(row), f"({time.monotonic() - began:.0f} s)", flush=True)
    return row


def describe(row: dict) -> str:
    start = f"{row['package']} {row['version']}, {row['test']}: "
    if row["result"] == "differs":
        many = f", {row['examples_that_differ']} of {row['examples']} examples" if row["examples_that_differ"] else ""
        return start + f"DIFFERS on {row['input'] or 'empty input'} (found by {row['found_by']}{many}). C {row['c']}, Rust {row['rust']}"
    proved = "proven for every input" if row.get("every_input") else f"proven up to {row['proved_bytes']} bytes" if row["proved_bytes"] else "no proof"
    return start + f"no difference in {row['attack_seconds']} s of attack, {proved}"


# ---- the tests. The first input bytes choose settings, the rest is data. Both sides leave out the same inputs.

R = random.Random(5)
DATA = tuple([b"", b"a", b"\0", b"\xff", b"hello", b"\0\0\0\0", b"The quick brown fox jumps over the lazy dog", bytes(range(64)), b"\xff" * 33, b"\x80" * 17]
             + [R.randbytes(n) for n in (1, 2, 3, 4, 5, 7, 8, 9, 12, 13, 15, 16, 17, 23, 31, 32, 33, 48, 63, 64, 65, 100, 127, 128, 129, 200, 254, 255, 256, 300)])
SAME_BACK = "return put(out, cap, 0, in, n);"  # packing and unpacking must give the input again


def heatshrink(low: int, high: int) -> Test:
    parts = "".join(plain(f"heatshrink_{f}") for f in ("config.h", "common.h", "decoder.h", "decoder.c"))
    return Test("heatshrink", f"unpack, lookahead of {low} to {high} bits", parts, f"""
    static uint8_t o[2000];
    uint32_t window = 4 + in[0] % 12, ahead = 3 + in[1] % (window - 3);
    if (ahead < {low} || ahead > {high}) return -1;
    heatshrink_decoder *d = heatshrink_decoder_alloc(4096, window, ahead);
    size_t taken = 0, at = 0, got = 0;
    HSD_poll_res r;
    if (n > 2) heatshrink_decoder_sink(d, (uint8_t *)in + 2, n - 2, &taken);
    do {{ r = heatshrink_decoder_poll(d, o + at, sizeof o - at, &got); at += got; }} while (r == HSDR_POLL_MORE && at < sizeof o);
    return at < sizeof o ? put(out, cap, 0, o, at) : -2;""", f"""
    let window = 4 + i[0] % 12;
    let ahead = 3 + i[1] % (window - 3);
    if ahead < {low} || ahead > {high} {{ return -1; }}
    let settings = heatshrink::Config::new(window, ahead).unwrap();
    let mut o = vec![0u8; 2000];
    match heatshrink::decode(&i[2..], &mut o, &settings) {{ Ok(d) if d.len() < 2000 => put(out, 0, d), _ => -2 }}""",
                tuple(bytes([a, b]) + d for a in (3, 7, 11) for b in (0, 5, 8) for d in DATA[:26]), 2, (2, 3, 4, 6))


HEATSHRINK_EXACT = Test("heatshrink", "pack and unpack into a buffer of exactly the right size", "", "if (n > 60) return -1; " + SAME_BACK, """
    if i.len() > 60 { return -1; }
    let settings = heatshrink::Config::default();
    let (mut packed, mut back) = (vec![0u8; 900], vec![0u8; i.len()]);
    let packed = heatshrink::encode(i, &mut packed, &settings).unwrap();
    match heatshrink::decode(packed, &mut back, &settings) { Ok(d) => put(out, 0, d), Err(_) => put(out, 1, &[]) }""", DATA)


def smaz() -> list[Test]:
    pack = Test("smaz", "pack", plain("smaz.c"), """
    static char o[9000];
    return put(out, cap, 0, o, (uint32_t)smaz_compress((char *)in, (int)n, o, sizeof o));""", "    put(out, 0, &smaz::compress(i))",
                DATA + (b"This is a small string", b"http://google.com", b"the end", b"foobar and the", b"zzzz" * 80), 0, (1, 2, 3))
    # The C reads past the end of damaged data. So the package is held against its own promise there: an error, not a crash.
    damaged = Test("smaz", "unpack damaged data without a crash", "", "return put(out, cap, 0, 0, 0);", """
    let _ = smaz::decompress(i);
    put(out, 0, &[])""", (b"\x4d", b"\xfe\x41", b"\xff\x01ab", b"abc"))
    return [pack, damaged]


def xxtea() -> list[Test]:
    c = plain("xxtea.c")
    c = "#define BYTE_ORDER 1234\n#define LITTLE_ENDIAN 1234\n" + c[c.index("#define MX"):]
    key_c = "\n    uint8_t key[16];\n    for (int i = 0; i < 16; i++) key[i] = 0x21 + in[i] % 94;\n    size_t m = 0;"
    key_rust = "\n    let key: String = i[..16].iter().map(|b| (0x21 + b % 94) as char).collect();"
    end = "\n    return r ? put(out, cap, 0, r, m) : put(out, cap, 1, 0, 0);"
    key = bytes(range(16))
    return [Test("xxtea", "encrypt text", c, key_c + "\n    for (uint32_t i = 16; i < n; i++) if (in[i] > 127) return -1;\n    uint8_t *r = xxtea_encrypt(in + 16, n - 16, key, &m);" + end,
                 "    if !i[16..].is_ascii() { return -1; }" + key_rust + "\n    put(out, 0, &xxtea::encrypt(core::str::from_utf8(&i[16..]).unwrap(), &key))",
                 tuple(key + bytes(x & 127 for x in d) for d in DATA[1:]), 17, (17, 20, 24)),
            Test("xxtea", "decrypt any data of 8 bytes or more", c, key_c + "\n    uint8_t *r = xxtea_decrypt(in + 16, n - 16, key, &m);" + end,
                 key_rust + "\n    put(out, 0, &xxtea::decrypt(&i[16..].to_vec(), &key))", (key + bytes.fromhex("60e35ab16cb16b2d"),), 24)]


def punycode() -> list[Test]:
    c = original("rfc3492.txt")
    c = c[c.index("#include <limits.h>"):c.index("/* Wrapper for testing")]
    c = re.sub(r"(?m)^(Costello .*|RFC 3492 .*)$|\f|#include[^\n]*", "", c)
    decode_c = """
    static punycode_uint o[4200];
    punycode_uint m = 4200;
    if (punycode_decode(n, (const char *)in, &m, o, 0) != punycode_success) return put(out, cap, 1, 0, 0);
    for (uint32_t i = 0; i < m; i++) if (o[i] > 0x10ffff || o[i] >> 11 == 27) return put(out, cap, 1, 0, 0);  // no such character
    return put(out, cap, 0, o, 4 * m);"""
    decode_rust = """
    match punycode::decode(core::str::from_utf8(i).unwrap()) {
        Ok(s) => put(out, 0, &s.chars().flat_map(|c| (c as u32).to_le_bytes()).collect::<Vec<u8>>()),
        Err(_) => put(out, 1, &[]),
    }"""
    names = (b"acadmie-franaise-npb1a", b"egbpdaj6bu4bxfgehfvwxn", b"ihqwcrb4cv8a8dqg056pqjye", b"abc-", b"", b"a", b"99999999",
             b"Hello-Another-Way--fc4qua05auwb3674vfr0b", b"zz-zz-zz", b"maana-pta")
    ascii_c = "\n    for (uint32_t i = 0; i < n; i++) if (in[i] & 128) return -1;"
    front_c = "\n    int last = -1;\n    for (uint32_t i = 0; i < n; i++) if (in[i] == '-') last = (int)i;\n    if (!last) return -1;"
    return [Test("punycode", "decode", c, ascii_c + decode_c, "    if !i.is_ascii() { return -1; }" + decode_rust, names, 0, (1, 2, 3)),
            Test("punycode", "decode, last hyphen not in front", c, ascii_c + front_c + decode_c,
                 "    if !i.is_ascii() || i.iter().rposition(|b| *b == b'-') == Some(0) { return -1; }" + decode_rust, names, 0, (1, 2, 3)),
            Test("punycode", "encode", c, """
    static punycode_uint v[120];
    static char o[3000];
    punycode_uint m = 3000, k = n / 3;
    if (n > 300) return -1;
    for (uint32_t i = 0; i < k; i++) { v[i] = number(in + 3 * i, 3) % 0x110000; if (v[i] >> 11 == 27) return -1; }
    if (punycode_encode(k, v, 0, &m, o) != punycode_success) return put(out, cap, 1, 0, 0);
    return put(out, cap, 0, o, m);""", """
    if i.len() > 300 { return -1; }
    let text: Option<String> = i.chunks_exact(3).map(|c| char::from_u32((number(c) % 0x110000) as u32)).collect();
    match text.map(|t| punycode::encode(&t)) { None => -1, Some(Ok(o)) => put(out, 0, o.as_bytes()), Some(Err(_)) => put(out, 1, &[]) }""",
                 (b"", b"a\0\0", b"\xe9\0\0a\0\0", b"D\6\0J\6\0", bytes(range(1, 100)), b"\xff\xff\x10" * 30, b"a\0\0" * 40 + b"\xff\xff\x10"), 0, (3, 6))]


def hashers() -> list[Test]:
    c = plain("lookup3.c")
    c = "#define HASH_LITTLE_ENDIAN 1\n#define HASH_BIG_ENDIAN 0\n" + c[:c.index("#ifdef SELF_TEST")]
    call_c = "\n    uint32_t a = 0, b = 0;\n    hashlittle2(in, n, &a, &b);\n    uint64_t v = a + ((uint64_t)b << 32);\n    return put(out, cap, 0, &v, 8);"
    call_rust = "    put(out, 0, &hashers::jenkins::lookup3(i).to_le_bytes())"
    fnv = """
static uint64_t fnv1a(const uint8_t *p, uint32_t n, uint64_t h, uint64_t prime) { while (n--) h = (h ^ *p++) * prime; return h; }"""
    texts = DATA + tuple(bytes(range(k)) for k in range(1, 40))
    return [Test("hashers", "lookup3", c, call_c, call_rust, texts, 0, (1, 4, 8, 11)),
            Test("hashers", "lookup3, length not a multiple of 12", c, "\n    if (n % 12 == 0) return -1;" + call_c, "    if i.len() % 12 == 0 { return -1; }\n" + call_rust,
                 texts, 1, (1, 4, 8, 11)),
            Test("hashers", "FNV-1a, 32 bits", fnv, "    uint32_t h = (uint32_t)fnv1a(in, n, 0x811c9dc5u, 0x01000193u);\n    return put(out, cap, 0, &h, 4);", """
    let mut h = hashers::fnv::FNV1aHasher32::default();
    std::hash::Hasher::write(&mut h, i);
    put(out, 0, &(std::hash::Hasher::finish(&h) as u32).to_le_bytes())""", texts, 0, (1, 2, 4, 8)),
            Test("hashers", "FNV-1a, 64 bits", fnv, "    uint64_t h = fnv1a(in, n, 0xcbf29ce484222325u, 0x100000001b3u);\n    return put(out, cap, 0, &h, 8);", """
    let mut h = hashers::fnv::FNV1aHasher64::default();
    std::hash::Hasher::write(&mut h, i);
    put(out, 0, &std::hash::Hasher::finish(&h).to_le_bytes())""", texts, 0, (1, 2, 4, 8))]


def stemmer() -> Test:
    """The package follows Porter's paper. His C departs from the paper in two endings, and says how to undo that."""
    c = plain("porter.c")
    c = c[:c.index("static char * s;")]  # after that it only reads files
    for departure, paper in (('case \'l\': if (ends(z, "\\03" "bli")) { r(z, "\\03" "ble"); break; }', 'case \'l\': if (ends(z, "\\04" "abli")) { r(z, "\\04" "able"); break; }'),
                             ('case \'g\': if (ends(z, "\\04" "logi")) { r(z, "\\03" "log"); break; }', "")):
        assert c.count(departure) == 1
        c = c.replace(departure, paper)
    return Test("porter-stemmer", "stems of English words", "#define TRUE 1\n#define FALSE 0\n" + c, """
    static char w[60];
    if (n > 50) return -1;
    for (uint32_t i = 0; i < n; i++) { if (in[i] < 'a' || in[i] > 'z') return -1; w[i] = (char)in[i]; }
    return put(out, cap, 0, w, (uint32_t)stem(create_stemmer(), w, (int)n - 1) + 1);""", """
    if i.len() > 50 || !i.iter().all(|b| b.is_ascii_lowercase()) { return -1; }
    put(out, 0, porter_stemmer::stem(core::str::from_utf8(i).unwrap()).as_bytes())""", tuple(original("porter-words.txt").encode().split()), 1)


def half() -> list[Test]:
    c = plain("halffloat.c")
    c = ("typedef uint16_t npy_uint16;\ntypedef uint32_t npy_uint32;\ntypedef uint64_t npy_uint64;\n#define NPY_HALF_ROUND_TIES_TO_EVEN 1\n"
         "#define npy_set_floatstatus_overflow()\n#define npy_set_floatstatus_underflow()\n" + c[c.index("npy_uint16 npy_floatbits_to_halfbits"):])
    values = (0.0, 1.0, -2.5, 65504.0, 65519.9, 65520.0, 6.1e-5, 5.96e-8, 2.98e-8, 2.99e-8, 1e-9, 1e9, 0.333333, float("inf"), float("nan"))
    small = tuple(struct.pack("<H", x) for x in (0, 1, 0x3c00, 0x7bff, 0x7c00, 0x7e00, 0x8001, 0xfbff, 0x0400))

    def turn(what, n, m, c_call, rust_call, nan, examples):  # every NaN counts as the same
        limit = {2: "0x7c00", 4: "0x7f800000", 8: "0x7ff0000000000000"}[m]
        return Test("half", what, c, f"    uint64_t v = {c_call};\n    if ((v & {2 ** (8 * m - 1) - 1:#x}) > {limit}) v = {nan};\n    return put(out, cap, 0, &v, {m});",
                    f"    let mut v = {rust_call} as u64;\n    if v & {2 ** (8 * m - 1) - 1:#x} > {limit} {{ v = {nan}; }}\n    put(out, 0, &v.to_le_bytes()[..{m}])",
                    examples, n, (n,), True)
    return [turn("f32 to f16", 4, 2, "npy_floatbits_to_halfbits((uint32_t)number(in, 4))", "half::f16::from_f32(f32::from_bits(number(&i[..4]) as u32)).to_bits()",
                 "0x7e00", tuple(struct.pack("<f", v) for v in values)),
            turn("f64 to f16", 8, 2, "npy_doublebits_to_halfbits(number(in, 8))", "half::f16::from_f64(f64::from_bits(number(&i[..8]))).to_bits()",
                 "0x7e00", tuple(struct.pack("<d", v) for v in values)),
            turn("f16 to f32", 2, 4, "npy_halfbits_to_floatbits((uint16_t)number(in, 2))", "half::f16::from_bits(number(&i[..2]) as u16).to_f32().to_bits()",
                 "0x7fc00000", small),
            turn("f16 to f64", 2, 8, "npy_halfbits_to_doublebits((uint16_t)number(in, 2))", "half::f16::from_bits(number(&i[..2]) as u16).to_f64().to_bits()",
                 "0x7ff8000000000000", small)]


def qoi() -> list[Test]:
    c = "#define QOI_IMPLEMENTATION\n#define QOI_NO_STDIO\n" + plain("qoi.h")
    size_c = "\n    uint32_t w = 1 + in[0] % 16, colors = 3 + (in[1] & 1), h = (n - 3) / (w * colors);\n    if (!h || n > 1500) return -1;"
    size_rust = """
    let (w, colors) = (1 + i[0] as usize % 16, 3 + (i[1] & 1) as usize);
    let h = (i.len() - 3) / (w * colors);
    if h == 0 || i.len() > 1500 { return -1; }
    let pixels = &i[3..3 + w * h * colors];"""
    pack_c = "\n    qoi_desc d = { w, h, (unsigned char)colors, 0 };\n    int m = 0;\n    uint8_t *o = qoi_encode(in + 3, &d, &m);\n    if (!o) return put(out, cap, 1, 0, 0);"
    pack_rust = "\n    let o = match qoi::encode_to_vec(pixels, w as u32, h as u32) { Ok(o) => o, Err(_) => return put(out, 1, &[]) };"
    # the format: "A valid encoder must not issue 2 or more consecutive QOI_OP_INDEX chunks to the same index."
    rule_c = """
    uint8_t broken = 0;
    for (int at = 14, last = -1; at < m - 8;) {
        int b = o[at];
        if (b < 64 && b == last) broken = 1;
        last = b;
        at += b == 0xfe ? 4 : b == 0xff ? 5 : b >> 6 == 2 ? 2 : 1;
    }
    return put(out, cap, 0, &broken, 1);"""
    rule_rust = """
    let (mut at, mut last, mut broken) = (14, 255u8, 0u8);
    while at < o.len() - 8 {
        let b = o[at];
        if b < 64 && b == last { broken = 1; }
        last = b;
        at += if b == 0xfe { 4 } else if b == 0xff { 5 } else if b >> 6 == 2 { 2 } else { 1 };
    }
    put(out, 0, &[broken])"""
    images = tuple(bytes([w, a, 0]) + p * 4 for w in (0, 3, 15) for a in (0, 1) for p in (bytes(40), bytes(range(200)), b"\xff\0" * 50, b"\1\2\3\4" * 90))
    return [Test("qoi", "pack, by the format's rule about index chunks", c, size_c + pack_c + rule_c, size_rust + pack_rust + rule_rust, images, 3),
            Test("qoi", "pack and unpack", "", size_c + "\n    return put(out, cap, 0, in + 3, w * h * colors);",
                 size_rust + pack_rust + "\n    match qoi::decode_to_vec(&o) { Ok((_, p)) => put(out, 0, &p), Err(_) => put(out, 1, &[]) }", images, 3),
            Test("qoi", "pack, with the feature \"reference\"", c, size_c + pack_c + "\n    return put(out, cap, 0, o, m);", size_rust + pack_rust + "\n    put(out, 0, &o)",
                 images, 3, (6, 9), features=("reference",))]


def siphash(c_rounds: int, d_rounds: int, size: int) -> Test:
    module, end = ("sip", ".to_le_bytes()") if size == 8 else ("sip128", ".as_bytes()")
    return Test("siphasher", f"SipHash-{c_rounds}-{d_rounds}, {8 * size} bits", f"#define cROUNDS {c_rounds}\n#define dROUNDS {d_rounds}\n" + plain("siphash.c"),
                f"    uint8_t h[16];\n    siphash(in + 16, n - 16, in, h, {size});\n    return put(out, cap, 0, h, {size});",
                f"    let key = i[..16].try_into().unwrap();\n    put(out, 0, &siphasher::{module}::SipHasher{c_rounds}{d_rounds}::new_with_key(&key).hash(&i[16..]){end})",
                tuple(bytes(range(16)) + d for d in DATA), 16, (16, 17, 20, 24))


def murmur(package: str, name: str, size: int, call: str) -> Test:
    c = plain("MurmurHash3.cpp")
    c = re.sub(r"\bFORCE_INLINE\b|\binline\b", "static inline", c[c.index("inline uint32_t rotl32"):].replace("#endif", "", 1))
    return Test(package, f"MurmurHash3_{name}", c, f"""
    static uint8_t data[4096] __attribute__((aligned(16)));
    uint32_t h[4] = {{0}};
    for (uint32_t i = 4; i < n; i++) data[i - 4] = in[i];
    MurmurHash3_{name}(data, (int)n - 4, (uint32_t)number(in, 4), h);
    return put(out, cap, 0, h, {size});""", f"    let (seed, data) = (number(&i[..4]) as u32, &i[4..]);\n    put(out, 0, &{call}.to_le_bytes())",
                tuple(s + d for s in (b"\0\0\0\0", b"\1\2\3\x84") for d in DATA), 4, (4, 8, 12, 16, 20))


def cobs() -> list[Test]:
    c = plain("cobs.h") + plain("cobs.c")
    long = tuple(b"\1" * k for k in (2, 253, 254, 255, 256)) + tuple(b"\xff" + b"a" * k for k in (253, 254, 255, 300))
    return [Test("cobs", "encode", c, "    static uint8_t o[9000];\n    cobs_encode_result r = cobs_encode(o, sizeof o, in, n);\n    return put(out, cap, r.status, o, r.out_len);",
                 "    let mut o = vec![0u8; 9000];\n    let n = cobs::encode(i, &mut o);\n    put(out, 0, &o[..n])", DATA + long, 0, (1, 2, 4, 6)),
            Test("cobs", "decode data without zeros", c, """
    static uint8_t o[9000];
    for (uint32_t i = 0; i < n; i++) if (!in[i]) return -1;
    cobs_decode_result r = cobs_decode(o, sizeof o, in, n);
    return r.status ? put(out, cap, 1, 0, 0) : put(out, cap, 0, o, r.out_len);""", """
    if i.contains(&0) { return -1; }
    let mut o = vec![0u8; 9000];
    match cobs::decode(i, &mut o) { Ok(r) => put(out, 0, &o[..r.frame_size()]), Err(_) => put(out, 1, &[]) }""", DATA[1:] + long, 1, (1, 2, 4, 6))]


def z85() -> list[Test]:
    c = plain("spec_32.c")
    c = "typedef unsigned char byte;\ntypedef unsigned int uint;\n" + c[c.index("static char encoder"):c.index("int main")]
    return [Test("z85", "encode, length a multiple of 4", c, "    if (n % 4) return -1;\n    return put(out, cap, 0, Z85_encode((byte *)in, n), n / 4 * 5);",
                 "    if i.len() % 4 != 0 { return -1; }\n    put(out, 0, z85::encode(i).as_bytes())", tuple(d[:len(d) // 4 * 4] for d in DATA), 0, (4, 8)),
            Test("z85", "decode what an encoder can write", c, """
    static char text[5000];
    if (n % 5) return -1;
    for (uint32_t i = 0; i < n; i += 5) {
        uint64_t v = 0;
        for (int k = 0; k < 5; k++) {
            int digit = -1;
            for (int j = 0; j < 85; j++) if ((uint8_t)encoder[j] == in[i + k]) digit = j;
            if (digit < 0) return -1;
            v = v * 85 + (uint32_t)digit;
        }
        if (v >> 32) return -1;
    }
    for (uint32_t i = 0; i < n; i++) text[i] = (char)in[i];
    text[n] = 0;
    return put(out, cap, 0, Z85_decode(text), n / 5 * 4);""", """
    let digits = b"0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#";
    if i.len() % 5 != 0 { return -1; }
    for block in i.chunks(5) {
        let mut v = 0u64;
        for x in block { match digits.iter().position(|d| d == x) { Some(p) => v = v * 85 + p as u64, None => return -1 } }
        if v >> 32 != 0 { return -1; }
    }
    match z85::decode(i) { Ok(d) => put(out, 0, &d), Err(_) => put(out, 1, &[]) }""",
                 (b"", b"HelloWorld", b"00000", b"%nSc0", b"JTKVSB%%)wK0E.X)V>+}o?pNmC{O&4W4b!Ni{Lh6"), 0, (5, 10))]


def lzf() -> list[Test]:
    c = re.sub(r"(?m)^#\s*pragma[^\n]*", "", plain("lzf_d.c"))
    c = "typedef unsigned char u8;\n#define CHECK_INPUT 1\nstatic int errno;\n#define EINVAL 22\n#define E2BIG 7\n" + re.sub(r"asm\s*\(.*?\);", ";", c, flags=re.S)
    return [Test("lzf", "unpack any data", c, """
    static uint8_t o[2000];
    size_t m = lzf_decompress(in, n, o, sizeof o);
    return m ? put(out, cap, 0, o, m) : put(out, cap, 1, 0, 0);""", """
    match lzf::decompress(i, 2000) { Ok(d) if !d.is_empty() => put(out, 0, &d), _ => put(out, 1, &[]) }""",
                 DATA[1:] + (b"\0a\xe0\x20\0", b"\2abc\x20\2", b"\4hello\xe0\xff\4"), 1, (1, 2, 4, 6)),
            Test("lzf", "pack and unpack", "", SAME_BACK, """
    match lzf::compress(i) {
        Ok(p) => match lzf::decompress(&p, i.len()) { Ok(d) => put(out, 0, &d), Err(_) => put(out, 1, &[]) },
        Err(_) => put(out, 0, i),  // it says that packing does not pay
    }""", DATA, 1)]


def levenshtein() -> Test:
    return Test("levenshtein", "distance of two texts", plain("levenshtein.c"), """
    static char a[300], b[300];
    uint32_t k = in[0] % n;
    if (n > 200) return -1;
    for (uint32_t i = 1; i < n; i++) if (i <= k) a[i - 1] = in[i] & 127; else b[i - 1 - k] = in[i] & 127;
    uint32_t v = (uint32_t)levenshtein_n(a, k, b, n - 1 - k);
    return put(out, cap, 0, &v, 4);""", """
    if i.len() > 200 { return -1; }
    let (text, k) = (ascii(&i[1..]), i[0] as usize % i.len());
    put(out, 0, &(levenshtein::levenshtein(&text[..k], &text[k..]) as u32).to_le_bytes())""",
                tuple(bytes([len(d) // 2 & 255]) + d[:190] for d in DATA) + (b"\6kittensitting",), 1, (1, 2, 4, 6))


def pcg() -> Test:
    c = re.sub(r"static pcg32_random_t pcg32_global[^;]*;", "static pcg32_random_t pcg32_global;", plain("pcg_basic.c"))
    return Test("oorandom", "the first 4 numbers after a seed", "typedef struct { uint64_t state, inc; } pcg32_random_t;\nstatic uint32_t pcg32_random_r(pcg32_random_t *);\n" + c, """
    pcg32_random_t g;
    uint32_t v[4];
    pcg32_srandom_r(&g, number(in, 8), number(in + 8, 8));
    for (int i = 0; i < 4; i++) v[i] = pcg32_random_r(&g);
    return put(out, cap, 0, v, 16);""", """
    let mut g = oorandom::Rand32::new_inc(number(&i[..8]), number(&i[8..16]));
    put(out, 0, &(0..4).flat_map(|_| g.rand_u32().to_le_bytes()).collect::<Vec<u8>>())""", (bytes(16), bytes(range(16)), b"\xff" * 16), 16, (16,), True)


# The function printed in the paper: Lamping and Veach, "A Fast, Minimal Memory, Consistent Hash Algorithm", 2014.
JUMP = """
static int32_t jump(uint64_t key, int32_t buckets) {
    int64_t b = -1, j = 0;
    while (j < buckets) { b = j; key = key * 2862933555777941757ULL + 1; j = (b + 1) * ((double)(1LL << 31) / (double)((key >> 33) + 1)); }
    return (int32_t)b;
}"""
JUMPHASH = Test("jumphash", "bucket for a key", JUMP, """
    uint32_t buckets = (uint32_t)number(in + 8, 4) & 0x7fffffff;
    if (!buckets) return -1;
    int32_t v = jump(number(in, 8), (int32_t)buckets);
    return put(out, cap, 0, &v, 4);""", """
    #[derive(Clone)] struct Same(u64);  // hands the key on as it is
    impl std::hash::Hasher for Same { fn finish(&self) -> u64 { self.0 } fn write(&mut self, b: &[u8]) { self.0 = number(b); } }
    let buckets = number(&i[8..12]) as u32 & 0x7fffffff;
    if buckets == 0 { return -1; }
    put(out, 0, &jumphash::CustomJumpHasher::new(Same(0)).slot(&number(&i[..8]), buckets).to_le_bytes())""",
                (bytes(8) + b"\1\0\0\0", bytes(range(8)) + b"\xe8\3\0\0", b"\xff" * 12, b"\1" * 12), 12)


def metrohash(bits: int) -> Test:
    c = original(f"metrohash{bits}.cpp")
    begin = c.index(f"void MetroHash{bits}::Hash(")
    c = c[begin:c.index("\n}\n", begin) + 3].replace(f"MetroHash{bits}::Hash", "metro")
    c = re.sub(r"(?:reinterpret|static)_cast<([^>]*)>", r"(\1)", c)  # the only C++ in it
    keys = {64: "k0 = 0xD6D018F5, k1 = 0xA2AA033B, k2 = 0x62992FC1, k3 = 0x30BC5B29", 128: "k0 = 0xC83A91E1, k1 = 0x8648DBDB, k2 = 0x7BDEC03B, k3 = 0x2F5870A5"}[bits]
    reads = "".join(f"static uint64_t read_u{b}(const void *p) {{ uint{b}_t v; memcpy(&v, p, {b // 8}); return v; }}\n" for b in (64, 32, 16, 8))
    end = "put(out, 0, &h.finish().to_le_bytes())" if bits == 64 else "let (a, b) = h.finish128();\n    put(out, 0, &[a.to_le_bytes(), b.to_le_bytes()].concat())"
    return Test("metrohash", f"{bits} bits, written in two parts", f"{reads}static uint64_t rotate_right(uint64_t v, unsigned k) {{ return (v >> k) | (v << (64 - k)); }}\nstatic const uint64_t {keys};\n{c}",
                f"    uint8_t h[16];\n    metro(in + 9, n - 9, h, number(in, 8));\n    return put(out, cap, 0, h, {bits // 8});", f"""
    use std::hash::Hasher;
    let (seed, data) = (number(&i[..8]), &i[9..]);
    let (a, b) = data.split_at(if data.is_empty() {{ 0 }} else {{ i[8] as usize % data.len() }});
    let mut h = metrohash::MetroHash{bits}::with_seed(seed);
    h.write(a);
    h.write(b);
    {end}""", tuple(bytes(8) + bytes([a]) + bytes(range(k)) for a in (0, 7, 33) for k in (0, 1, 3, 5, 8, 15, 17, 31, 32, 33, 63, 64, 100, 200)), 9, (9, 10, 12, 17))


def g711(law: str, name: str) -> list[Test]:
    c = plain("g711.c")
    return [Test("audio-codec-algorithms", f"decode {name}", c, f"    short a = in[0], b;\n    {law}_expand(1, &a, &b);\n    return put(out, cap, 0, &b, 2);",
                 f"    put(out, 0, &audio_codec_algorithms::decode_{law}(i[0]).to_le_bytes())", (b"\0", b"\x7f", b"\x80", b"\xff"), 1, (1,), True),
            Test("audio-codec-algorithms", f"encode {name}", c, f"    short a = (short)(uint16_t)number(in, 2), b;\n    {law}_compress(1, &a, &b);\n    uint8_t r = (uint8_t)b;\n    return put(out, cap, 0, &r, 1);",
                 f"    put(out, 0, &[audio_codec_algorithms::encode_{law}(number(&i[..2]) as i16)])", tuple(struct.pack("<h", v) for v in (0, 1, -1, 1000, -1000, 32767, -32768)), 2, (2,), True)]


def tests() -> list[Test]:
    both = "{ let (a, b) = murmurhash3::murmurhash3_x64_128(data, seed as u64); (b as u128) << 64 | a as u128 }"
    return [heatshrink(3, 8), heatshrink(9, 14), HEATSHRINK_EXACT, *smaz(), *xxtea(), *punycode(), *hashers(), stemmer(), *half(), *qoi(),
            *(siphash(c, d, size) for size in (8, 16) for c, d in ((2, 4), (1, 3))),
            murmur("murmur3", "x86_32", 4, "murmur3::murmur3_32_of_slice(data, seed)"), murmur("murmur3", "x86_128", 16, "murmur3::murmur3_x86_128_of_slice(data, seed)"),
            murmur("murmur3", "x64_128", 16, "murmur3::murmur3_x64_128_of_slice(data, seed)"), murmur("murmurhash3", "x86_32", 4, "murmurhash3::murmurhash3_x86_32(data, seed)"),
            murmur("murmurhash3", "x64_128", 16, both), *cobs(), *z85(), *lzf(), levenshtein(), pcg(), JUMPHASH, metrohash(64), metrohash(128), *g711("alaw", "A-law"), *g711("ulaw", "u-law")]


def main() -> None:
    names = [a for a in sys.argv[1:] if not a.startswith("-")]
    if "--fixed" in sys.argv:
        PACKAGES.update(FIXED)
        names = names or list(FIXED)
    if unknown := set(names) - PACKAGES.keys():
        sys.exit(f"no test for {', '.join(sorted(unknown))}. There are: {', '.join(PACKAGES)}")
    chosen = [t for t in tests() if not names or t.package in names]
    prove.binary()
    for wanted in sorted({(t.package, t.features) for t in chosen}):
        library(*wanted)
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(run, chosen))
    differ = {r["package"] for r in rows if r["result"] == "differs"}
    print(f"\n{len(rows)} tests of {len({r['package'] for r in rows})} packages, {len(differ)} with a difference: {', '.join(sorted(differ)) or 'none'}")
    if "--write" in sys.argv and "--fixed" not in sys.argv:
        kept = [r for r in json.loads(RESULTS.read_text()) if r["package"] not in names] if names and RESULTS.is_file() else []
        order = {(t.package, t.what): k for k, t in enumerate(tests())}
        rows = sorted(kept + rows, key=lambda r: order.get((r["package"], r["test"]), len(order)))
        RESULTS.write_text("[\n" + ",\n".join(json.dumps(r) for r in rows) + "\n]\n")


if __name__ == "__main__":
    main()
