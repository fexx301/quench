"""Signed JSON over HTTP between validator and miners.

The bittensor SDK (v11) ships no axon/dendrite layer, so Quench uses its own: endpoints are
published on chain with `serve_axon`, and every request and response body is signed with the
sender's hotkey (sr25519). Receivers check the signature, the hotkey's registration, and freshness.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

MAX_SKEW_S = 120
MAX_BODY = 2_000_000
REQUEST_TIMEOUT_S = 30
MAX_CONCURRENT_REQUESTS = 64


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
    try:
        kp = keypair_cls(ss58_address=hk)
        sig_bytes = bytes.fromhex(sig)
    except Exception as e:
        raise ValueError(f"malformed credentials: {e}") from None
    if not kp.verify(_msg(body, ts, path), sig_bytes):
        raise ValueError("bad signature")
    return hk


def response_context(path: str, caller: str, body: bytes) -> str:
    return f"response/v2/{caller}/{hashlib.sha256(body).hexdigest()}{path}"


def call(url: str, path: str, payload: dict, keypair, expect_hotkey: str | None, timeout: float = 60,
         *, transcript: dict | None = None, max_body: int = MAX_BODY) -> dict:
    """POST a signed request; verify the signed response came from `expect_hotkey`."""
    body = json.dumps({"nonce": secrets.token_hex(32), "payload": payload}).encode()
    signed = sign_headers(keypair, body, path)
    req = urllib.request.Request(url + path, data=body, method="POST",
                                 headers={"Content-Type": "application/json", **signed})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(max_body + 1)
        if len(data) > max_body:
            raise ValueError("response too large")
        signer = verify(r.headers, data, response_context(path, keypair.ss58_address, body), type(keypair))
    if expect_hotkey and signer != expect_hotkey:
        raise ValueError(f"response signed by {signer}, expected {expect_hotkey}")
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise ValueError("response JSON must be an object")
    if transcript is not None:
        transcript.update(path=path, request=body.decode(), request_headers=signed, response=data.decode(),
                          response_headers={k: r.headers[k] for k in signed})
    return parsed


class _HardenedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(port: int, keypair, routes: dict[str, Callable[[str, dict], dict]],
          allowed: Callable[[str], bool], host: str = "0.0.0.0") -> ThreadingHTTPServer:
    """Serve signed routes with socket timeouts, strict Content-Length bounds, and concurrency capping."""
    kp_cls = type(keypair)
    sem = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)

    class H(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.request.settimeout(REQUEST_TIMEOUT_S)

        def log_message(self, *a):
            pass

        def do_POST(self):
            if not sem.acquire(blocking=False):
                self.send_error(503, "server busy")
                return
            try:
                if self.path not in routes:
                    self.send_error(404)
                    return
                try:
                    n = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self.send_error(400, "invalid Content-Length")
                    return
                if n < 0:
                    self.send_error(400, "negative Content-Length")
                    return
                if n > MAX_BODY:
                    self.send_error(413, "body too large")
                    return
                body = self.rfile.read(n)
                if len(body) != n:
                    self.send_error(400, "truncated body")
                    return
                try:
                    caller = verify(self.headers, body, self.path, kp_cls)
                    if not allowed(caller):
                        raise PermissionError(caller)
                    envelope = json.loads(body)
                    if not isinstance(envelope, dict) or not isinstance(envelope.get("nonce"), str) or len(envelope["nonce"]) != 64:
                        raise ValueError("expected v2 request nonce")
                    payload = envelope.get("payload")
                    if not isinstance(payload, dict):
                        raise ValueError("request body must be a JSON object")
                    out = json.dumps(routes[self.path](caller, payload)).encode()
                except PermissionError:
                    self.send_error(403)
                    return
                except ValueError as e:
                    self.send_error(401, str(e))
                    return
                except Exception:  # the caller gets a bare 500; the trace goes to this process's log
                    print(f"{time.strftime('%H:%M:%S')} {self.path}: internal error\n{traceback.format_exc()}", flush=True)
                    self.send_error(500, "internal error")
                    return
                self.send_response(200)
                for k, v in {"Content-Type": "application/json", **sign_headers(keypair, out, response_context(self.path, caller, body))}.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            finally:
                sem.release()

    return _HardenedHTTPServer((host, port), H)


def commitment(payload: str, hotkey: str, task_id: str) -> str:
    """Hash a miner commits to before revealing `payload` for `task_id`."""
    return hashlib.sha256(f"{task_id}|{hotkey}|{payload}".encode()).hexdigest()
