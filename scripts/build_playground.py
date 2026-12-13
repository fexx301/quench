"""Produce fixed browser fixtures. The public HTTP service never compiles user input."""
import base64
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, job, judge

NAMES = ("dns_parse", "ns_parse", "dn_comp-q2", "fnmatch-v3")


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


if __name__ == "__main__":
    for name in NAMES:
        path = ROOT / "dashboard/play" / (name + ".json")
        path.write_text(json.dumps(pack(name), separators=(",", ":")) + "\n")
        print(name, path.stat().st_size)
