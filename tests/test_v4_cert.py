"""Tests for the live single-miner coverage trial evidence."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from quench import v4_cert as cert


@pytest.fixture()
def record():
    return json.loads((Path(__file__).resolve().parents[1]/"docs/jobs/redis_crc16_v4.json").read_text())


def test_v4_offline(record):
    assert cert.validate_evidence(record) == len(record["rounds"]) > 0
    assert len(list(cert.expected_calls(record))) == 10


@pytest.mark.parametrize("field", ["module", "rust", "coverage", "nonce_of_request", "control", "paid_signature"])
def test_v4_rejects_edits(record, field):
    if field == "nonce_of_request":
        record["commit"]["request"] += " "
    elif field == "control":
        record["rounds"][0]["canary"] += " "
    elif field == "paid_signature":
        record["reveal"]["response_headers"]["X-Sig"] = "00"*64
    else:
        record[field] += "0"
    assert not all(ok for _, ok, _ in cert.check(record))


def test_v4_wrong_chain(record):
    with patch.object(cert.anchor, "_rpc", return_value="0x1"):
        with pytest.raises(ValueError, match="wrong chain"):
            cert.check_chain(record)
