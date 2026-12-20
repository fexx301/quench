"""Isolated mailbox rehearsal. No external endpoints or persistent wallets."""
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing
from pathlib import Path
import shutil

import pytest
from eth_account import Account

from quench import anchor, v4_jobs, v4_mailbox as box, v4_replay, v4_votes
from scripts import v4_operator, v4_signed, v4_rehearse

ROOT = Path(__file__).resolve().parents[1]


def test_preflight_and_timeout(tmp_path):
    cfg = {"plan": {"participants": [{"role":"validator","uid":24,"address":"alice"}]}}
    spec = f"24={tmp_path}"
    assert box.mailboxes([spec], cfg["plan"]) == {24:tmp_path.resolve()}
    with pytest.raises(ValueError):
        box.mailboxes([spec, spec], cfg["plan"])
    with ThreadPoolExecutor() as pool:
        task = pool.submit(box.check_in, tmp_path, "alice", cfg, 5)
        box.confirm_ready(tmp_path, "alice", cfg, 5)
        task.result()
    with pytest.raises(TimeoutError):
        box.confirm_ready(tmp_path, "alice", {"different": True}, .1)


def local_operator(url, directory, private, cfg):
    assert url.startswith("http://127.0.0.1:")
    def rpc(method, params):
        return anchor._rpc(method, params, url)
    assert int(rpc("eth_chainId", []),16) == v4_rehearse.LOCAL_CHAIN
    account = Account.from_key((private/"local.key").read_bytes())
    v4_operator.serve(directory, private, cfg, account, rpc, v4_rehearse.LOCAL_CHAIN)


@pytest.mark.skipif(not shutil.which("anvil") or not shutil.which("forge"), reason="requires Foundry")
def test_mailbox_quorum_and_restart(tmp_path, monkeypatch):
    shared = tmp_path/"shared"
    shared.mkdir()
    material = ROOT/"examples/jobs/redis_crc16"
    def before_review(flow):
        chain = flow.transport
        address, signer = next(iter(chain.signers.items()))
        signer.stop()
        private = Path(signer.directory.name)
        cfg = signer.config
        def start(config=cfg):
            proc = multiprocessing.get_context("spawn").Process(target=local_operator,
                args=(chain.rpc.url, shared, private, config), daemon=True)
            proc.start()
            def stop():
                proc.terminate()
                proc.join(5)
            chain.stack.callback(stop)
            signer.proc = proc
            return stop
        # Keep the existing fixture's cleanup and PID reporting. Only messages cross the directory.
        monkeypatch.setattr(signer,"stop",lambda: None)
        stop = start()
        peer = box.RemoteSigner(shared, address, cfg, timeout=15)
        signer.send = peer.send
        proposal = v4_votes.proposal(flow, "acceptModule()", 0)
        assert "error" in peer.send(proposal | {"job":999})
        reply = peer.send(proposal)
        intent = dict(sender=address, escrow=flow.p["escrow"], value=0, data=reply["data"])
        box.verify_reply(reply, intent, flow.p)
        with pytest.raises(ValueError):
            box.verify_reply(reply | {"price":0}, intent, flow.p)
        stop()
        assert json.loads((private/"history.json").read_text())["signed"]
        # The journal pins the approvals it signed under. A restart with other inputs refuses.
        start(dict(cfg, control=None))
        signer.proc.join(60)
        assert signer.proc.exitcode not in (0, None)
        start()
        assert peer.send(proposal) == reply
        assert {p.name for p in shared.iterdir()} == {"request.json","response.json"}

    def settled(record):
        with monkeypatch.context() as patch:
            patch.setattr(v4_jobs,"CHAIN",v4_rehearse.LOCAL_CHAIN)
            patch.setattr(v4_jobs,"ESCROW",record["escrow"])
            assert "coverage recipients" in v4_replay.offline(record)

    with v4_rehearse.anvil() as rpc:
        result = v4_signed.rehearse(rpc, tmp_path, (material/"live.c").read_text(),
            (material/"examples.txt").read_text(), [(material/"reference.rs").read_text()], 2,
            (ROOT/"examples/add.rs").read_text(), before_review=before_review, on_settlement=settled)
    assert len(result["coverage_payees"]) == 2


def test_remote_profile_does_not_load_a_local_wallet(monkeypatch, tmp_path):
    from contextlib import ExitStack
    from scripts import v4_live
    plan = {"participants": [dict(uid=92, role="validator", address="first"),
                             dict(uid=3, role="validator", address="second")]}
    def reject(*args):
        pytest.fail("unexpected local voter")
    monkeypatch.setattr(v4_live, "LiveSigner", reject)
    monkeypatch.setattr(v4_live, "read", lambda method, params: hex(v4_jobs.CHAIN))
    transport = v4_live.Testnet(plan, tmp_path, {}, {92:tmp_path, 3:tmp_path})
    with ExitStack() as stack:
        transport.start_voters(stack, 1, "approved", "examples", "caller", None)
    assert set(transport.signers) == {"first","second"}


def test_wrong_approval_cannot_receive_proposal(tmp_path):
    box.atomic(tmp_path/"request.json", dict(binding="other", token="different", proposal={"job":1}))
    channel = box.MailboxChannel(tmp_path, {"jid":2}, idle=.05)
    channel.send("alice")
    assert channel.recv() == {"jid":2}
    channel.send("ready")
    assert channel.recv() is None


def test_resume_keeps_caller_and_voter_split():
    from scripts.v4_live import bind_profile
    fresh = {"transactions": {}}
    bind_profile(fresh, {92: "box"}, 3)
    assert fresh["remote_voter_uids"] == [92]
    fresh["caller_uid"] = 3
    with pytest.raises(ValueError, match="remote voter"):
        bind_profile(dict(fresh), {}, 3)
    with pytest.raises(ValueError, match="caller UID"):
        bind_profile(dict(fresh), {92: "box"}, 0)
    # A journal written before external voters existed resumes only as all-local.
    legacy = {"transactions": {"post": {}}, "caller_uid": 3}
    bind_profile(legacy, {}, 3)
    with pytest.raises(ValueError, match="remote voter"):
        bind_profile({"transactions": {"post": {}}, "caller_uid": 3}, {92: "box"}, 3)


def test_absent_voter_times_out_without_fallback(tmp_path):
    peer = box.RemoteSigner(tmp_path, "alice", {"jid": 1}, timeout=.3)
    box.atomic(tmp_path/"response.json", dict(token="stale", request="old", result={"raw": "0x"}))
    with pytest.raises(TimeoutError):
        peer.send({"job": 1})
