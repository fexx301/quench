"""Translator strategy: LLM proposes Rust; the compiler and a self-run differential fuzzer push back.

Provider-agnostic: any OpenAI-compatible chat endpoint (OpenAI, OpenRouter, LM Studio, Ollama).
Set QUENCH_LLM_BASE (default https://openrouter.ai/api/v1), QUENCH_LLM_KEY (falls back to
OPENAI_API_KEY) and QUENCH_LLM_MODEL (default anthropic/claude-haiku-5.5). Every model response is recorded under
recordings/llm/<prompt sha>.json, so runs can be replayed without a key (QUENCH_LLM_REPLAY=1).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import build, fuzz, judge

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


def _chat(messages: list[dict]) -> str:
    key = hashlib.sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()
    path = REC / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())["content"]
    if os.environ.get("QUENCH_LLM_REPLAY"):
        raise RuntimeError("no recording for this prompt (replay mode)")
    base = os.environ.get("QUENCH_LLM_BASE", "https://openrouter.ai/api/v1").rstrip("/")
    api_key = os.environ.get("QUENCH_LLM_KEY") or os.environ.get("OPENAI_API_KEY", "")
    model = os.environ.get("QUENCH_LLM_MODEL", "anthropic/claude-haiku-5.5")
    req = urllib.request.Request(base + "/chat/completions", method="POST",
                                 data=json.dumps({"model": model, "messages": messages, "temperature": 0}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
    for wait in (5, 15, 45, 120, None):  # back off on rate limits and provider hiccups
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                content = json.load(r)["choices"][0]["message"]["content"]
            break
        except urllib.error.HTTPError as e:
            if wait is None or e.code not in (429, 500, 502, 503, 529):
                raise
            time.sleep(wait)
    REC.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"model": model, "base": base, "at": int(time.time()), "content": content}))
    return content


def _extract(text: str) -> str:
    m = re.search(r"```rust\s*(.*?)```", text, re.S) or re.search(r"```\s*(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def translate(c_src: str, attempts: int = 4, fuzz_s: float = 8.0, log=print) -> str | None:
    """Return Rust that compiles and survived self-fuzzing, or the last compiling attempt."""
    c_wasm = build.compile_c(c_src)
    messages = [{"role": "system", "content": CONTRACT},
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
        hit = fuzz.find_divergence(c_wasm, wasm, budget_s=fuzz_s, seed=i)
        if hit is None:
            log(f"attempt {i + 1}: compiles, no divergence found in {fuzz_s}s")
            return rust
        data, cap = hit
        got = judge.check_witness(c_wasm, wasm, data, cap)
        log(f"attempt {i + 1}: divergence on {data.hex()} cap={cap}")
        messages.append({"role": "user", "content":
                         f"Your version differs from C on input={data.hex()} (hex), cap={cap}: {got.detail}. "
                         "Find the semantic difference and fix it."})
    return last_ok
