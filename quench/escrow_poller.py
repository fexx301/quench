"""Live on-chain QuenchEscrow poller using direct EVM JSON-RPC (no `cast` subprocess required).

Used by `neurons/validator.py --escrow <address>` and `neurons/dashboard.py` to inspect active
customer jobs, bond states, and claimable balances on QuenchEscrow (v2 and v3).
"""
from __future__ import annotations

from eth_utils import keccak

from . import anchor


def _sel(sig: str) -> str:
    return "0x" + keccak(text=sig)[:4].hex()


SEL_JOB_COUNT = _sel("jobCount()")
SEL_BOND_COUNT = _sel("bondCount(uint256)")
SEL_JOBS = _sel("jobs(uint256)")
SEL_BONDS = _sel("bonds(uint256,uint256)")

BOND_STATES = ("Bonded", "Accepted", "Rejected", "Killed", "Survived", "Expired")


def _u256(n: int) -> str:
    return f"{n:064x}"


def _words(hex_out: str) -> list[int]:
    raw = (hex_out or "").removeprefix("0x")
    return [int(raw[i:i + 64], 16) for i in range(0, len(raw) - (len(raw) % 64), 64)]


def _eth_call(escrow: str, data: str, rpc_url: str | None = None, rpc_fn=None) -> str:
    call = rpc_fn or anchor._rpc
    return call("eth_call", [{"to": escrow, "data": data}, "latest"], rpc_url)


def read_job(escrow: str, job_id: int, rpc_url: str | None = None, rpc_fn=None) -> dict:
    """Decode `jobs(jobId)` for both v2 (6 words) and v3 (7 words with `auditWindow`)."""
    w = _words(_eth_call(escrow, SEL_JOBS + _u256(job_id), rpc_url, rpc_fn))
    if len(w) >= 7:
        return {
            "job_id": job_id,
            "customer": f"0x{w[0]:040x}",
            "c_hash": f"0x{w[1]:064x}",
            "fee_wei": w[2],
            "window": w[3],
            "audit_window": w[4],
            "deadline": w[5],
            "closed": bool(w[6]),
        }
    if len(w) >= 6:
        return {
            "job_id": job_id,
            "customer": f"0x{w[0]:040x}",
            "c_hash": f"0x{w[1]:064x}",
            "fee_wei": w[2],
            "window": w[3],
            "audit_window": 0,
            "deadline": w[4],
            "closed": bool(w[5]),
        }
    raise ValueError(f"unexpected jobs({job_id}) response ({len(w)} words)")


def read_bond(escrow: str, job_id: int, idx: int, rpc_url: str | None = None, rpc_fn=None) -> dict:
    w = _words(_eth_call(escrow, SEL_BONDS + _u256(job_id) + _u256(idx), rpc_url, rpc_fn))
    if len(w) < 5:
        raise ValueError(f"unexpected bonds({job_id}, {idx}) response")
    st = w[4]
    return {
        "idx": idx,
        "translator": f"0x{w[0]:040x}",
        "rust_hash": f"0x{w[1]:064x}",
        "amount_wei": w[2],
        "accepted_at": w[3],
        "state_id": st,
        "state": BOND_STATES[st] if 0 <= st < len(BOND_STATES) else f"Unknown({st})",
    }


def poll_escrow(escrow: str, rpc_url: str | None = None, rpc_fn=None, max_recent: int = 16) -> dict:
    """Summarize total and open jobs on `QuenchEscrow`."""
    wc = _words(_eth_call(escrow, SEL_JOB_COUNT, rpc_url, rpc_fn))
    n_jobs = wc[0] if wc else 0
    start = max(0, n_jobs - max_recent)
    jobs = []
    for jid in range(start, n_jobs):
        j = read_job(escrow, jid, rpc_url, rpc_fn)
        bc = _words(_eth_call(escrow, SEL_BOND_COUNT + _u256(jid), rpc_url, rpc_fn))
        nb = bc[0] if bc else 0
        j["bonds"] = [read_bond(escrow, jid, k, rpc_url, rpc_fn) for k in range(nb)]
        jobs.append(j)
    open_jobs = [j for j in jobs if not j["closed"]]
    return {
        "escrow": escrow,
        "job_count": n_jobs,
        "open_jobs": len(open_jobs),
        "jobs": jobs,
    }
