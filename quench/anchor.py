"""Anchor round-log digests on the Bittensor EVM via direct JSON-RPC (no private key in argv,
no `cast` subprocess required). Verifies tx receipt status == 1 and optionally sender address."""
from __future__ import annotations

import json
import os
import random
import time
import urllib.request
from urllib.error import HTTPError
from pathlib import Path

RPC = os.environ.get("QUENCH_EVM_RPC", "https://test.chain.opentensor.ai")
EXPLORER = os.environ.get("QUENCH_EVM_EXPLORER", "https://evm-testscan.dev.opentensor.ai/tx/")
KEYS = Path.home() / ".bittensor/quench-evm/keys.json"


def _rpc(method: str, params: list, rpc_url: str | None = None, timeout: float = 30):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(rpc_url or RPC, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    for wait in (1, 2, 4, 8, None):  # the public endpoint refuses who asks too often. Nothing was done with a refused request
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                res = json.loads(r.read())
            break
        except HTTPError as e:
            if e.code != 429 or wait is None:
                raise
            time.sleep(wait * random.uniform(1, 1.5))
    if "error" in res and res["error"]:
        raise RuntimeError(f"RPC {method} error: {res['error']}")
    return res.get("result")


def anchor(digest: str, role: str = "validator", rpc_url: str | None = None) -> str:
    """Sign and broadcast a self-tx carrying `digest` as calldata using `eth_account` (in-process,
    so the private key never appears in process `argv`)."""
    from eth_account import Account
    k = json.loads(KEYS.read_text())[role]
    acct = Account.from_key(k["private_key"])
    addr = acct.address
    nonce = int(_rpc("eth_getTransactionCount", [addr, "pending"], rpc_url), 16)
    gas_price = int(_rpc("eth_gasPrice", [], rpc_url), 16)
    chain_id = int(_rpc("eth_chainId", [], rpc_url), 16)
    tx = {
        "to": addr,
        "value": 0,
        "data": "0x" + digest.removeprefix("0x"),
        "nonce": nonce,
        "gas": 30_000,
        "gasPrice": gas_price,
        "chainId": chain_id,
    }
    signed = acct.sign_transaction(tx)
    raw = signed.raw_transaction.hex()
    if not raw.startswith("0x"):
        raw = "0x" + raw
    tx_hash = _rpc("eth_sendRawTransaction", [raw], rpc_url, timeout=60)
    # Wait up to 90s for receipt confirmation
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        rec = _rpc("eth_getTransactionReceipt", [tx_hash], rpc_url, timeout=30)
        if rec is not None:
            if rec.get("status") != "0x1":
                raise RuntimeError(f"anchor tx {tx_hash} reverted (status={rec.get('status')})")
            return tx_hash
        time.sleep(3)
    return tx_hash


def read_transaction(tx: str, *, receipt: bool = False, rpc_url: str | None = None):
    """Back off on rate-limited public reads. Never retry a send here."""
    method = "eth_getTransactionReceipt" if receipt else "eth_getTransactionByHash"
    for attempt in range(4):
        try:
            return _rpc(method, [tx], rpc_url, timeout=30)
        except HTTPError as exc:
            if exc.code != 429 or attempt == 3:
                raise
            time.sleep(2 ** attempt)


def verify_anchor(tx: str, expected_from: str | None = None, rpc_url: str | None = None) -> tuple[str, str | None, bool]:
    """Read an anchor tx and its receipt from EVM RPC.
    Returns (digest_hex, sender_address, valid) where `valid` requires receipt status == 0x1
    and (when `expected_from` is given) matching sender address."""
    tx_obj = read_transaction(tx, rpc_url=rpc_url)
    if not tx_obj:
        return "", None, False
    rec = read_transaction(tx, receipt=True, rpc_url=rpc_url)
    if not rec or rec.get("status") != "0x1":
        return "", tx_obj.get("from"), False
    sender = tx_obj.get("from")
    if expected_from and (not sender or sender.lower() != expected_from.lower()):
        return "", sender, False
    digest = (tx_obj.get("input") or "").removeprefix("0x")
    return digest, sender, bool(digest)


def anchored_digest(tx: str, expected_from: str | None = None, rpc_url: str | None = None) -> str:
    """The digest carried by a confirmed (status=0x1) anchor transaction, or '' if invalid/reverted."""
    digest, _, ok = verify_anchor(tx, expected_from=expected_from, rpc_url=rpc_url)
    return digest if ok else ""
