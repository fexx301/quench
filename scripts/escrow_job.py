"""One customer job through QuenchEscrow on the Bittensor EVM testnet, judged by real Quench code.

This is a scripted driver, not live miner traffic: translation A is the family's reference
translation and B is the same code with a generated backdoor. The judging (rustc gate, hidden tests,
dictionary breaker, witness replay) and every chain call are the real ones.

A customer posts C with a fee. A translator bonds two translations: a correct one and one with a
planted backdoor. The validator gates both through rustc and the hidden tests and accepts them. A
breaker finds the backdoor with dictionary fuzzing, the validator replays the witness and attests the
kill (the breaker takes that bond), and the correct translation outlives the window and is paid.

  python scripts/escrow_job.py [--family leb128 --seed 7 --window 15] > docs/escrow-run.md
Keys: ~/.bittensor/quench-evm/keys.json (test-only).
"""
import argparse
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, fuzz, judge, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, hidden_inputs, make_task  # noqa: E402

RPC = "https://test.chain.opentensor.ai"
ESCROW = "0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA"  # v2: quorum votes, witness on chain, close() splits the fee
EXPLORER = "https://evm-testscan.dev.opentensor.ai/tx/"
KEYS = json.load(open(os.path.expanduser("~/.bittensor/quench-evm/keys.json")))
log_lines: list[str] = []


def out(s=""):
    print(s, flush=True)


def note(s):
    print(s, file=sys.stderr, flush=True)


def send(role, sig, *args, value=None):
    cmd = ["cast", "send", ESCROW, sig, *map(str, args), "--rpc-url", RPC, "--private-key",
           KEYS[role]["private_key"], "--legacy", "--json"]
    if value:
        cmd += ["--value", str(value)]
    for attempt in range(3):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            time.sleep(3)  # the public RPC rate-limits bursts
            rec = json.loads(r.stdout)
            if rec.get("status") not in ("0x1", 1, "1"):
                raise RuntimeError(f"{sig} reverted: {rec.get('transactionHash')}")
            return rec["transactionHash"]
        note(f"retry {sig}: {r.stderr.strip()[-200:]}")
        time.sleep(20 if "429" in r.stderr else 4)
    raise RuntimeError(r.stderr)


def call(sig, *args):
    return subprocess.check_output(["cast", "call", ESCROW, sig, *map(str, args), "--rpc-url", RPC], text=True).strip()


def block():
    return int(subprocess.check_output(["cast", "block-number", "--rpc-url", RPC], text=True))


def bal(role):
    return float(subprocess.check_output(["cast", "balance", KEYS[role]["address"], "--ether", "--rpc-url", RPC], text=True))


def h(b: bytes) -> str:
    return "0x" + hashlib.sha256(b).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", default="leb128")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--window", type=int, default=15)
    ap.add_argument("--resume", type=int, help="continue an existing job id (skips steps already on chain)")
    a = ap.parse_args()
    task = make_task(a.family, a.seed)
    c_wasm = build.compile_c(task.c_src)
    honest = task.render(FAMILIES[a.family].rust_reference)
    backdoored, _, _ = rnd._backdoor(honest, random.Random(a.seed))
    start = {r: bal(r) for r in ("customer", "translator", "breaker")}
    rows = []

    def step(what, tx):
        rows.append((what, tx))
        note(f"{what}: {tx}")

    fee, bond = 30_000_000_000_000_000, 10_000_000_000_000_000  # 0.03 and 0.01 TAO
    if a.resume is None:
        job = int(call("jobCount()(uint256)").split()[0])
        step(f"Customer posts job {job} ({a.family}, fee 0.03 τ, window {a.window} blocks)",
             send("customer", "postJob(bytes32,uint32,uint64)", h(task.c_src.encode()), a.window, 5000, value=fee))
        step("Translator bonds translation A (correct), 0.01 τ", send("translator", "bond(uint256,bytes32)", job, h(honest.encode()), value=bond))
        step("Translator bonds translation B (planted backdoor), 0.01 τ", send("translator", "bond(uint256,bytes32)", job, h(backdoored.encode()), value=bond))
    else:
        job = a.resume

    def state(idx):  # 0 Bonded, 1 Accepted, 2 Rejected, 3 Killed, 4 Survived
        return int(call("bonds(uint256,uint256)(address,bytes32,uint256,uint64,uint8)", job, idx).split("\n")[4].split()[0])

    hidden = hidden_inputs(task, rnd.HIDDEN_TESTS, salt=f"escrow:{job}")
    wasms = {}
    for idx, src in ((0, honest), (1, backdoored)):
        v, wasm = judge.admit_translation(src)
        passed = wasm is not None and not any(
            judge.check_witness(c_wasm, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in hidden)
        wasms[idx] = wasm
        verdict = "passes rustc -F unsafe_code and 120 hidden tests" if passed else v.code
        if state(idx) == 0:
            step(f"Validator (UID 0): translation {'AB'[idx]} {verdict}; accept opens its window",
                 send("validator", "accept(uint256,uint256)", job, idx) if passed else send("validator", "reject(uint256,uint256)", job, idx))

    corpus = hidden_inputs(task, 64, salt="breaker")
    killed = {}
    for idx in (0, 1):
        hit = fuzz.find_divergence(c_wasm, wasms[idx], budget_s=15, seed=idx, corpus=corpus,
                                   tokens=fuzz.constants(wasms[idx], (honest, backdoored)[idx]))
        if hit and state(idx) == 1:
            data, cap = hit
            v = judge.check_witness(c_wasm, wasms[idx], data, cap)
            assert v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT
            killed[idx] = data.hex()
            step(f"Breaker finds witness `{data.hex()}` (cap {cap}) against {'AB'[idx]}; validator replays it "
                 f"({v.detail[:80]}) and attests the kill",
                 send("validator", "kill(uint256,uint256,address,bytes,uint32)", job, idx, KEYS["breaker"]["address"], "0x" + data.hex(), cap))
        else:
            note(f"no divergence found against {'AB'[idx]} in 15 s")

    accepted_at = int(call("bonds(uint256,uint256)(address,bytes32,uint256,uint64,uint8)", job, 0).split("\n")[3].split()[0])
    while block() < accepted_at + a.window:
        time.sleep(6)
    if 0 not in killed and state(0) == 1:
        step("Window closes; anyone closes the job: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692",
             send("customer", "close(uint256)", job))
    end = {r: bal(r) for r in ("customer", "translator", "breaker")}

    out(f"# Escrow run: job {job} on QuenchEscrow `{ESCROW}` (Bittensor EVM testnet, chain 945)\n")
    out("Scripted driver: A is the reference translation, B the same code with a generated backdoor. The judging and every chain call are real; the escrow runs with quorum 1 because NetUID 692 has one validator.\n")
    out(f"Task: `{a.family}` seed {a.seed}. C hash `{h(task.c_src.encode())[:18]}…`. Window {a.window} blocks.\n")
    out("| Step | Transaction |\n|---|---|")
    for what, tx in rows:
        out(f"| {what} | [{tx[:12]}…]({EXPLORER}{tx}) |")
    out("\n| Account | Change (τ, includes gas) |\n|---|---|")
    for r in start:
        out(f"| {r} | {end[r] - start[r]:+.6f} |")


if __name__ == "__main__":
    main()
