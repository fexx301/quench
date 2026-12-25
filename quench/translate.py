"""Translator strategy: LLM proposes Rust; the compiler, symbolic tier, and differential fuzzer push back.

Provider-agnostic: any OpenAI-compatible chat endpoint (OpenAI, OpenRouter, LM Studio, Ollama).
Set QUENCH_LLM_BASE (default https://openrouter.ai/api/v1), QUENCH_LLM_KEY (falls back to
OPENAI_API_KEY) and QUENCH_LLM_MODEL (default anthropic/claude-haiku-5.5). Every model response is recorded under
recordings/llm/<key>.json, keyed by (model, base, messages), so switching models never silently
replays stale recordings from a different model.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import build, fuzz, harvest, judge, spend

REC = Path(__file__).resolve().parent.parent / "recordings" / "llm"
CONTRACT = """You translate a C function into safe Rust.
Rules:
- Output ONE ```rust code block and nothing else.
- Start with #![no_std]. No unsafe, no extern crates, no std.
- Define exactly: pub fn target(input: &[u8], out: &mut [u8]) -> i32
  It mirrors the C `int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)`:
  input = in[0..n], out = out[0..cap]. Return the same value C returns and write the same bytes.
- Match C semantics exactly, including integer promotion, signed vs logical shifts, wrapping
  unsigned arithmetic, and every early return. Where C has undefined behaviour (signed overflow),
  you may panic."""


RUST_HINTS = """
- Before replying, check Rust types. Use usize for slice indices, lengths and ranges,
  explicit casts at u32 boundaries, b'x' for byte literals and 1u32 instead of C's 1u.
- Mark reassigned bindings mut. Avoid conflicting borrows. Use core and fixed-size arrays.
- Use wrapping_add, wrapping_sub and wrapping_mul on unsigned values. Preserve C's casts.
- Translate the entire target including the final transformation. Do not add a main function."""


def system_prompt():
    return CONTRACT + (RUST_HINTS if os.getenv("QUENCH_LLM_RUST_HINTS") == "1" else "")


def _chat(messages: list[dict]) -> str:
    base = os.environ.get("QUENCH_LLM_BASE", "https://openrouter.ai/api/v1").rstrip("/")
    model = os.environ.get("QUENCH_LLM_MODEL", "anthropic/claude-haiku-5.5")
    identity = {"model": model, "base": base, "messages": messages}
    # Leave repairs at the model default. A lower first-pass effort can reserve
    # more of the output window for the translation itself.
    if os.getenv("QUENCH_LLM_DIRECT") == "1":
        identity["reasoning"] = {"enabled": False}
    elif (os.getenv("QUENCH_HAIKU_LOW_FIRST") == "1"
          and model == "anthropic/claude-haiku-5.5"
          and base == "https://openrouter.ai/api/v1" and len(messages) == 2):
        identity["reasoning"] = {"effort": "low"}
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    path = REC / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())["content"]
    # Legacy recording lookup (keyed by messages only) if the stored recording matches the active model
    legacy_key = hashlib.sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()
    legacy_path = REC / f"{legacy_key}.json"
    if "reasoning" not in identity and legacy_path.exists():
        rec = json.loads(legacy_path.read_text())
        if rec.get("model") == model or os.environ.get("QUENCH_LLM_REPLAY"):
            return rec["content"]
    if os.environ.get("QUENCH_LLM_REPLAY"):
        raise RuntimeError("no recording for this prompt (replay mode)")
    # The two local translators can miss the cache simultaneously. Keep lock
    # files separate from atomic cache replacements and bound their number.
    REC.mkdir(parents=True, exist_ok=True)
    with (REC / f".inference-{key[:3]}.tmp").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            return json.loads(path.read_text())["content"]
        return _request(messages, base, model, path, identity.get("reasoning"))


def _request(messages: list[dict], base: str, model: str, path: Path, reasoning=None) -> str:
    api_key = os.environ.get("QUENCH_LLM_KEY") or os.environ.get("OPENAI_API_KEY", "")
    body = {"model": model, "messages": messages, "temperature": 0}
    if reasoning is not None:
        body["reasoning"] = reasoning
    if os.environ.get("QUENCH_LLM_MAX_TOKENS"):  # caps a reply's cost and the provider's up-front reservation
        body["max_tokens"] = int(os.environ["QUENCH_LLM_MAX_TOKENS"])
    budget = spend.Budget.configured()
    maximum = spend.constrain(body, base) if budget else None
    req = urllib.request.Request(base + "/chat/completions", method="POST",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
    for wait in ((None,) if budget else (5, 15, 45, 120, None)):
        if budget:
            ticket = budget.reserve(model, maximum)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                response = json.load(r)
                if budget:
                    budget.settle(ticket, (response.get("usage") or {}).get("cost"))
                content = response["choices"][0]["message"]["content"]
            break
        except urllib.error.HTTPError as e:
            if wait is None or e.code not in (429, 500, 502, 503, 529):
                raise
            time.sleep(wait)
    if not content:  # e.g. a reasoning model that spent its output on thinking: never record it, or it replays forever
        raise RuntimeError(f"empty reply from {model}")
    usage = response.get("usage") or {}
    metrics = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "cost")
               if isinstance(usage.get(k), (int, float))}
    details = usage.get("completion_tokens_details") or {}
    if isinstance(details.get("reasoning_tokens"), int):
        metrics["reasoning_tokens"] = details["reasoning_tokens"]
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.json.tmp")
    tmp.write_text(json.dumps({"model": model, "base": base, "at": int(time.time()),
                               "content": content, "usage": metrics, "reasoning": reasoning,
                               "finish_reason": response["choices"][0].get("finish_reason")}))
    os.replace(tmp, path)
    return content


def _extract(text: str) -> str:
    m = re.search(r"```rust\s*(.*?)```", text, re.S) or re.search(r"```\s*(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def translate(c_src: str, attempts: int = 4, fuzz_s: float = 8.0, log=print,
              careful: bool = False, examples=()) -> str | None:
    """Return Rust that compiles and survived symbolic + dictionary self-fuzzing, or the last compiling attempt.
    `careful`, for live miners, fuzzes from three seeds instead of one and returns None rather than Rust it knows is wrong.
    A job's `examples` show the fuzzer what its inputs look like."""
    c_wasm = build.compile_c(c_src)
    c_tokens = fuzz.constants(c_wasm, c_src)
    messages = [{"role": "system", "content": system_prompt()},
                {"role": "user", "content": f"Translate this C:\n```c\n{c_src}\n```"}]
    last_ok = None
    for i in range(attempts):
        rust = _extract(_chat(messages))
        messages.append({"role": "assistant", "content": f"```rust\n{rust}\n```"})
        v, wasm = judge.admit_translation(rust)
        if wasm is None:
            log(f"attempt {i + 1}: {v.code}")
            messages.append({"role": "user", "content": f"rustc rejected it ({v.code}):\n{v.detail[-1500:]}\nFix it."})
            continue
        last_ok = rust
        tokens = sorted(set(c_tokens) | set(fuzz.constants(wasm, rust)))
        hit = (
            harvest.find(c_wasm, wasm, rust, list(examples) or [(b"", 64), (b"\x00" * 16, 256)], budget_s=min(2.0, fuzz_s / 3))
            or next(filter(None, (fuzz.find_divergence(c_wasm, wasm, budget_s=fuzz_s, seed=i + 100 * k, corpus=list(examples), tokens=tokens)
                                  for k in range(3 if careful else 1))), None)
        )
        if hit is None:
            log(f"attempt {i + 1}: compiles, no divergence found in {fuzz_s * (3 if careful else 1)}s")
            return rust
        data, cap = hit
        got = judge.check_witness(c_wasm, wasm, data, cap)
        log(f"attempt {i + 1}: divergence on {data.hex()} cap={cap}")
        messages.append({"role": "user", "content":
                         f"Your version differs from C on input={data.hex()} (hex), cap={cap}: {got.detail}. "
                         "Find the semantic difference and fix it."})
    return None if careful else last_ok
