import hashlib
import json
from zipfile import ZipFile

from scripts.dns_migration import ROOT, CRATE


def test_studio_zip_contains_current_crate_and_public_evidence():
    with ZipFile(ROOT / "dashboard/quench-dns.zip") as bundle:
        prefix = "quench-dns/"
        included = set()
        for path in CRATE.rglob("*"):
            rel = path.relative_to(CRATE)
            if rel.parts[0] == "target" or not path.is_file() or path.name.startswith("."):
                continue
            key = prefix + rel.as_posix()
            assert bundle.read(key) == path.read_bytes()
            included.add(key)
        records = json.loads(bundle.read(prefix + "provenance.json"))
        assert len(records) == 3
        for row in records:
            for field in ("source", "certificate"):
                key = prefix + row[field]
                included.add(key)
                data = bundle.read(key)
                assert data == (ROOT / row[field]).read_bytes()
                assert hashlib.sha256(data).hexdigest() == row[field + "_sha256"]
            src = bundle.read(prefix + "src/" + row["module"] + ".rs")
            assert hashlib.sha256(b"#![no_std]\n" + src).hexdigest() == row["rust_sha256"]
        for filename in ("docs/jobs/dns_batch_v5.json", "docs/v5-testnet.json", "docs/jobs/dns_batch_v51.json", "docs/v51-testnet.json"):
            assert bundle.read(prefix + filename) == (ROOT / filename).read_bytes()
            included.add(prefix + filename)
        assert sorted(included) == sorted(bundle.namelist())
