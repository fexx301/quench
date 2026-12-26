"""Produce fixed browser fixtures, and the proof checker for the browser. The public HTTP service never compiles user input."""
import base64
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, job, judge

NAMES = ("dns_parse", "ns_parse", "dn_comp-q2", "fnmatch-v3", "redis_crc16")
HASHES = ("blake2b", "sha256", "keccak")


def hashed(name):
    """A function with a fixed input size: its proof covers every input there is."""
    c, rust = ((ROOT / "examples/trezor" / name / f).read_text() for f in ("job.c", "job.rs"))
    return {"sources": [c, rust], "modules": [base64.b64encode(m).decode() for m in (build.compile_c(c), build.compile_rust(rust))]}


def pack(name):
    raw = (ROOT / "docs/jobs" / (name + ".json")).read_bytes()
    rec = json.loads(raw)
    checks = job.check(rec)
    if not all(ok for _, ok, _ in checks):
        raise ValueError(checks)
    tests = job.hidden_tests(rec["c_src"], [(bytes.fromhex(h), c) for h, c in rec["examples"]], rec["salt"]["hash"])
    modules = [build.compile_c(rec["c_src"])] + [build.compile_rust(rec["translations"][uid]) for uid in ("1", "4")]
    kill = rec["bonds"]["4"]["killed"]
    for i in (1, 2):
        code = judge.check_witness(modules[0], modules[i], bytes.fromhex(kill["hex"]), kill["cap"]).code
        expected = judge.NO_DIVERGENCE if i == 1 else judge.SEMANTIC_DIVERGENCE_CAUGHT
        if code != expected:
            raise ValueError(name)
    return {"record": rec, "digest": hashlib.sha256(raw).hexdigest(),
            "tests": [[d.hex(), cap] for d, cap in tests],
            "modules": [base64.b64encode(m).decode() for m in modules]}


def checker():
    """The same Rust checker that validators run, as WebAssembly."""
    subprocess.run(["cargo", "build", "--release", "--offline", "--lib", "--target", "wasm32-unknown-unknown",
                    "--manifest-path", str(ROOT / "prover/Cargo.toml")], check=True)
    out = ROOT / "dashboard/play/prover.wasm"
    shutil.copyfile(ROOT / "prover/target/wasm32-unknown-unknown/release/quench_prove.wasm", out)
    print("prover.wasm", out.stat().st_size)


if __name__ == "__main__":
    checker()
    for name in HASHES:
        (ROOT / "dashboard/play" / (name + ".json")).write_text(json.dumps(hashed(name), separators=(",", ":")) + "\n")
    for name in NAMES:
        path = ROOT / "dashboard/play" / (name + ".json")
        path.write_text(json.dumps(pack(name), separators=(",", ":")) + "\n")
        print(name, path.stat().st_size)
