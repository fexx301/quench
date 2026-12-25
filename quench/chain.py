"""The few chain operations Quench needs, on the bittensor v11 SDK."""
from __future__ import annotations

import ipaddress
import time
from functools import lru_cache

import bittensor as bt
from bittensor.wallet import Wallet

ROLE_TRANSLATOR = 1   # stored as the axon `protocol` tag
ROLE_BREAKER = 2


@lru_cache(maxsize=1)
def lan_ip() -> str:
    """Chain rejects loopback (InvalidIpAddress), so miners publish the outbound interface address.
    Cached once per process instead of opening a UDP socket on every HTTP request."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def connect(network: str) -> bt.Subtensor:
    return bt.Subtensor(network)


def wallet(name: str, hotkey: str) -> Wallet:
    return Wallet(name=name, hotkey=hotkey)


def neurons(sub: bt.Subtensor, netuid: int) -> list[dict]:
    m = sub.read("metagraph", netuid=netuid)
    out = []
    for uid, hk in enumerate(m["hotkeys"]):
        ax = m["axons"][uid]
        ip = None
        if ax["ip"]:
            ip = str(ipaddress.IPv4Address(ax["ip"]) if ax["ip_type"] == 4 else ipaddress.IPv6Address(ax["ip"]))
        out.append({"uid": uid, "hotkey": hk, "ip": ip, "port": ax["port"], "role": ax["protocol"],
                    "permit": bool(m["validator_permit"][uid]), "stake": m["total_stake"][uid],
                    "owner": hk == m.get("owner_hotkey")})
    return out


def block_hash(sub: bt.Subtensor, number: int | None = None) -> tuple[int, str]:
    n = sub.block if number is None else number
    return n, sub.block_info(n).hash


def wait_next_block(sub: bt.Subtensor, after_block: int, timeout_s: float = 30.0) -> tuple[int, str]:
    """Wait until the chain advances strictly past `after_block` so hidden-test salts are never
    derived from a block hash that already existed when translators committed."""
    deadline = time.monotonic() + timeout_s
    while True:
        n, bh = block_hash(sub)
        if n > after_block:
            return n, bh
        if time.monotonic() >= deadline:
            raise TimeoutError(f'no new block after {after_block} for hidden-test salt')
        time.sleep(2.0)


def _ok(result, what: str):
    if not getattr(result, "success", False):
        err = getattr(result, "error", None)
        raise RuntimeError(f"{what} failed: {getattr(err, 'code', err)} {getattr(err, 'remediation', '')}")
    return result


def serve(sub: bt.Subtensor, w: Wallet, netuid: int, ip: str, port: int, role: int):
    return _ok(sub.execute(bt.ServeAxon(netuid=netuid, ip=ip, port=port, protocol=role, version=1), w), "serve_axon")


def keep_published(network: str, w: Wallet, netuid: int, port: int, role: int, ip: str | None = None,
                   every_s: int = 60, log=print):
    """Background thread: publish this miner's endpoint whenever the chain's copy differs from
    (address, port, role), so a host whose address changes is reachable again within `every_s`."""
    import threading

    def loop():
        sub = None
        while True:
            try:
                sub = sub or connect(network)
                lan_ip.cache_clear()
                addr, hk = ip or lan_ip(), w.hotkey.ss58_address
                me = next((n for n in neurons(sub, netuid) if n["hotkey"] == hk), None)
                if me and (me["ip"], me["port"], me["role"]) != (addr, port, role):
                    serve(sub, w, netuid, addr, port, role)
                    log(f"published {addr}:{port} role={role} on netuid {netuid}")
            except Exception as e:
                sub = None
                log(f"publish check failed, retrying: {type(e).__name__} {e}")
            time.sleep(every_s)

    threading.Thread(target=loop, daemon=True).start()


def set_weights(sub: bt.Subtensor, w: Wallet, netuid: int, weights: dict[int, float]):
    uids = sorted(u for u, x in weights.items() if x > 0)
    if not uids:
        return None
    return _ok(sub.execute(bt.SetWeights(netuid=netuid, uids=uids, weights=[weights[u] for u in uids]), w),
               "set_weights")
