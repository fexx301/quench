import hashlib
import io
import json
import random
import zlib
from pathlib import Path

import pytest

from neurons.dashboard import Log
from quench import prove, replay


@pytest.fixture
def log(tmp_path):
    cert = Path(__file__).resolve().parents[1] / "docs/certificates/8622779-1.json"
    for body in json.loads(cert.read_text())["records"][:4]:
        tid = json.loads(body)["task_id"]
        (tmp_path / f"{tid}.json").write_text(body)
    digest = hashlib.sha256((tmp_path / "8622945.json").read_bytes()).hexdigest()
    (tmp_path / "anchors.json").write_text(json.dumps({digest: "0x" + "ab" * 32}))
    return Log(tmp_path), digest


def test_public_replay_latest_and_intermediate(log):
    server, digest = log

    def read(tx, expected_from):
        assert tx == "0x" + "ab" * 32 and expected_from == replay.VALIDATOR
        return digest

    latest = server.replay("latest")
    assert latest["block"] == 8622945 and len(latest["records"]) == 2
    older = server.replay("8622867")
    assert len(older["records"]) == 3
    lines = replay.check(older, 8622867, read)
    assert sum("kill reproduced" in line for line in lines) == 2
    with pytest.raises(ValueError, match="wrong round"):
        replay.check(older, 8622945, read)
    with pytest.raises(ValueError, match="awaiting an anchor"):
        server.replay("8623021")
    with pytest.raises(LookupError):
        server.replay("111")


def test_replay_authenticates_before_compiling(log, monkeypatch):
    server, digest = log
    data = server.replay("latest")
    monkeypatch.setattr(replay.rnd, "evaluate_translations", lambda *a, **kw: pytest.fail("untrusted source"))
    with pytest.raises(ValueError, match="anchor missing"):
        replay.check(data, read_anchor=lambda *a, **kw: None)
    data["records"][0] += " "
    with pytest.raises(ValueError, match="chain mismatch"):
        replay.check(data, read_anchor=lambda *a, **kw: digest)


@pytest.mark.parametrize("mutation", ["verdict", "witness", "seed"])
def test_replay_rejects_false_claim_even_in_signed_record(log, mutation):
    server, _ = log
    data = server.replay("latest")
    rec = json.loads(data["records"][-1])
    if mutation == "verdict":
        rec["translations"]["1"]["verdict"] = "REJECTED"
    elif mutation == "witness":
        rec["kills"]["canary"][1] = "ff"
    else:
        rec["seed_secret"] = "edited"
    body = data["records"][-1] = json.dumps(rec)
    with pytest.raises(ValueError, match="verdict mismatch|no recorded witness|seed commitment"):
        replay.check(data, read_anchor=lambda *a, **kw: hashlib.sha256(body.encode()).hexdigest())


def test_a_large_proof_arrives_whole(monkeypatch):
    """Round 8743380 was refused because its valid proof of 12.8 MB was cut off on the way."""
    proof = random.Random(1).randbytes(prove.MAX_PROOF_BYTES)  # does not get smaller
    monkeypatch.setattr(replay.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(zlib.compress(proof)))
    assert replay.fetch_proof("00" * 32) == proof
