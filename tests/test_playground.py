import hashlib
import json
import subprocess
import shutil
from pathlib import Path

import pytest

from scripts.build_playground import HASHES, NAMES, ROOT, hashed, pack


@pytest.mark.parametrize("name", NAMES)
def test_playground_build_matches_record(name):
    fixture = json.loads((ROOT / "dashboard/play" / f"{name}.json").read_text())
    raw = (ROOT / "docs/jobs" / f"{name}.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == fixture["digest"]
    assert json.loads(raw) == fixture["record"]
    regenerated = pack(name)
    assert regenerated["tests"] == fixture["tests"]
    # rustc embeds build-specific metadata. Test actual behavior in the browser worker below.


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for WebAssembly checks")
def test_browser_wasm_cases():
    subprocess.run(["node", str(ROOT / "scripts/test_playground.cjs")], check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for WebAssembly checks")
def test_the_browser_accepts_the_proofs_of_the_hashes_and_nothing_damaged():
    for name in HASHES:
        assert json.loads((ROOT / "dashboard/play" / f"{name}.json").read_text())["sources"] == hashed(name)["sources"]
    subprocess.run(["node", str(ROOT / "scripts/test_wallet_proof.cjs")], check=True, timeout=60)
