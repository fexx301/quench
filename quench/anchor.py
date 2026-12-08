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
    out = subprocess.check_output(["cast", "send", k["address"], "0x" + digest, "--rpc-url", RPC, "--private-key",
                                   k["private_key"], "--legacy", "--json"], text=True, timeout=120,
                                  stderr=subprocess.DEVNULL)
    return json.loads(out)["transactionHash"]


def anchored_digest(tx: str) -> str:
    """The digest a transaction carries, read back from the chain."""
    out = subprocess.check_output(["cast", "tx", tx, "input", "--rpc-url", RPC], text=True, timeout=60,
                                  stderr=subprocess.DEVNULL).strip()
    return out.removeprefix("0x")
