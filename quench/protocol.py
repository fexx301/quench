"""Signed JSON over HTTP between validator and miners.

The bittensor SDK (v11) ships no axon/dendrite layer, so Quench uses its own: endpoints are
published on chain with `serve_axon`, and every request and response body is signed with the
sender's hotkey (sr25519). Receivers check the signature, the hotkey's registration, and freshness.
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

MAX_SKEW_S = 120
MAX_BODY = 2_000_000


def _msg(body: bytes, ts: str, path: str) -> bytes:
    return f"quench|{path}|{ts}|".encode() + hashlib.sha256(body).digest()


def sign_headers(keypair, body: bytes, path: str) -> dict[str, str]:
    ts = str(int(time.time()))
    return {"X-Hotkey": keypair.ss58_address, "X-Ts": ts, "X-Sig": keypair.sign(_msg(body, ts, path)).hex()}


def verify(headers, body: bytes, path: str, keypair_cls) -> str:
    """Return the signer's hotkey, or raise ValueError."""
    hk, ts, sig = headers.get("X-Hotkey"), headers.get("X-Ts"), headers.get("X-Sig")
    if not (hk and ts and sig):
        raise ValueError("unsigned")
    if abs(time.time() - int(ts)) > MAX_SKEW_S:
        raise ValueError("stale")
    if not keypair_cls(ss58_address=hk).verify(_msg(body, ts, path), bytes.fromhex(sig)):
        raise ValueError("bad signature")
    return hk


def call(url: str, path: str, payload: dict, keypair, expect_hotkey: str | None, timeout: float = 60) -> dict:
    """POST a signed request; verify the signed response came from `expect_hotkey`."""
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url + path, data=body, method="POST",
                                 headers={"Content-Type": "application/json", **sign_headers(keypair, body, path)})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_BODY + 1)
        if len(data) > MAX_BODY:
            raise ValueError("response too large")
        signer = verify(r.headers, data, path, type(keypair))
    if expect_hotkey and signer != expect_hotkey:
        raise ValueError(f"response signed by {signer}, expected {expect_hotkey}")
    return json.loads(data)


def serve(port: int, keypair, routes: dict[str, Callable[[str, dict], dict]],
          allowed: Callable[[str], bool], host: str = "0.0.0.0") -> ThreadingHTTPServer:
    """Serve signed routes. `allowed(hotkey)` decides who may call (e.g. validators on the subnet)."""
    kp_cls = type(keypair)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            if n > MAX_BODY or self.path not in routes:
                self.send_error(413 if n > MAX_BODY else 404)
                return
            body = self.rfile.read(n)
            try:
                caller = verify(self.headers, body, self.path, kp_cls)
                if not allowed(caller):
                    raise PermissionError(caller)
                out = json.dumps(routes[self.path](caller, json.loads(body))).encode()
            except PermissionError:
                self.send_error(403)
                return
            except ValueError as e:
                self.send_error(401, str(e))
                return
            self.send_response(200)
            for k, v in {"Content-Type": "application/json", **sign_headers(keypair, out, self.path)}.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    return ThreadingHTTPServer((host, port), H)


def commitment(payload: str, hotkey: str, task_id: str) -> str:
    """Hash a miner commits to before revealing `payload` for `task_id`."""
    return hashlib.sha256(f"{task_id}|{hotkey}|{payload}".encode()).hexdigest()
