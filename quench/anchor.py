"""Anchor round-log digests on the Bittensor EVM testnet: the validator's EVM key sends itself a
zero-value transaction whose calldata is the 32-byte record digest, so nobody (the validator
included) can rewrite a logged round later without the chain disagreeing.

shortcut: one tx per round from a local test key via Foundry's `cast`; a mainnet validator would
batch digests into a Merkle root or use the commitments pallet.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

RPC = "https://test.chain.opentensor.ai"
EXPLORER = "https://evm-testscan.dev.opentensor.ai/tx/"
KEYS = Path.home() / ".bittensor/quench-evm/keys.json"


def anchor(digest: str, role: str = "validator") -> str:
    k = json.loads(KEYS.read_text())[role]
    # never raise the command itself: it holds the key, and errors land in the validator log
    # shortcut: the key is still in argv (visible to local `ps`); a keystore + --password-file would hide it
    try:
        r = subprocess.run(["cast", "send", k["address"], "0x" + digest, "--rpc-url", RPC, "--private-key",
                            k["private_key"], "--legacy", "--json"], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise RuntimeError("cast send timed out after 120 s") from None
    if r.returncode:
        raise RuntimeError(f"cast send exited {r.returncode}: {r.stderr.strip().splitlines()[-1:] or ''}")
    return json.loads(r.stdout)["transactionHash"]


def anchored_digest(tx: str) -> str:
    """The digest a transaction carries, read back from the chain."""
    out = subprocess.check_output(["cast", "tx", tx, "input", "--rpc-url", RPC], text=True, timeout=60,
                                  stderr=subprocess.DEVNULL).strip()
    return out.removeprefix("0x")
