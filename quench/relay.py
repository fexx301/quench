"""Mining without a public address or an open port.

The miner asks a relay for work. Validators call the relay as if it were the miner, and name the miner in a header. Requests and answers stay
signed from end to end, so whoever runs a relay can read what passes through it and hold it up, but not change it.
"""
from __future__ import annotations

import contextlib
import queue
import secrets
import threading
import time
from typing import Callable

from . import protocol, prove

HOLD_S = 25        # how long a miner's question waits for work
AWAY_S = 60        # a miner that has asked for nothing and answered nothing for so long is away
ANSWER_S = 900     # the longest that a request waits for its answer
WAITING = 8        # requests that may wait for one miner, and questions that it may have open
SLOTS = 200        # connections at once
LARGEST = 2 * prove.MAX_PROOF_BYTES + 1_000_000  # a proof is the largest answer
SIGNED = "Content-Type", "X-Hotkey", "X-Ts", "X-Sig"


class Relay:
    def __init__(self, validators: Callable[[str], bool], keypair_cls):
        self.validators, self.keypair_cls = validators, keypair_cls
        self.work: dict[str, queue.Queue] = {}              # for each miner
        self.seen: dict[str, float] = {}
        self.asking: dict[str, int] = {}
        self.open: dict[str, tuple[str, queue.Queue]] = {}  # the miner that has to answer, and where the answer goes
        self.lock = threading.Lock()

    def _here(self, miner: str) -> queue.Queue:
        with self.lock:
            self.seen[miner] = time.monotonic()
            return self.work.setdefault(miner, queue.Queue(WAITING))

    def next(self, miner: str, _: dict) -> dict:
        """The next request for this miner, or {} if none comes."""
        work, until = self._here(miner), time.monotonic() + HOLD_S
        with self.lock:
            if self.asking.get(miner, 0) >= WAITING:
                raise ValueError("too many questions at once")
            self.asking[miner] = self.asking.get(miner, 0) + 1
        try:
            while (left := until - time.monotonic()) > 0:
                job = work.get(timeout=left)
                if job["id"] in self.open:  # otherwise the validator has left already
                    return job
        except queue.Empty:
            pass
        finally:
            self._here(miner)
            with self.lock:
                self.asking[miner] -= 1
        return {}

    def answer(self, miner: str, payload: dict) -> dict:
        self._here(miner)
        who, reply = self.open.get(str(payload.get("id")), (None, None))
        if who != miner:
            raise ValueError("no such request")
        with contextlib.suppress(queue.Full):  # it has answered already
            reply.put_nowait(payload)
        return {}

    def forward(self, miner: str, path: str, headers, body: bytes, gone: Callable[[], bool]) -> tuple[int, dict, bytes]:
        """A validator's request for `miner`, and that miner's answer."""
        try:
            if not self.validators(protocol.verify(headers, body, path, self.keypair_cls)):
                return 403, {}, b""
        except ValueError:
            return 401, {}, b""
        job, reply = secrets.token_hex(16), queue.Queue(1)
        with self.lock:
            busy = any(who == miner for who, _ in self.open.values())
            if miner not in self.work or not busy and time.monotonic() - self.seen[miner] > AWAY_S:
                return 503, {}, b""
            self.open[job] = miner, reply
        try:
            self.work[miner].put_nowait({"id": job, "path": path, "headers": {k: headers[k] for k in SIGNED if headers.get(k)}, "body": body.decode()})
            until = time.monotonic() + ANSWER_S
            while time.monotonic() < until and not gone():
                try:
                    got = reply.get(timeout=1)
                except queue.Empty:
                    continue
                return int(got["status"]), {k: str(got["headers"][k]) for k in SIGNED if k in got["headers"]}, got["body"].encode()
            return 504, {}, b""
        except queue.Full:
            return 503, {}, b""
        except (KeyError, TypeError, ValueError, AttributeError):  # not an answer
            return 502, {}, b""
        finally:
            with self.lock:
                self.open.pop(job, None)


def serve(port: int, keypair, miners: Callable[[str], bool], validators: Callable[[str], bool], host: str = "0.0.0.0"):
    """A relay for everybody that `miners` admits. Its key only signs what it says itself."""
    r = Relay(validators, type(keypair))
    return protocol.serve(port, keypair, {"/relay/next": r.next, "/relay/answer": r.answer}, miners, host, forward=r.forward, slots=SLOTS, largest=LARGEST)


def _here(server, path: str) -> str:
    """The address of a path on this machine, whatever the relay calls a path: "@example.org/x" must not lead away from here."""
    return f"http://127.0.0.1:{server.server_address[1]}/{path.lstrip('/')}"


def attach(relay: str, keypair, routes: dict, allowed: Callable[[str], bool], threads: int = 4, log=print) -> None:
    """Answer what the relay holds for this miner, for ever. An ordinary server on this machine does the work, so nothing is checked differently."""
    local = protocol.serve(0, keypair, routes, allowed, host="127.0.0.1")
    threading.Thread(target=local.serve_forever, daemon=True).start()
    told = [None]

    def say(what):
        if what != told[0]:
            told[0] = what
            log(what)

    def loop():
        while True:
            try:
                job = protocol.call(relay, "/relay/next", {}, keypair, None, timeout=HOLD_S + 15, max_body=3 * protocol.MAX_BODY)
                say(f"connected to the relay at {relay}")
                if not job:
                    continue
                try:
                    headers, body = protocol._post(_here(local, job["path"]), job["body"].encode(), job["headers"], ANSWER_S, LARGEST)
                    got = {"status": 200, "headers": {k: headers[k] for k in SIGNED if headers.get(k)}, "body": body.decode()}
                except (ValueError, TimeoutError) as e:
                    log(f"{job['path']}: {e}")
                    got = {"status": 502, "headers": {}, "body": ""}
                protocol.call(relay, "/relay/answer", {"id": job["id"], **got}, keypair, None, timeout=120)
            except Exception as e:  # the relay restarts, or the line is down
                say(f"no relay at {relay}, trying again: {type(e).__name__} {e}. 403: this hotkey is not registered. 401: a clock is wrong")
                time.sleep(5)

    for _ in range(threads - 1):
        threading.Thread(target=loop, daemon=True).start()
    loop()
