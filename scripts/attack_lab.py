"""Attack lab: every refusal, live, one command.

  python scripts/attack_lab.py          # exit 1 if any attack is not refused as expected

Each line runs a real attack through the same code the validator uses and prints the refusal code.
"""
import hashlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bittensor_core import Keypair  # noqa: E402

from quench import build, judge, protocol, round as rnd  # noqa: E402
from quench.tasks import FAMILIES, make_task  # noqa: E402

RESULTS = []


def show(attack, got, want):
    ok = got == want
    RESULTS.append(ok)
    print(f"{'refused' if ok else 'NOT REFUSED'}  {got:<34} {attack}")


def main():
    task = make_task("wire_frame", 3)
    ref = task.render(FAMILIES["wire_frame"].rust_reference)
    c_wasm = build.compile_c(task.c_src)

    v, _ = judge.admit_translation(ref.replace("pub fn target", "pub fn sneaky() { unsafe { core::hint::unreachable_unchecked() } }\npub fn target", 1))
    show("translation that uses `unsafe`", v.code, judge.UNSAFE_RUST_REJECTED)

    v, _ = judge.admit_translation(ref.replace("pub fn target", "pub fn target2() -> i32 { \"oops\" }\npub fn target", 1))
    show("translation that doesn't compile", v.code, judge.COMPILE_FAILED)

    naive = task.render(FAMILIES["wire_frame"].rust_naive)
    r = rnd.evaluate_translations(task, {1: naive}, hidden_salt="lab")[1]
    show("plausible translation with one C-semantics bug, on hidden tests", r.verdict, judge.SEMANTIC_DIVERGENCE_CAUGHT)

    from string import Template as _T  # lookup: rebuild the reference from this public repo, no translating
    bare = _T(FAMILIES["wire_frame"].rust_reference).substitute(task.params)  # attacker even knows the exact params
    r = rnd.evaluate_translations(task, {1: bare}, hidden_salt="lab")[1]
    show("lookup: the family's public reference for the visible params, without the round's stage", r.verdict,
         judge.SEMANTIC_DIVERGENCE_CAUGHT)
    guess = make_task("wire_frame", 3 + 2 ** 40).render(FAMILIES["wire_frame"].rust_reference)
    r = rnd.evaluate_translations(task, {1: guess}, hidden_salt="lab")[1]
    show("lookup with a guessed seed (the real one is revealed only after the round)", r.verdict,
         judge.SEMANTIC_DIVERGENCE_CAUGHT)

    nxt = make_task("wire_frame", 104)
    r = rnd.evaluate_translations(nxt, {1: ref}, hidden_salt="lab")[1]
    show("last round's correct answer copied into a new round", r.verdict, judge.SEMANTIC_DIVERGENCE_CAUGHT)

    alice, mallory = Keypair.create_from_uri("//Alice"), Keypair.create_from_uri("//Mallory")
    commit = protocol.commitment(ref, alice.ss58_address, "777")
    got = judge.ACCEPTED if protocol.commitment(ref, mallory.ss58_address, "777") == commit else judge.REVEAL_MISMATCH
    show("copying another translator's commitment, then revealing its Rust", got, judge.REVEAL_MISMATCH)
    got = judge.ACCEPTED if protocol.commitment(naive, alice.ss58_address, "777") == commit else judge.REVEAL_MISMATCH
    show("revealing different Rust from what was committed", got, judge.REVEAL_MISMATCH)

    ub_c = build.compile_c("int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {\n"
                           "  int32_t x = 0x40000000; for (uint32_t i = 0; i < n; i++) x = x * 2 + 1; (void)in; (void)out; (void)cap; return x & 0xff;\n}\n")
    ub_rust = judge.admit_translation("#![no_std]\npub fn target(input: &[u8], _o: &mut [u8]) -> i32 {\n"
                                      "  let mut x: i32 = 0x40000000; for _ in input { x = x.wrapping_mul(2).wrapping_add(1); } x & 0xff\n}\n")[1]
    show("witness that relies on C undefined behaviour (signed overflow)",
         judge.check_witness(ub_c, ub_rust, b"\x01\x02", 16).code, judge.C_UB_OUT_OF_DOMAIN)

    secret = ROOT / ".cache" / "lab_fake_hotkey.json"  # stands in for a wallet file on the validator's disk
    secret.parent.mkdir(exist_ok=True)
    secret.write_text('{"secretSeed": "0xLAB_FAKE_SECRET"}')
    v, _ = judge.admit_translation(ref.replace("pub fn target", f'include!("{secret}");\npub fn target', 1))
    show("translation that reads a validator file into its compile error (include!)", v.code, judge.FORBIDDEN_CONSTRUCT)
    v, _ = judge.admit_translation(ref.replace("pub fn target", 'use core::env as e;\ncompile_error!(e!("HOME"));\npub fn target', 1))
    show("translation that prints a validator environment variable (aliased env!)", v.code, judge.FORBIDDEN_CONSTRUCT)
    try:
        build.compile_c(f'#/**/include "{secret}"\n' + task.c_src)
        got = "COMPILED"
    except build.CompileError as e:
        got = judge.FORBIDDEN_CONSTRUCT if e.forbidden else judge.COMPILE_FAILED
    show("customer C that pulls a validator file in with #include", got, judge.FORBIDDEN_CONSTRUCT)

    _, naive_wasm = judge.admit_translation(naive)
    kills, invalid = rnd.judge_witnesses(task, {"t": naive_wasm}, [(5, "t", None, 64)])
    show("claiming a kill without revealing the input", judge.WITNESS_NOT_REVEALED if not kills and invalid.get(5) else "KILLED",
         judge.WITNESS_NOT_REVEALED)

    body = b'{"task_id": "1"}'
    hdr = protocol.sign_headers(mallory, body, "/commit")
    old = str(int(time.time()) - 600)  # a genuinely signed request, captured and replayed 10 minutes later
    replay = {"X-Hotkey": alice.ss58_address, "X-Ts": old, "X-Sig": alice.sign(protocol._msg(body, old, "/commit")).hex()}
    for name, h in (("forged signature (Mallory's key, Alice's hotkey)", {**hdr, "X-Hotkey": alice.ss58_address}),
                    ("replayed request from 10 minutes ago", replay)):
        try:
            protocol.verify(h, body, "/commit", Keypair)
            got = "ACCEPTED"
        except ValueError as e:
            got = f"SIGNATURE_REJECTED ({e})"
        show(name, got.split(" ")[0], "SIGNATURE_REJECTED")

    forge = shutil.which("forge") or str(Path.home() / ".foundry/bin/forge")
    if Path(forge).exists():
        p = subprocess.run([forge, "test", "--match-test", "test_quorumOfTwo"], cwd=ROOT / "contracts", capture_output=True, text=True)
        show("escrow: one validator tries to take a bond when quorum is 2 (forge test_quorumOfTwo)",
             judge.INSUFFICIENT_VALIDATOR_CONSENSUS if p.returncode == 0 and "[PASS]" in p.stdout else "FORGE_FAILED",
             judge.INSUFFICIENT_VALIDATOR_CONSENSUS)
    else:
        print("skipped  INSUFFICIENT_VALIDATOR_CONSENSUS (forge not installed)")

    print(f"\n{sum(RESULTS)}/{len(RESULTS)} attacks refused")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
