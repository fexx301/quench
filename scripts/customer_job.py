"""Customer job commands. New runs use v4. Legacy records stay pinned to their escrow.

Use quench v4-plan for read-only preflight. See docs/v4-migration.md for live
operator parameters, spending ceilings and the rollback procedure.
"""
import argparse
import collections
import hashlib
import json
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quench import build, chain, job, judge, observer, protocol, round as rnd, sandbox  # noqa: E402
from quench import anchor, v4_jobs  # noqa: E402

EXPLORER = anchor.EXPLORER

FEE, BOND = 30_000_000_000_000_000, 10_000_000_000_000_000   # 0.03 and 0.01 TAO
ESCROW_V3 = job.ESCROW_V3                                    # docs/escrow-deployments.md
DEAD = "0x000000000000000000000000000000000000dEaD"          # v2 only: an audit kill's bond went here (v3's auditKill burns it)
AUDIT_MARGIN = 10                                            # v2 only: the audit kill had to land inside the break window
AUDIT_WINDOW = 20                                            # v3: blocks after the break window for the pre-payout audit
KILL_MARGIN = 3                                              # stop break rounds this many blocks before kills close


def check(a) -> int:
    c_src, rust = Path(a.c).read_text(), Path(a.rust).read_text()
    examples = job.load_examples(Path(a.examples).read_text())
    tests = job.hidden_tests(c_src, examples, a.salt)
    c = build.compile_c(c_src)
    spread = collections.Counter(sandbox.run(c, d, cap).observable() for d, cap in tests)
    print(f"hidden tests: {len(tests)} ({len(examples)} customer examples + {len(tests) - len(examples)} seeded mutations)")
    print(f"C outputs across them ({len(spread)} distinct, most common): " + ", ".join(f"{o!r:.60} x{k}" for o, k in spread.most_common(8)))
    v, fail = job.run_tests(c_src, rust, tests)
    print(f"gate: {v.code}; hidden tests: {'FAILED ' + fail.detail if fail else 'all pass' if v.code == 'ACCEPTED' else 'not run'}")
    found = rnd.audit([{"id": "check", "task_id": "job", "rust": rust}], {"job": types.SimpleNamespace(c_src=c_src)},
                      a.salt, corpus=examples)
    print(f"audit: {'BROKE it with ' + str(found['check']) if found else 'found nothing'}")
    caught, compiled = job.mutation_score(c_src, rust, tests)
    print(f"mutation score: hidden tests catch {caught}/{compiled} compiling single-site mutants")
    return 0 if v.code == "ACCEPTED" and not fail and not found else 1


def note(m):
    print(time.strftime("%H:%M:%S"), m, file=sys.stderr, flush=True)


def url(n):  # same rule as the validator: miners on this host are reached over loopback
    return f"http://{'127.0.0.1' if n['ip'] == chain.lan_ip() else n['ip']}:{n['port']}"


def bond_field(job_id, idx, k):  # bonds(job, idx) -> (translator, rustHash, amount, acceptedAt, state)
    from escrow_job import call
    return call("bonds(uint256,uint256)(address,bytes32,uint256,uint64,uint8)", job_id, idx).split("\n")[k].split()[0]


def run(a) -> int:
    c_src = Path(a.c).read_text()
    examples = job.load_examples(Path(a.examples).read_text())
    rec_path = Path(a.record)
    prior = json.loads(rec_path.read_text()) if rec_path.exists() else None
    version, escrow = v4_jobs.route(prior, a.escrow)
    if version == 4:
        if a.mailbox:
            raise SystemExit("The legacy mailbox is v3-only. Supply an existing v3 record or explicit v3 escrow.")
        if prior is not None:
            raise SystemExit("A finished v4 record already exists. Use quench check-cert to verify it.")
        if not (a.roster and a.gas_budget_wei and a.confirm_testnet):
            raise SystemExit("New jobs require --roster, --gas-budget-wei and --confirm-testnet. "
                             "Run quench v4-plan first for a read-only check.")
        from scripts import v4_live
        return v4_live.run(a)
    if (Path(__file__).resolve().parents[1]/".cache"/"v4-migration"/rec_path.stem/"state.json").exists():
        raise SystemExit("An existing v4 journal cannot be resumed on v3.")
    if prior is None and version != 3:
        raise SystemExit("Only v3 is available for explicit rollback.")
    if a.roster or a.gas_budget_wei or a.control or a.funding or getattr(a, "external_validator", None):
        raise SystemExit("Do not pass v4 options to a legacy job.")
    if prior is not None and (prior.get("c_src") != c_src or
                              prior.get("examples") != [[d.hex(), cap] for d, cap in examples]):
        raise SystemExit("job material changed since posting")
    st = prior or {}
    import escrow_job
    from escrow_job import KEYS, bal, block, call, h, send
    escrow_job.ESCROW = escrow
    v3 = escrow_job.ESCROW.lower() in job.V3_ESCROWS
    st["quorum"] = int(call("quorum()(uint8)").split()[0]) if v3 else 1
    if a.mailbox:
        if {"validator", "validator_b"} & KEYS.keys():
            raise SystemExit("the independent driver must have only customer, translator and breaker EVM roles")
        if not a.mailbox.is_dir():
            raise SystemExit("create the shared mailbox before posting")
        observer.check_network()
        if escrow_job.ESCROW != observer.ESCROW or ("job" in st and "bond_txs" not in st):
            raise SystemExit("independent mode needs a new or previously independent quorum-2 job")
        st.setdefault("bond_txs", [])
    elif "bond_txs" in st:
        raise SystemExit("resume an independent job with --mailbox")
    voters = [] if a.mailbox else ["validator", "validator_b"][:st["quorum"]]

    def save():
        rec_path.parent.mkdir(parents=True, exist_ok=True)
        rec_path.write_text(json.dumps(st, indent=1))

    def step(what, tx):
        st.setdefault("txs", []).append([what, tx])
        save()
        note(f"{what}: {tx}")

    def attest(what, sig, *args):
        """Every validator votes; the escrow acts on the vote that reaches its quorum. A re-sent vote is a no-op."""
        if a.mailbox:
            proposal, data = observer.proposal_for(st, sig, args)
            votes = observer.collect(a.mailbox, proposal, data)
            for i, (uid, tx) in enumerate(votes, 1):
                if not any(t == tx for _, t in st["txs"]):
                    step(f"{what} (validator uid {uid}, vote {i} of 2)", tx)
            return
        for i, r in enumerate(voters):
            uid = call("validatorUid(address)(uint16)", KEYS[r]["address"]).split()[0]
            step(what if len(voters) == 1 else f"{what} (validator uid {uid}, vote {i + 1} of {len(voters)})", send(r, sig, *args))

    if "job" not in st:
        if bal("customer") < FEE / 1e18 + 0.002:
            raise SystemExit("customer key can't pay the fee: top it up first")
        # After a stop longer than the subnet's activity_cutoff, the chain marks the validator inactive
        # until the next epoch, and every accept/kill/audit vote reverts NotAValidator: don't bond into that.
        try:
            for r in voters:
                call("validatorUid(address)(uint16)", KEYS[r]["address"])
        except subprocess.CalledProcessError:
            raise SystemExit("the escrow doesn't see an active validator yet (inactive until the next epoch "
                             "after it sets weights): run this again then")
        code = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        job_id = int(call("jobCount()(uint256)").split()[0])
        st.update(kind="job", escrow=escrow_job.ESCROW, job=job_id, window=a.window, audit_window=AUDIT_WINDOW,
                  code=code, c_src=c_src, examples=[[d.hex(), cap] for d, cap in examples], bonds={})
        step(f"Customer posts job {job_id}: C sha256 {hashlib.sha256(c_src.encode()).hexdigest()[:16]}…, fee 0.03 τ, "
             f"break window {a.window} blocks, then an audit window of {AUDIT_WINDOW}",
             send("customer", "postJobWithAudit(bytes32,uint32,uint32,uint64)", h(c_src.encode()), a.window, AUDIT_WINDOW, 5000, value=FEE))
    job_id, tid = st["job"], f"job{st['job']}"
    sub = chain.connect("test")
    kp = chain.wallet("quench-ops", "validator").hotkey

    if "translations" not in st:
        nodes = [n for n in chain.neurons(sub, 692) if n["role"] == chain.ROLE_TRANSLATOR and n["ip"]]

        def ask_commit(n):
            try:
                c = protocol.call(url(n), "/commit", {"task_id": tid, "c_src": c_src}, kp, n["hotkey"], timeout=600).get("commit")
                return n, c if isinstance(c, str) and c else None
            except Exception as e:
                note(f"uid {n['uid']} /commit: {type(e).__name__} {e}")
                return n, None

        def ask_reveal(nc):
            n, c = nc
            try:
                r = protocol.call(url(n), "/reveal", {"task_id": tid}, kp, n["hotkey"], timeout=60).get("rust")
                return n["uid"], (r if isinstance(r, str) and r and protocol.commitment(r, n["hotkey"], tid) == c else None)
            except Exception as e:
                note(f"uid {n['uid']} /reveal: {type(e).__name__} {e}")
                return n["uid"], None

        # Strict commit-then-reveal barrier: all commits complete before any translator reveals.
        with ThreadPoolExecutor(len(nodes) or 1) as pool:
            committed = [(n, c) for n, c in pool.map(ask_commit, nodes) if c]
            got = dict(pool.map(ask_reveal, committed))
        st["asked"] = sorted(n["uid"] for n in nodes)
        st["translations"] = {str(u): r for u, r in got.items() if r}
        save()
        note(f"asked translators {st['asked']}; translations from {sorted(st['translations'])}")

    if "representatives" not in st and not st["bonds"]:
        digests = {}
        for uid, rust in st["translations"].items():
            _, wasm = judge.admit_translation(rust)
            if wasm is not None:
                digests[int(uid)] = hashlib.sha256(wasm).hexdigest()
        st["representatives"] = {str(u): str(v) for u, v in rnd.representatives(digests, tid).items()}
        st["duplicates"] = {u: st["translations"].pop(u) for u, v in st["representatives"].items() if u != v}
        save()

    for uid, rust in st["translations"].items():
        if uid not in st["bonds"]:
            idx = int(call("bondCount(uint256)(uint256)", job_id).split()[0])
            st["bonds"][uid] = {"idx": idx, "rust_sha256": hashlib.sha256(rust.encode()).hexdigest()}
            tx = send("translator", "bond(uint256,bytes32)", job_id, h(rust.encode()), value=BOND)
            if a.mailbox:
                st["bond_txs"].append(tx)
            step(f"Translator uid {uid}'s Rust bonded, 0.01 τ (bond {idx})", tx)

    if not st["bonds"]:
        raise SystemExit("no translator returned a bondable translation")
    if "salt" not in st:
        if a.mailbox:
            for attempt in range(20):
                try:
                    st["salt"] = observer.bond_salt(job_id, st["bond_txs"])
                    break
                except BlockingIOError:
                    time.sleep(3)
            else:
                raise TimeoutError("waiting for next EVM block, resume this job")
        else:
            n, bh = chain.wait_next_block(sub, max(block(), sub.block))
            st["salt"] = {"block": n, "hash": bh}
        save()
    salt = st["salt"]["hash"]
    tests = job.hidden_tests(c_src, examples, salt)
    if len(tests) < job.HIDDEN_TESTS:
        raise SystemExit("independent jobs require a full hidden-test set")
    for uid, b in st["bonds"].items():
        if "verdict" not in b:
            v, fail = job.run_tests(c_src, st["translations"][uid], tests)
            verdict = judge.SEMANTIC_DIVERGENCE_CAUGHT if fail else v.code
            ok = verdict == judge.ACCEPTED
            attest(f"Validator: uid {uid}'s Rust {'passes the safe-Rust gate and ' + str(len(tests)) + ' hidden tests' if ok else verdict}; "
                   f"{'accept opens its window' if ok else 'reject'}",
                   "accept(uint256,uint256)" if ok else "reject(uint256,uint256)", job_id, b["idx"])
            b["verdict"] = verdict  # recorded after every vote, so a resumed run re-sends the missing ones

    live = {u: b for u, b in st["bonds"].items() if b["verdict"] == judge.ACCEPTED}
    if not live:
        raise SystemExit("no translation was accepted; nothing to break")
    unkilled = [b for b in live.values() if "killed" not in b]
    opened = [int(bond_field(job_id, b["idx"], 3)) for b in (unkilled or live.values())]
    kill_end, end = min(opened) + st["window"], max(opened) + st["window"]  # kills only before the first window closes
    aw = st.get("audit_window", 0) if v3 else 0
    audit_end, end = kill_end + aw, end + aw  # v3: auditKill until window + auditWindow; close after it
    c_wasm = build.compile_c(c_src)
    while not st.get("audited") and block() < kill_end - (KILL_MARGIN if v3 else AUDIT_MARGIN):
        targets = {f"{job_id}:{u}": st["translations"][u] for u, b in live.items() if "killed" not in b}
        if not targets:
            break
        r_no = st["break_rounds"] = st.get("break_rounds", 0) + 1
        public, back = rnd.blind(targets, f"{salt}|{r_no}")
        breakers = [n for n in chain.neurons(sub, 692) if n["role"] == chain.ROLE_BREAKER and n["ip"] and str(n["uid"]) not in st["translations"] and str(n["uid"]) not in st.get("duplicates", {})]
        req = {"jobs": [{"task_id": tid, "c_src": c_src, "examples": st["examples"], "targets": public}], "budget_s": 10}

        def brk(n):
            try:
                return n["uid"], protocol.call(url(n), "/break", req, kp, n["hotkey"], timeout=10 * len(public) + 60).get("witnesses", [])
            except Exception as e:
                note(f"breaker uid {n['uid']}: {type(e).__name__} {e}")
                return n["uid"], []
        with ThreadPoolExecutor(len(breakers) or 1) as pool:
            answers = list(pool.map(brk, breakers))
        for buid, wits in answers:
            for wt in wits[:64]:
                target = back.get(str(wt.get("target")))
                u = target and target.split(":")[1]
                if not u or "killed" in live[u] or not isinstance(wt.get("hex"), str):
                    continue
                data, cap = bytes.fromhex(wt["hex"]), int(wt.get("cap", 0))
                v = judge.check_witness(c_wasm, judge.admit_translation(st["translations"][u])[1], data, cap)
                if v.code != judge.SEMANTIC_DIVERGENCE_CAUGHT:
                    continue
                attest(f"Breaker uid {buid} finds `{wt['hex']}` (cap {cap}) against uid {u}'s Rust; validator replays it "
                       f"({v.detail[:70]}) and attests the kill: the breaker takes the bond",
                       "kill(uint256,uint256,address,bytes,uint32)", job_id, live[u]["idx"], KEYS["breaker"]["address"], "0x" + wt["hex"], cap)
                live[u]["killed"] = {"by": f"breaker uid {buid}", "hex": wt["hex"], "cap": cap, "round": r_no}
        save()
        note(f"break round {r_no}: {sum(len(w) for _, w in answers)} witnesses from {len(answers)} breakers; block {block()}, kills until {kill_end}")
        time.sleep(20)

    if a.mailbox and not st.get("audited"):
        while block() < end - aw:
            time.sleep(3)
    if not st.get("audited"):
        survivors = [u for u, b in live.items() if "killed" not in b]
        found = rnd.audit([{"id": f"{job_id}:{u}", "task_id": tid, "rust": st["translations"][u]} for u in survivors],
                          {tid: types.SimpleNamespace(c_src=c_src)}, salt, corpus=examples)
        for eid, (hx, cap) in found.items():
            u = eid.split(":")[1]
            if block() >= (audit_end if v3 else kill_end):
                raise SystemExit(f"audit broke uid {u} too late to attest; the job must not be closed")
            what = f"Pre-payout audit breaks uid {u}'s Rust with `{hx}`; validator attests the kill and the bond is burned"
            if v3:
                attest(what, "auditKill(uint256,uint256,bytes,uint32)", job_id, live[u]["idx"], "0x" + hx, cap)
            else:
                step(what, send("validator", "kill(uint256,uint256,address,bytes,uint32)", job_id, live[u]["idx"], DEAD, "0x" + hx, cap))
            live[u]["killed"] = {"by": "audit", "hex": hx, "cap": cap}
        st["audited"] = {"survivors": survivors, "broke": sorted(found)}
        save()
        note(f"audit: {len(survivors)} survivors checked, broke {sorted(found) or 'none'}")

    while block() < end:
        time.sleep(6)
    if not st.get("closed"):
        assert st.get("audited"), "never close before the audit"
        step("Window closes; the job is closed: survivors get their bonds back and split the fee, 10% of the fee is staked into NetUID 692"
             + (" (credited; each payee withdraws)" if v3 else ""),
             send("customer", "close(uint256)", job_id))
        st["closed"] = True
    if v3:  # pull payments: every role collects what close(), kill() or reject() credited it
        for role in ("translator", "breaker", "customer"):
            owed = int(call("claimable(address)(uint256)", KEYS[role]["address"]).split()[0])
            if owed:
                step(f"{role.capitalize()} key withdraws {owed / 1e18:.4f} τ", send(role, "withdraw()"))
    for u, b in st["bonds"].items():
        b["state"] = ["Bonded", "Accepted", "Rejected", "Killed", "Survived", "Expired"][int(bond_field(job_id, b["idx"], 4))]
    save()
    note("bond states: " + ", ".join(f"uid {u} {b['state']}" for u, b in st["bonds"].items()))
    return 0


# the reference neurons on NetUID 692 (deploy/neurons.conf): translator1, translator_bd, translator_lookup
ROLES = {"1": "the LLM translator", "4": "staged backdoor adversary", "7": "staged lookup adversary"}


def report(a) -> int:
    st = json.loads(Path(a.record).read_text())
    out = print
    if st.get("kind") == "v4-job":
        from quench.v4_replay import offline
        out(f"# V4 testnet job {st['job']} · {Path(a.record).stem}")
        out(f"\n{offline(st)}. Gas including funding transfers was {st['gas_wei']} wei.\n")
        out("| Operation | Block | Receipt |\n|---|---:|---|")
        for name, entry in sorted(st["transactions"].items(), key=lambda pair:pair[1]["block"]):
            tx = entry["tx"]
            out(f"| {name} | {entry['block']} | [{tx[:12]}…]({EXPLORER}{tx}) |")
        out(f"\nVerify with `quench check-cert {a.record} --anchor`.")
        return 0
    if st.get("kind") == "v4":
        out(f"Recorded v4 trial job {st['job']}. Verify with `quench check-cert {a.record} --anchor`.")
        return 0
    out(f"# Escrow job {st['job']} on QuenchEscrow `{st['escrow']}` (Bittensor EVM testnet, chain 945)\n")
    out(f"**C:** {a.what}. sha256 `{hashlib.sha256(st['c_src'].encode()).hexdigest()}`, {len(st['c_src'].splitlines())} lines. "
        f"**Customer examples:** {len(st['examples'])}. **Hidden tests:** {job.HIDDEN_TESTS}, the examples plus seeded mutations, "
        f"salted by block {st['salt']['block']}. **Window:** {st['window']} blocks"
        f"{f', then an audit window of {aw} blocks' if (aw := st.get('audit_window')) else ''}. **Code:** `{st['code'][:12]}`.\n")
    if "bond_txs" in st:
        out("The driver published the bonded translations and proposed actions to a shared mailbox. "
            "Separate testnet voters supplied receipts. Each recorded action required two permitted votes. "
            "Distinct validator UIDs do not establish distinct owners.\n")
    else:
        out("How it ran: `scripts/customer_job.py` plays the customer and drives the escrow. The Rust came from the live translator "
        "miners over the subnet protocol (commit, then reveal), and the live breaker miners attacked it during the window. The miners are the subnet's reference neurons, all under one test coldkey (quench-ops): uid 1 is the LLM translator (`neurons/miner.py`); uid 4 is a staged backdoor adversary (`neurons/adversary.py`) that translates honestly, then plants a guard that returns a wrong value on a narrow input set; uid 7 is a staged lookup adversary that only submits the repo's reference when the C matches a family template. One test "
        "EVM key per role (customer, translator, breaker, validator) signed and received on behalf of the miners; the escrow runs "
        f"with quorum {st.get('quorum', 1)}" + (" (validators uid 0 and uid 3 each vote with their own linked EVM key; both belong to the subnet owner)" if st.get("quorum", 1) > 1 else "") + ". The translator miner can reuse cached responses "
        "for identical prompts.\n")
    out("| Step | Transaction |\n|---|---|")
    for what, tx in st["txs"]:
        out(f"| {what} | [{tx[:12]}…]({EXPLORER}{tx}) |")
    out("\n| Translator | Outcome |\n|---|---|")
    for u in st["asked"]:
        b = st["bonds"].get(str(u))
        role = f", {ROLES[str(u)]}" if str(u) in ROLES else ""
        if str(u) in st.get("duplicates", {}):
            out(f"| uid {u}{role} | same WASM as uid {st['representatives'][str(u)]}, no bond |")
        elif b is None:
            out(f"| uid {u}{role} | no translation returned |")
        elif "killed" in b:
            k = b["killed"]
            out(f"| uid {u}{role} | {b['state']}: broken by {k['by']} with `{k['hex']}` (cap {k['cap']}) |")
        else:
            out(f"| uid {u}{role} | {b['state']}: passed the gate and hidden tests, unbroken through the window and the audit |")
    out(f"\nBreak rounds: {st.get('break_rounds', 0)}. Audit: checked uid {', '.join(st['audited']['survivors']) or 'none'}, "
        f"broke {', '.join(st['audited']['broke']) or 'nothing'}.\n")
    out(f"Replay the survivor tests, audit and recorded kills with `python -m quench check-cert docs/jobs/{Path(a.record).name}` offline. "
        "Add `--anchor` to verify the escrow state and transaction receipts.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("c")
    c.add_argument("examples")
    c.add_argument("rust")
    c.add_argument("--salt", default="offline-check")
    r = sub.add_parser("run")
    r.add_argument("c")
    r.add_argument("examples")
    r.add_argument("--record", required=True, help="job record (state while running, evidence after)")
    r.add_argument("--mailbox", type=Path, help="delegate v3 votes to independent escrow-watch processes")
    r.add_argument("--window", type=int, default=60, help="break window in blocks (about 12 s each)")
    r.add_argument("--escrow", help="new jobs default to v4, existing records stay on their original escrow")
    from scripts.v4_live import options
    options(r, required=False)
    rp = sub.add_parser("report")
    rp.add_argument("record")
    rp.add_argument("--what", default="musl v1.2.5 fnmatch plus our C-locale glue ([examples/jobs/fnmatch](../../examples/jobs/fnmatch))")
    a = ap.parse_args()
    return {"check": check, "run": run, "report": report}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
