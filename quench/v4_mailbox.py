"""One private, bidirectional directory per v4 voter. Keep packets private until settlement."""
import hashlib
import json
import secrets
import time
from pathlib import Path

from eth_account import Account
from eth_account._utils.legacy_transactions import Transaction
from eth_utils import keccak, to_checksum_address

from .observer import atomic
from .v4_jobs import require


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def read_packet(path):
    path.stat()
    require(not path.is_symlink() and path.is_file(), "expected a regular packet")
    with path.open("rb") as f:
        data = f.read(8 * 1024 * 1024 + 1)
    require(len(data) <= 8 * 1024 * 1024, "oversized ballot packet")
    packet = json.loads(data)
    require(isinstance(packet, dict), "invalid packet")
    return packet


class RemoteSigner:
    """Coordinator end. Use a fresh request id even on a retry."""
    def __init__(self, path, address, config, timeout=120):
        self.path, self.address = Path(path), address
        self.binding, self.timeout = digest([address, config]), timeout
        require(self.path.is_dir(), "create the private voter mailbox first")

    def send(self, proposal):
        token = secrets.token_hex(16)
        packet = dict(binding=self.binding, token=token, proposal=proposal)
        self.request_id = digest(packet)
        atomic(self.path / "request.json", packet)
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                reply = read_packet(self.path / "response.json")
            except FileNotFoundError:
                time.sleep(.2)
                continue
            if reply.get("token") == token:
                require(reply.get("request") == self.request_id, "response does not match proposal")
                return reply["result"]
            time.sleep(.2)
        raise TimeoutError("external validator did not reply; reconcile the same job before resuming")


class MailboxChannel:
    """Validator end of the existing serve_ballots protocol. Config is local only."""
    def __init__(self, path, config, idle=1800):
        self.path, self.config, self.idle = Path(path), config, idle
        self.packet = None
        self.address = None
        self.started = False
        self.ready = False

    def send(self, result):
        if self.address is None:
            self.address = result
            self.binding = digest([result, self.config])
        elif not self.ready:
            require(result == "ready", "worker not ready")
            self.ready = True
            print("Waiting for proposals", self.address, self.binding, flush=True)
        else:
            if "error" in result:
                print("Refused proposal:", result["error"], flush=True)
                result = {"error": "validator refused proposal; contact the operator"}
            atomic(self.path / "response.json", dict(token=self.packet["token"],
                   request=digest(self.packet), result=result))

    def recv(self):
        if not self.started:
            self.started = True
            return self.config
        deadline = time.monotonic() + self.idle
        while time.monotonic() < deadline:
            request = self.path / "request.json"
            if request.exists():
                packet = read_packet(request)
                if (packet.get("binding") == self.binding and
                        packet.get("token") != (self.packet or {}).get("token") and
                        isinstance(packet.get("proposal"), dict)):
                    self.packet = packet
                    return packet["proposal"]
            time.sleep(.2)
        return None


def verify_reply(reply, intent, plan):
    """Check the actual signed envelope, including chain and cost, before relaying."""
    require(isinstance(reply, dict) and "error" not in reply, "validator refused proposal")
    raw = bytes.fromhex(reply["raw"].removeprefix("0x"))
    tx = Transaction.from_bytes(raw)
    require(tx.v in (35 + 2*plan["chain_id"], 36 + 2*plan["chain_id"]) and
            to_checksum_address(tx.to) == intent["escrow"] == plan["escrow"] and
            tx.value == intent["value"] == 0 and
            "0x"+tx.data.hex() == intent["data"] == reply["data"] and
            tx.gas == reply["gas"] <= plan["max_gas_per_tx"] and
            tx.gasPrice == reply["price"] <= plan["max_gas_price_wei"] and
            "0x"+keccak(raw).hex() == reply["tx"] and
            Account.recover_transaction(raw) == intent["sender"], "independent ballot mismatch")


def voters(plan):
    return {m["uid"]: m["address"] for m in plan["participants"] if m["role"] == "validator"}


def mailboxes(specs, plan):
    result = {}
    for spec in specs:
        uid, separator, path = spec.partition("=")
        require(separator and uid.isdecimal() and path, "expected UID=PRIVATE_DIRECTORY")
        uid, folder = int(uid), Path(path).resolve()
        require(uid in voters(plan) and uid not in result, "unexpected or duplicate voter UID")
        require(folder.is_dir() and folder not in result.values(), "use distinct existing mailboxes")
        result[uid] = folder
    return result


def check_in(path, address, config, timeout=180):
    """Confirm both peers agree on the plan before there is a job ID or any signing."""
    binding = digest([address, config])
    started = time.time()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        request = path / "request.json"
        if request.exists() and request.stat().st_mtime >= started - 120:
            packet = read_packet(request)
            if packet.get("binding") == binding and packet.get("proposal") == {"check": True}:
                atomic(path / "response.json", dict(token=packet["token"], request=digest(packet),
                       result={"ready": binding}))
                # Remain available for a retry until the coordinator acknowledges this challenge.
                ack = path / "ack.json"
                if ack.exists() and read_packet(ack).get("request") == digest(packet):
                    return
        time.sleep(.3)
    raise TimeoutError("no matching preflight challenge acknowledged")


def confirm_ready(path, address, config, timeout=120):
    peer = RemoteSigner(path, address, config, timeout)
    require(peer.send({"check": True}) == {"ready": peer.binding}, "voter plan mismatch")
    atomic(path / "ack.json", {"request": peer.request_id})
