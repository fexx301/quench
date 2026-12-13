"""One-shot LLM translations of real upstream C, run through Quench's checks.

For each C target and model: one chat call (Quench's translation contract plus the C, temperature 0,
no repair loop), then the safe-Rust gate, the target's unit tests (the customer examples; inet_pton:
16 typical addresses), 400 hidden tests, the two breaker tiers at the live per-target budget (the
symbolic executor for 5 s and native fuzzing for 10 s, run separately to see which finds what), and
the pre-payout audit. A divergence counts only where the C is defined on the input.

Model replies are recorded under recordings/llm, so a rerun replays them without a key.

  python scripts/one_shot.py > docs/one-shot.md
"""
import multiprocessing
import os
import sys
import time
import types
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from quench import build, fuzz, harvest, job, judge, sandbox, translate  # noqa: E402
from quench import round as rnd  # noqa: E402
from quench.tasks import make_task  # noqa: E402

MODELS = ["anthropic/claude-haiku-5.5", "deepseek/deepseek-v4.1-flash-1017", "qwen/qwen4-35b-a3b",
          "mistralai/mistral-large-4-0", "z-ai/glm-5.3-flashx", "x-ai/grok-4.7"]
INET = [(0, "127.0.0.1"), (0, "192.168.1.1"), (0, "10.0.0.255"), (0, "0.0.0.0"), (0, "255.255.255.255"),
        (0, "1.2.3"), (0, "256.1.1.1"), (0, "01.2.3.4"), (1, "::1"), (1, "::"), (1, "fe80::1"),
        (1, "2001:db8::8a2e:370:7334"), (1, "::ffff:192.0.2.1"), (1, "1:2:3:4:5:6:7:8"), (1, "1::2::3"), (1, ":1::")]
REPLY_S = 900  # all replies are fetched in parallel; one that takes longer counts as no reply


def targets():
    for name in ("fnmatch", "dn_comp"):
        d = ROOT / "examples" / "jobs" / name
        yield name, (d / "job.c").read_text(), job.load_examples((d / "examples.txt").read_text())
    yield "inet_pton", make_task("inet_pton", 0, staged=False).c_src, [(bytes([f]) + t.encode(), 16) for f, t in INET]


def one_shot(model: str, c_src: str) -> str:
    os.environ["QUENCH_LLM_MODEL"] = model  # _chat reads it per call
    os.environ.setdefault("QUENCH_LLM_MAX_TOKENS", "16000")
    return translate._extract(translate._chat([
        {"role": "system", "content": translate.CONTRACT},
        {"role": "user", "content": f"Translate this C:\n```c\n{c_src}\n```"}]))  # the same first message translate() sends


def one_shot_reply(model: str, c_src: str) -> str:
    """one_shot in a worker process: errors come back as plain text (an HTTPError holds an unpicklable socket)."""
    try:
        return one_shot(model, c_src)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read()[:300].decode(errors='replace')}") from None
    except Exception as e:
        raise RuntimeError(f"{type(e).__name__}: {e}") from None


def fetch(ts):
    """Every (target, model) reply at once, one process each: one_shot sets the model in its own environment."""
    pool = multiprocessing.Pool(len(ts) * len(MODELS))
    jobs = {(name, m): pool.apply_async(one_shot_reply, (m, c_src)) for name, c_src, _ in ts for m in MODELS}
    end, out = time.time() + REPLY_S, {}
    for k, j in jobs.items():
        try:
            out[k] = j.get(timeout=max(0.0, end - time.time()))
        except multiprocessing.TimeoutError:
            out[k] = TimeoutError(f"no reply within {REPLY_S // 60} min")
        except Exception as e:  # a provider error is a result too, never a silent skip
            out[k] = e
    pool.terminate()
    return out


def divergences(c_run, r_run, tests):
    bad = []
    for d, cap in tests:
        c_out = c_run.run(d, cap)
        if not c_out.trapped and judge.compare_outcomes(c_out, r_run.run(d, cap)).code == judge.SEMANTIC_DIVERGENCE_CAUGHT:
            bad.append((d, cap))
    return bad


def kill(c_wasm, wasm, hit):
    """A tier's hit counts only if it replays as a divergence on an input where the C is defined."""
    if hit is None:
        return None
    v = judge.check_witness(c_wasm, wasm, hit[0], hit[1])
    return (hit, v.detail) if v.code == judge.SEMANTIC_DIVERGENCE_CAUGHT else None


def main():
    rows, caught = [], []
    ts = list(targets())
    replies = fetch(ts)
    for name, c_src, examples in ts:
        c_wasm = build.compile_c(c_src)
        c_run = sandbox.Runner(c_wasm)
        tests = job.hidden_tests(c_src, examples, "one-shot")
        for model in MODELS:
            t0 = time.time()
            rust = replies[(name, model)]
            if isinstance(rust, Exception):
                rows.append([name, model, f"no reply ({type(rust).__name__})"] + ["–"] * 5)
                print(f"{name} {model}: {type(rust).__name__} {rust}", file=sys.stderr, flush=True)
                continue
            v, wasm = judge.admit_translation(rust)
            if wasm is None:
                rows.append([name, model, v.code] + ["–"] * 5)
                print(f"{name} {model}: gate {v.code}", file=sys.stderr, flush=True)
                continue
            r_run = sandbox.Runner(wasm)
            unit_bad = divergences(c_run, r_run, examples)
            hid_bad = divergences(c_run, r_run, tests)
            sym = kill(c_wasm, wasm, harvest.find(c_wasm, wasm, rust, examples, budget_s=5, use_lock=False))
            fz = kill(c_wasm, wasm, fuzz.find_divergence(c_wasm, wasm, budget_s=10, seed=1, corpus=examples,
                                                         tokens=fuzz.constants(wasm, rust)))
            aud = rnd.audit([{"id": "x", "task_id": "job", "rust": rust}],
                            {"job": types.SimpleNamespace(c_src=c_src)}, "one-shot", corpus=examples).get("x")
            aud = kill(c_wasm, wasm, aud) if aud else None
            unit_ok = not unit_bad
            rows.append([name, model, "compiles, safe", f"{len(examples) - len(unit_bad)}/{len(examples)}",
                         f"{len(tests) - len(hid_bad)}/{len(tests)}",
                         "found one" if sym else "nothing", "found one" if fz else "nothing", "found one" if aud else "nothing"])
            if unit_ok and (hid_bad or sym or fz or aud):
                (d, cap), detail = (hid_bad[0], judge.check_witness(c_wasm, wasm, *hid_bad[0]).detail) if hid_bad else (sym or fz or aud)
                caught.append((name, model, d, cap, detail))
            print(f"{name} {model}: unit {len(unit_bad)} bad, hidden {len(hid_bad)} bad, sym {bool(sym)}, fuzz {bool(fz)}, "
                  f"audit {bool(aud)} ({time.time() - t0:.0f}s)", file=sys.stderr, flush=True)

    print("# One-shot LLM translations of real upstream C\n")
    print("Each model got one request: Quench's translation contract plus the C, at temperature 0, with no "
          "repair loop. That is what a team gets by pasting the C into a model. Each reply then went through "
          "Quench's checks. Unit tests are the job's customer examples (inet_pton: 16 typical addresses); "
          "hidden tests are 400 inputs seeded from them; the symbolic tier ran 5 s and native fuzzing 10 s, "
          "separately; the audit is the validator's pre-payout audit. A divergence counts only where the C is "
          "defined. Replies are recorded in `recordings/llm`; `python scripts/one_shot.py` replays them.\n")
    print("| C | model | gate | unit tests pass | hidden tests pass | symbolic | fuzzing | audit |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    print(f"\n**Passed the gate and every unit test, yet caught:** {len(caught)} of "
          f"{sum(1 for r in rows if r[3] != '–')} compiling translations.\n")
    for name, model, d, cap, detail in caught:
        print(f"* {name}, {model}: input `{d.hex()}` (cap {cap}): {detail[:300]}")


if __name__ == "__main__":
    main()
