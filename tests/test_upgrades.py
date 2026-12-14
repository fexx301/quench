import json
from pathlib import Path

import pytest
from bittensor_core import Keypair

from quench import build, c_adapter, coverage, judge, protocol, sandbox
from quench import round as rnd


def test_signed_response_requires_exact_caller_nonce_payload_and_path():
    miner = Keypair.create_from_uri("//QuenchMiner")
    body = b'{"x":7}'
    scope = protocol.response_context("/commit", "caller", b"nonce1:payload")
    headers = protocol.sign_headers(miner, body, scope)
    assert protocol.verify(headers, body, scope, Keypair) == miner.ss58_address
    for other in ["/commit", protocol.response_context("/reveal", "caller", b"nonce1:payload"),
                  protocol.response_context("/commit", "other", b"nonce1:payload"),
                  protocol.response_context("/commit", "caller", b"nonce2:payload"),
                  protocol.response_context("/commit", "caller", b"nonce1:different")]:
        with pytest.raises(ValueError):
            protocol.verify(headers, body, other, Keypair)


def test_module_lottery_order_independent():
    digests = {3: "same", 5: "same", 7: "different"}
    owners = rnd.representatives(digests, "block")
    assert owners[3] == owners[5] in {3, 5}
    assert owners[7] == 7
    assert owners == rnd.representatives(dict(reversed(digests.items())), "block")


def test_actual_fuel_trap_is_inconclusive():
    c = build.compile_c(c_adapter.adapt(Path("examples/add.c").read_text(), "add"))
    for run in [sandbox.Runner(c).run, lambda *args: sandbox.run(c, *args)]:
        out = run(bytes(8), 4, 1)
        assert out.trapped and out.out_of_fuel
        assert judge.compare_outcomes(out, out).code == judge.C_FUEL_EXHAUSTED


def test_scalar_adapter_wraps_and_checks_length():
    wasm = build.compile_c(c_adapter.adapt(Path("examples/add.c").read_text(), "add"))
    assert sandbox.run(wasm, bytes.fromhex("ffffffff01000000"), 4).observable() == (4, bytes(4))
    assert sandbox.run(wasm, bytes(7), 4).rc == -1
    with pytest.raises(ValueError):
        c_adapter.adapt("int foo(int x) {return x;}", "foo()")
    with pytest.raises(ValueError):
        c_adapter.adapt("int foo(int *x) {return *x;}", "foo")


def test_headers_and_bounded_shims():
    src = """#include <stdint.h>
#include <string.h>
#include <stdbool.h>
#include <limits.h>
#include <stddef.h>
int copy(const uint8_t *x, size_t n, uint8_t *y, size_t cap) {
    if (!cap) { memset(y, 0, 4097); return 0; }
    if (!n || n>cap) return -1;
    memcpy(y,x,n);
    if (memcmp(x,y,n)) return -1;
    memmove(y,y+1,n-1); memset(y+n-1,0,1);
    return strnlen((const char *)y,n);
}"""
    wasm = build.compile_c(c_adapter.adapt(src, "copy"))
    assert sandbox.run(wasm, b"abc", 3).observable() == (2, b"bc")
    assert sandbox.run(wasm, b"abc", 0).trapped
    for directive in ['#include "stdint.h"', '#include <stdio.h>', '#include <../string.h>']:
        with pytest.raises(build.CompileError) as caught:
            build.compile_c(directive + "\n" + src)
        assert caught.value.forbidden


def test_job_slate_binds_job_identity_and_exclusions():
    rec = json.loads(Path("docs/jobs/dns_parse.json").read_text())
    kill = rec["bonds"]["4"]["killed"]
    payee = "0x" + "22"*20
    opts = dict(chain_id=945, escrow="0x"+"33"*20, idx=0, c_src=rec["c_src"], start=1, end=10,
                registry={2: payee}, excluded=[], rounds=[dict(uid=2, block=3, canary=rec["translations"]["4"],
                                                               hex=kill["hex"], cap=kill["cap"])])
    assert coverage.job_slate(job_id=1, **opts)[0] != coverage.job_slate(job_id=2, **opts)[0]
    for change in [dict(excluded=[payee]), dict(end=3), dict(rounds=opts["rounds"]*2), dict(registry={})]:
        with pytest.raises(ValueError):
            coverage.job_slate(job_id=1, **(opts | change))
