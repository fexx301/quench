"""Regenerate or check the offline DNS crate against the original testnet jobs."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, job, sandbox

CRATE = ROOT / "migrations/quench-dns"
JOBS = ("dn_comp-q2", "dns_parse", "ns_parse")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def v5_cases(salt):
    """Generate a native regression set from a V5 or V5.1 bond block."""
    from quench import dns_batch
    lines = []
    for name, (c, rust, examples) in zip(JOBS, dns_batch.material(), strict=True):
        tests = job.hidden_tests(c, examples, salt)
        c_run = sandbox.Runner(build.compile_c(c))
        r_run = sandbox.Runner(build.compile_rust(rust))
        for data, cap in tests:
            reference = c_run.run(data, cap)
            if reference.trapped or reference.observable() != r_run.run(data, cap).observable():
                raise ValueError(f"{name}: V5 replay failed")
            expected = reference.output.hex() or "-"
            lines.append(f"{name.split('-')[0]}\t{data.hex()}\t{cap}\t{reference.rc}\t{expected}\n")
    if len(lines) != 1200:
        raise ValueError("incomplete V5 corpus")
    return "".join(lines).encode()


def artifacts():
    manifest, cases = [], []
    for name in JOBS:
        module = name.split("-")[0]
        path = ROOT / "docs/jobs" / (name + ".json")
        raw = path.read_bytes()
        rec = json.loads(raw)
        if not rec["closed"] or rec["audited"]["survivors"] != ["1"]:
            raise ValueError(f"{name}: unexpected outcome")
        failed = [name for name, ok, _ in job.check(rec) if not ok]
        if failed:
            raise ValueError(f"{name}: failed certificate checks {failed}")
        rust = rec["translations"]["1"]
        source = ROOT / "examples/jobs" / module / "job.c"
        if source.read_bytes() != rec["c_src"].encode() or sha(rust.encode()) != rec["bonds"]["1"]["rust_sha256"]:
            raise ValueError(f"{name}: source or bond mismatch")
        if not rust.startswith("#![no_std]\n"):
            raise ValueError("missing crate attribute")
        # no_std belongs to the crate root. Keep the remaining source byte for byte.
        yield f"src/{module}.rs", rust.removeprefix("#![no_std]\n").encode()
        samples = [(bytes.fromhex(h), c) for h, c in rec["examples"]]
        tests = job.hidden_tests(rec["c_src"], samples, rec["salt"]["hash"])
        runner = sandbox.Runner(build.compile_c(rec["c_src"]))
        candidate = sandbox.Runner(build.compile_rust(rust))
        fuel_c = fuel_rust = 0
        for data, cap in tests:
            out = runner.run(data, cap)
            if out.trapped:
                raise ValueError(f"{name}: reference trapped, cannot assign expected output")
            actual = candidate.run(data, cap)
            if actual.observable() != out.observable():
                raise ValueError(f"{name}: archived Rust and C disagree")
            fuel_c += out.fuel
            fuel_rust += actual.fuel
            expected = out.output.hex() or "-"
            cases.append(f"{module}\t{data.hex()}\t{cap}\t{out.rc}\t{expected}\n")
        print(f"{name} | {len(tests)} cases | Wasmtime fuel C {fuel_c:,} Rust {fuel_rust:,}")
        manifest.append(dict(module=module, certificate=str(path.relative_to(ROOT)),
                             certificate_sha256=sha(raw), escrow=rec["escrow"], job=rec["job"],
                             uid=1, rust_sha256=sha(rust.encode()), source=str(source.relative_to(ROOT)),
                             source_sha256=sha(source.read_bytes()), cases=len(tests)))
    from quench import v5_cert
    for version in ("v5", "v51"):
        batch = json.loads((ROOT / f"docs/jobs/dns_batch_{version}.json").read_text())
        v5_cert.offline(batch)
        yield f"tests/{version}.tsv", v5_cases(batch["salt"])
    yield "tests/cases.tsv", "".join(cases).encode()
    yield "provenance.json", (json.dumps(manifest, indent=2) + "\n").encode()


def bundle(destination):
    sources = ["Cargo.toml", "Cargo.lock", "LICENSE", "MUSL-COPYRIGHT", "README.md",
               "provenance.json", "tests/cases.tsv", "tests/v5.tsv", "tests/v51.tsv", "examples/inspect.rs",
               "src/lib.rs", "src/tests.rs", "src/dn_comp.rs", "src/ns_parse.rs", "src/dns_parse.rs"]
    paths = [CRATE / name for name in sources]
    for version in ("v5", "v51"):
        paths.extend([ROOT / f"docs/jobs/dns_batch_{version}.json", ROOT / f"docs/{version}-testnet.json"])
    for row in json.loads((CRATE / "provenance.json").read_text()):
        paths.extend([ROOT / row["source"], ROOT / row["certificate"]])
    # Include only the package and its public evidence. No build outputs or machine metadata.
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w") as archive:
        for path in paths:
            rel = path.relative_to(CRATE) if path.is_relative_to(CRATE) else path.relative_to(ROOT)
            info = zipfile.ZipInfo("quench-dns/" + rel.as_posix())
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    print(destination, sha(destination.read_bytes()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="replace the generated crate files")
    parser.add_argument("--bundle", type=Path, help="write the crate and five public certificates as a ZIP")
    args = parser.parse_args()
    outputs = list(artifacts())
    for name, data in outputs:
        path = CRATE / name
        if args.write:
            path.write_bytes(data)
        if not path.exists() or path.read_bytes() != data:
            raise SystemExit(f"{name} differs from the archived job")
        print(name, sha(data))
    if args.bundle:
        bundle(args.bundle)


if __name__ == "__main__":
    main()
