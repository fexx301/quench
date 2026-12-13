from scripts.fee_market import Market, returns


def test_fee_economics():
    assert returns(Market(error=0, coverage=0))[-1] == "none"
    assert returns(Market(error=0))[-1] == "178"
    assert returns(Market(active=0))[2] == 1
    assert returns(Market(error=.1, report=.5))[2] == 5
    assert returns(Market(miners=200))[1] < returns(Market(miners=10))[1]
    assert returns(Market(quorum=0))[1] < returns(Market())[1]


def test_coverage_replays_canaries_and_deduplicates_payees():
    import json
    import pytest
    from pathlib import Path
    from quench.coverage import slate
    records = json.loads(Path("docs/certificates/8622779-1.json").read_text())["records"][:2]
    customer, breaker = "0x" + "11"*20, "0x" + "22"*20
    mapping = {2: breaker, 5: breaker}
    root, paid = slate(records, 8622779, 8622945, mapping, customer)
    assert paid == [breaker] and len(root) == 32
    assert slate(records[::-1], 8622779, 8622945, mapping, customer)[0] == root
    with pytest.raises(ValueError):
        slate(records, 8622779, 8622779, mapping, customer)
    bad = json.loads(records[0])
    bad["kills"]["canary"][1] = "ff"
    with pytest.raises(ValueError):
        slate([json.dumps(bad)], 8622779, 8622945, mapping, customer)
