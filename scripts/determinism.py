"""Two validators, N rounds, byte-identical results.

Runs the validator's scoring pipeline (hidden tests, canary, blinding, witness judging, pre-payout
audit, break-window settlement) offline for N rounds in two separate Python processes with different hash seeds, then
compares the SHA-256 of every round's scored record. Translators are the family reference and naive
fixtures, plus uid 3, a backdoored reference whose breaker hides the bug (so only the audit can catch
it); the breaker is the real miner logic (symbolic tier + fuzzing) with a fixed seed. It also proves uid 1's
translation, and the hash of that proof is part of the record.

  python scripts/determinism.py [rounds]       # exit 1 on any difference
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def rounds(n: int) -> list[str]:
    import random
    from quench import backdoors, fuzz, harvest, judge, prove, round as rnd
    from quench.tasks import FAMILIES, hidden_inputs, make_task
    fams, pending, out = sorted(FAMILIES), [], []
    for r in range(n):
        salt = hashlib.sha256(f"block:{r}".encode()).hexdigest()
        task = make_task(fams[r % len(fams)], 1000 + r)
        ref = task.render(FAMILIES[task.family].rust_reference)
        subs = {1: ref, 2: task.render(FAMILIES[task.family].rust_naive),
                3: backdoors.plant(ref, backdoors.heldout2(random.Random(f"det:{r}"))[0][1])}
        res = rnd.evaluate_translations(task, subs, hidden_salt=salt)
        for u, t in res.items():
            if t.survived_hidden:
                pending.append({"id": f"{r}:{u}", "uid": u, "age": 0, "task_id": str(r), "family": task.family,
                                "seed": task.seed, "rust": subs[u], "quality": t.quality["quality"], "part": .5, "proven": 0})
        sources = {p["id"]: p["rust"] for p in pending if p["task_id"] == str(r)}
        canary_src, _ = rnd.canary(task, salt, base_src=subs[1])
        sources[rnd.CANARY_ID] = canary_src
        public, back = rnd.blind(sources, salt)
        c = judge.build.compile_c(task.c_src)
        corpus = hidden_inputs(task, 64, salt=f"breaker:{r}")
        wits = []
        for pid, src in public.items():
            if back[pid].endswith(":3"):
                continue                                    # uid 3's coalition breaker withholds its find
            _, wasm = judge.admit_translation(src)
            hit = harvest.find(c, wasm, src, corpus, rlimit=rnd.AUDIT_RLIMIT) or fuzz.find_divergence(
                c, wasm, budget_s=1e9, seed=7, corpus=corpus, tokens=fuzz.constants(wasm, src), max_execs=3000)
            if hit:
                wits.append((9, back[pid], hit[0].hex(), hit[1]))
        wasm = {k: judge.admit_translation(s)[1] for k, s in sources.items()}
        kills, invalid = rnd.judge_witnesses(task, wasm, wits)
        best = prove.climb(c, res[1].wasm, rnd.RUNGS, examples=corpus, seconds=600, effort=30, gates=rnd.AUDIT_GATES)[0]
        digest = hashlib.sha256(best["proof"]).hexdigest() if best else ""
        proofs, false = rnd.judge_proofs({f"{r}:1": c}, {f"{r}:1": res[1].wasm}, {}, [(9, f"{r}:1", best["bytes"], digest)] if best else [],
                                         lambda *_: best["proof"], salt)
        for p in proofs.values():
            del p["proof"]
        ripe = rnd.due(pending, kills, True, window=2)
        audited = rnd.audit(ripe, {e["task_id"]: make_task(e["family"], e["seed"]) for e in ripe}, salt)
        scores, pending[:], matured = rnd.settle(pending, kills, [9], window=2, audited=set(audited), proofs=proofs)
        scores = rnd.burn(scores, 0)
        rec = {"round": r, "family": task.family, "verdicts": {u: [t.verdict, t.survived_hidden] for u, t in res.items()},
               "canary": hashlib.sha256(canary_src.encode()).hexdigest(), "witnesses": wits, "kills": kills,
               "invalid": invalid, "scores": scores, "matured": [m["id"] for m in matured], "audited": audited,
               "proofs": proofs, "false_proofs": false}
        if os.environ.get("QUENCH_DET_DUMP"):
            print(json.dumps(rec, sort_keys=True), file=sys.stderr)
        out.append([hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest(), len(kills), len(matured),
                    len(audited)])
    return out


def main():
    if os.environ.get("QUENCH_DET_CHILD"):
        print(json.dumps(rounds(int(sys.argv[1]))))
        return 0
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    runs = []
    for hs in ("1", "4242"):
        env = {**os.environ, "QUENCH_DET_CHILD": "1", "PYTHONHASHSEED": hs}
        runs.append(json.loads(subprocess.check_output([sys.executable, __file__, str(n)], env=env, text=True)))
    for r, (a, b) in enumerate(zip(*runs)):
        print(f"round {r}: validator A {a[0][:16]}  validator B {b[0][:16]}  {'identical' if a == b else 'DIFFERENT'}"
              f"  ({a[1]} kills, {a[2]} matured, {a[3]} broken by the audit)")
    same = runs[0] == runs[1]
    print(f"{n} rounds: {'byte-identical' if same else 'DIFFERENT'}")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
