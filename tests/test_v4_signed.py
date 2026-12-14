"""Loopback protocol and isolated ballot validation without testnet accounts."""
import copy
import os
import shutil
from pathlib import Path

import pytest

from quench import v4_votes
from scripts import v4_signed, v4_rehearse

ROOT = Path(__file__).resolve().parents[1]
MATERIAL = ROOT/"examples/jobs/redis_crc16"


@pytest.mark.skipif(not shutil.which("anvil") or not shutil.which("forge"), reason="requires Foundry")
def test_signed_multiminer_restart_and_refusals(tmp_path, monkeypatch):
    source = (MATERIAL/"live.c").read_text()
    examples = (MATERIAL/"examples.txt").read_text()
    rust = (MATERIAL/"reference.rs").read_text()
    other = (ROOT/"docs/jobs/redis_crc16.rs").read_text()
    control = (ROOT/"examples/add.rs").read_text()
    observed = []

    def before_review(flow):
        chain = flow.transport
        request = v4_votes.proposal(flow, "acceptModule()", 0)
        changed = copy.deepcopy(request)
        changed["proof"]["reveal"]["response"] += " "
        bad = [request | {"action":"reject"}, request | {"idx":1}, request | {"job":0},
               request | {"nonce":"00"*32}, request | {"escrow":chain.owner},
               request | {"uid":2}, changed]
        for address, signer in chain.signers.items():
            assert address not in chain.accounts
            assert signer.proc.pid != os.getpid()
            for item in bad:
                assert "error" in signer.send(item)
            assert chain.rpc("eth_getTransactionCount", [address,"latest"]) == "0x0"
        first = next(iter(chain.signers.values()))
        vote = first.send(request)
        assert "raw" in vote
        pid = first.proc.pid
        first.restart()
        assert first.proc.pid != pid and first.send(request) == vote
        observed.append("restart")

    def before_coverage(flow, idx):
        request = v4_votes.proposal(flow, "attestCoverage()", idx)
        changed = copy.deepcopy(request)
        changed["responses"][0]["transcript"]["response"] += " "
        wrong_payee = copy.deepcopy(request)
        wrong_payee["responses"][0]["uid"] = 102
        late = copy.deepcopy(request)
        late["responses"][0]["block"] += 1000
        for signer in flow.transport.signers.values():
            for item in [changed, wrong_payee, late, request | {"responses":[]}, request | {"action":"auditKill"}]:
                assert "error" in signer.send(item)
        observed.append("coverage")

    def on_settlement(record):
        from quench import v4_replay, v4_jobs
        with monkeypatch.context() as patch:
            patch.setattr(v4_jobs, "CHAIN", v4_rehearse.LOCAL_CHAIN)
            patch.setattr(v4_jobs, "ESCROW", record["escrow"])
            assert "2 coverage recipients" in v4_replay.offline(record)
            for change in ({"survivors":3},{"withdrawals":{}},{"gas_wei":0},{"coverage":"00"*32}):
                assert not v4_replay.check(record | change)[0][1]
            bad = copy.deepcopy(record)
            bad["transactions"]["bond-1"]["intent"]["value"] = 0
            assert not v4_replay.check(bad)[0][1]

    with v4_rehearse.anvil() as rpc:
        result = v4_signed.rehearse(rpc, tmp_path, source, examples, [rust,rust,other,control], 2, control,
                                    before_review=before_review, before_coverage=before_coverage, on_settlement=on_settlement)
    assert observed == ["restart","coverage"]
    assert result["local_only"] and result["signed_translations"] == 4
    assert len(set(result["signer_processes"])) == 2
    assert list(result["decisions"].values()) == ["Accepted","DuplicateRefund","Accepted","Rejected"]
    assert result["transactions"] == 26
    assert len(set(result["coverage_payees"])) == 2
    assert sorted(result["withdrawals_wei"].values()) == [v*10**15 for v in [3,3,10,10,22,22]]


def test_review_snapshot_never_uses_latest_or_sends():
    calls = []

    def read(method, params):
        calls.append((method, params))
        return {"blockNumber":"0x42"} if method == "eth_getTransactionReceipt" else "0xabc"

    rpc = v4_votes.snapshot(65, read)
    assert rpc("eth_blockNumber", []) == "0x41"
    for method in ("eth_call", "eth_getCode"):
        rpc(method, ["test", "latest"])
        assert calls[-1] == (method, ["test","0x41"])
    with pytest.raises(ValueError, match="future"):
        rpc("eth_getTransactionReceipt", ["0xab"])
    with pytest.raises(ValueError, match="future"):
        rpc("eth_getBlockByNumber", ["0x42",False])
    with pytest.raises(ValueError, match="unsupported"):
        rpc("eth_sendRawTransaction", ["0x"])
    assert len(calls) == 3


def test_collect_has_cohort_barrier(monkeypatch):
    seen = []
    def call(url, path, payload, caller, hk, **kwargs):
        seen.append((url,path))
        return {"commit":"test"}

    monkeypatch.setattr(v4_votes.protocol,"call",call)
    monkeypatch.setattr(v4_votes,"translation",lambda *_: "test")
    caller = type("Caller", (), {"ss58_address":"fixture"})()
    v4_votes.collect("job", "source", caller, {1:("one","a"),2:("two","b")})
    assert seen == [("one","/commit"),("two","/commit"),("one","/reveal"),("two","/reveal")]
