import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import encode
from eth_utils import keccak

from quench import job, v4_jobs as jobs
from quench.v4_flow import Flow
from scripts import v4_rehearse as local

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "examples/jobs/redis_crc16"
C, EX = (D/"live.c").read_text(), (D/"examples.txt").read_text()
RUST = (D/"reference.rs").read_text()
OTHER = (ROOT/"docs/jobs/redis_crc16.rs").read_text()
WRONG = (ROOT/"examples/add.rs").read_text()


def roster():
    return json.loads((D/"roster.json").read_text())


def plan(members=None):
    return jobs.plan(C, EX, members or roster(), gas_per_tx=600000, gas_price=10**10)


def test_version_pinning():
    assert jobs.route() == (4, jobs.ESCROW)
    for escrow, version in ((job.ESCROW_V2,2), (job.ESCROW_V3,3), (job.ESCROW_V3_Q2,3), (jobs.ESCROW,4)):
        record = {"job": 9, "escrow": escrow}
        assert jobs.route(record)[0] == version
        with pytest.raises(ValueError):
            jobs.route(record, jobs.ESCROW if version != 4 else job.ESCROW_V3_Q2)
        for change in ({"chain_id":1},{"version":1},{"escrow":"0x"+"ab"*20},{"job":None}):
            with pytest.raises(ValueError):
                jobs.route(record | change)
    for invalid in ({}, [], {"kind":"v4", "job":1, "escrow":job.ESCROW_V3_Q2}):
        with pytest.raises(ValueError):
            jobs.route(invalid)


def test_budget_and_cohort():
    p = plan()
    assert p["total_cap_wei"] == 118*10**15
    assert sum(m["required_wei"] for m in p["participants"]) == p["total_cap_wei"]
    for change in ({"uid":1}, {"address":roster()["customer"].lower()}, {"uid":True}, {"uid":None}):
        people = roster()
        people["breakers"][0].update(change)
        with pytest.raises(ValueError):
            plan(people)
    for role in ("validators","breakers","translators"):
        with pytest.raises(ValueError):
            plan(roster() | {role:[]})
    for bad in ("", "00 4097", "00 -1", "01 2\n"*400):
        with pytest.raises(ValueError):
            jobs.material(C, bad)


def test_plan_preflight_fails_closed():
    p = plan()
    with pytest.raises(ValueError, match="wrong chain"):
        jobs.preflight(p, lambda *_: "0x1")
    with pytest.raises(ValueError, match="bytecode"):
        jobs.preflight(p, lambda method, _: "0x3b1" if method=="eth_chainId" else "0x0a")


def test_post_id_requires_matching_event():
    p = plan()
    event = "JobPosted(uint256,address,bytes32,uint256,uint32,uint32)"
    entry = dict(address=p["escrow"], topics=["0x"+keccak(text=event).hex(), "0x"+f"{152:064x}"],
                 data="0x"+encode(["address","bytes32","uint256","uint32","uint32"],
                                   [roster()["customer"],bytes.fromhex(p["c_sha256"]),jobs.FEE,60,20]).hex())
    receipt = {"status":"0x1","to":jobs.ESCROW,"logs":[entry]}
    assert jobs.posted_id(p, receipt) == 152
    for edits in ({"status":"0x0"},{"to":job.ESCROW_V3_Q2},{"logs":[entry,entry]},
                  {"logs":[entry | {"removed":True}]},{"logs":[entry | {"address":job.ESCROW_V2}]}):
        with pytest.raises(ValueError):
            jobs.posted_id(p, receipt | edits)
    with pytest.raises(ValueError):
        jobs.posted_id(p | {"window":20}, receipt)


def test_journal_caps_and_unknown_receipts(tmp_path):
    p = plan()
    path = tmp_path/"job.json"
    journal = jobs.Journal(path,p)
    signed = SimpleNamespace(gas=600001, price=10**10, tx="0xab")
    sent = []
    transport = SimpleNamespace(prepare=lambda _:signed, broadcast=sent.append, receipt=lambda _:None)
    def post(j, value=jobs.FEE):
        j.transact("post",roster()["customer"],"0x1234",value,transport)
    with pytest.raises(ValueError, match="gas cap"):
        post(journal)
    with pytest.raises(ValueError, match="value cap"):
        post(journal, jobs.FEE+1)
    assert not sent
    signed.gas = 600000
    for _ in range(2):
        with pytest.raises(ValueError, match="pending"):
            post(jobs.Journal(path,p))
    assert len(sent) == 1
    with pytest.raises(ValueError, match="changed transaction"):
        post(jobs.Journal(path,p),1)
    with pytest.raises(ValueError, match="resume plan"):
        jobs.Journal(path,p | {"window":51})


@pytest.mark.skipif(not shutil.which("anvil") or not shutil.which("forge"), reason="requires Foundry")
def test_resume_across_v4_phases(tmp_path):
    with local.anvil() as rpc:
        chain = local.LocalChain(rpc)
        p, subs = local.prepare(chain, C, EX, [RUST,RUST,OTHER,WRONG], 2)
        path = tmp_path/"record.json"
        # Lose the response after the network accepted the transaction, including
        # the first vote, the second coverage vote, close and a withdrawal.
        attempts = []
        broadcast = chain.broadcast

        def interrupt(signed):
            broadcast(signed)
            attempts.append(signed.tx)
            if len(attempts) in (1,3,6,10,19,20,21):
                raise InterruptedError

        chain.broadcast = interrupt
        for _ in range(8):
            flow = Flow(p,path,chain,C,EX,subs)
            try:
                flow.post()
                flow.bond_and_disclose()
                result = local.finish(flow,WRONG)
                break
            except InterruptedError:
                continue
        else:
            pytest.fail("did not complete recovery")
        assert result["job"] == 1
        assert result["decisions"] == {"1":"Accepted","2":"DuplicateRefund","3":"Accepted","4":"Rejected"}
        assert result["targets_per_breaker"] == {101:2,102:2}
        assert len(set(attempts)) == len(attempts) == result["transactions"] == 26
        assert sorted(result["withdrawals_wei"].values()) == [v*10**15 for v in [3,3,10,10,22,22]]
        assert int(rpc("eth_getBalance", [chain.escrow,"latest"]),16) == 1  # prior unrelated job
        with pytest.raises(ValueError, match="Rust changed"):
            Flow(p,path,chain,C,EX,subs | {1:WRONG})
        with pytest.raises(ValueError, match="material changed"):
            Flow(p,path,chain,C+" ",EX,subs)


@pytest.mark.skipif(not shutil.which("anvil") or not shutil.which("forge"), reason="requires Foundry")
@pytest.mark.parametrize("accepted", [True,False])
def test_v4_no_coverage_and_rejection_refunds(tmp_path, accepted):
    with local.anvil() as rpc:
        chain = local.LocalChain(rpc)
        p, subs = local.prepare(chain, C, EX, [RUST if accepted else WRONG], 1)
        flow = Flow(p,tmp_path/"job.json",chain,C,EX,subs)
        flow.post()
        flow.bond_and_disclose()
        result = local.finish(flow)
        assert result["withdrawals_wei"][flow.customer] == (jobs.FEE//5 if accepted else jobs.FEE+jobs.BOND)
        assert result["targets_per_breaker"] == {101:int(accepted)}
        assert "coverage" not in flow.state


def test_stale_writer_cannot_overwrite_journal(tmp_path):
    path = tmp_path/"state.json"
    a = jobs.Journal(path, plan())
    b = jobs.Journal(path, plan())
    a.record["job"] = 55
    a.save()
    with pytest.raises(ValueError, match="stale"):
        b.save()
    assert jobs.Journal(path, plan()).record["job"] == 55


@pytest.mark.skipif(not shutil.which("anvil") or not shutil.which("forge"), reason="requires Foundry")
def test_break_window_accepts_only_verified_witness(tmp_path, monkeypatch):
    # Use a known, archived staged submission and its documented test corpus.
    rec = json.loads((ROOT/"docs/jobs/dns_parse.json").read_text())
    material = ROOT/"examples/jobs/dns_parse"
    c = (material/"job.c").read_text()
    examples = (material/"examples.txt").read_text()
    kill = rec["bonds"]["4"]["killed"]
    with local.anvil() as rpc:
        chain = local.LocalChain(rpc)
        p, subs = local.prepare(chain, c, examples, [rec["translations"]["4"]], 1)
        # Replay the exact archived admission case set rather than introduce a random test dependency.
        monkeypatch.setattr(chain, "block_hash", lambda _:rec["salt"]["hash"])
        flow = Flow(p,tmp_path/"record.json",chain,c,examples,subs)
        flow.post()
        flow.bond_and_disclose()
        digest, = flow.review()
        with pytest.raises(ValueError, match="before audit"):
            flow.close()
        with pytest.raises(ValueError, match="did not reproduce"):
            flow.witness(digest,101,"",0)
        flow.witness(digest,101,kill["hex"],kill["cap"])
        assert flow.assignments(chain.height()) == {101:{}}
        flow.close()
        assert flow.withdraw() == {flow.customer:jobs.FEE,flow.group["breaker"][101]:jobs.BOND}


def test_default_routes_to_v4_without_sending(tmp_path, monkeypatch):
    from scripts import customer_job, v4_live
    args = SimpleNamespace(c=D/"live.c", examples=D/"examples.txt", record=tmp_path/"new.json",
                           escrow=None, mailbox=None, roster=D/"roster.json", gas_budget_wei=v4_live.CAP,
                           confirm_testnet=False)
    with pytest.raises(SystemExit, match="confirm-testnet"):
        customer_job.run(args)
    args.confirm_testnet = True
    monkeypatch.setattr(v4_live, "run", lambda a:"v4")
    assert customer_job.run(args) == "v4"
    args.mailbox = tmp_path
    with pytest.raises(SystemExit, match="legacy mailbox"):
        customer_job.run(args)


def test_general_certificate_and_dashboard():
    from quench import v4_replay
    from neurons import dashboard
    record = json.loads((ROOT/"docs/jobs/redis_multi_v4.json").read_text())
    assert "2 coverage recipients" in v4_replay.offline(record)
    assert not v4_replay.check(record | {"job":0})[0][1]
    assert not v4_replay.check(record | {"withdrawals":{}})[0][1]
    rows = {j["name"]:j for j in dashboard._load_customer_jobs(ROOT/"docs/jobs")}
    assert len(rows["redis_multi_v4"]["steps"]) == 11
    assert rows["redis_crc16_v4"]["job"] == 0
    assert rows["redis_crc16"]["job"] == 3


@pytest.mark.parametrize("name", ["redis_multi_v4", "dns_multi_v4", "picohttpparser_chunked_v4_run3"])
def test_funded_general_v4_trials(name):
    from quench import v4_replay
    record = json.loads((ROOT/f"docs/jobs/{name}.json").read_text())
    assert record["gas_wei"] <= 25*10**15
    assert len(record["transactions"]) == 11
    assert sorted(record["withdrawals"].values()) == [3*10**15,3*10**15,31*10**15]
    assert v4_replay.check(record)[0][1]
    record["attempts"][0]["transcript"]["response"] += " "
    assert not v4_replay.check(record)[0][1]
