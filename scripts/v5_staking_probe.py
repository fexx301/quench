"""Compare an isolated V5 candidate with the deployed source. Never contacts a live chain."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
ORIGINAL = "try STAKING.addStake(stakeHotkey, amount / 1e9, netuid)"
CANDIDATE = "try STAKING.addStake{gas: 200_000}(stakeHotkey, amount / 1e9, netuid)"


def compare():
    with tempfile.TemporaryDirectory(prefix="quench-bounded-") as tmp:
        root = Path(tmp)
        for name in ("src", "test", "lib"):
            shutil.copytree(CONTRACTS / name, root / name, ignore=shutil.ignore_patterns(".git"))
        shutil.copy2(CONTRACTS / "foundry.toml", root)
        shutil.copy2(CONTRACTS / "experiments/BoundedStake.t.sol", root / "test")
        path = root / "src/QuenchEscrowV5.sol"
        original = path.read_text()
        if original.count(ORIGINAL) != 1:
            raise ValueError("unexpected V5 staking implementation")
        for bounded in (False, True):
            if bounded:
                path.write_text(original.replace(ORIGINAL, CANDIDATE))
            print("Staking call gas cap:", "200,000" if bounded else "none", flush=True)
            subprocess.run(
                ["forge", "test", "--offline", "--match-contract", "BoundedStakeTest"],
                cwd=root,
                env=dict(os.environ, QUENCH_BOUNDED_STAKE=str(bounded).lower()),
                check=True,
            )


if __name__ == "__main__":
    compare()
