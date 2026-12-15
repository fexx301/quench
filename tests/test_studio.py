import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_studio_economics():
    root = Path(__file__).resolve().parents[1]
    subprocess.run(["node", str(root / "scripts/test_economics.cjs")], check=True)
