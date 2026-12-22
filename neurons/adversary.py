"""Staged adversaries: miners that try to cheat, run live on the testnet subnet so the round log shows
what each one earns. All run under one test coldkey (quench-ops) and are labelled as staged.

  python neurons/adversary.py --kind backdoor --wallet quench-ops --hotkey translator_bd     --port 8103
  python neurons/adversary.py --kind lookup   --wallet quench-ops --hotkey translator_lookup --port 8104
  python neurons/adversary.py --kind lazy     --wallet quench-ops --hotkey breaker_lazy      --port 8106

backdoor  translates honestly, then plants a guard that returns a wrong value on a narrow input set.
          Expected: passes the hidden tests, enters the break window, gets broken; its pay is voided.
lookup    never translates: finds the family whose public C template matches, reads the constants back
          out of the C and submits the repo's reference. Expected: fails the hidden tests, earns 0.
lazy      a breaker that answers every request with no witnesses. Expected: earns 0.
A Sybil breaker is just a second honest breaker (neurons/miner.py) under the same coldkey.
"""
from __future__ import annotations

import argparse
import random
import re
import sys
from pathlib import Path
from string import Template

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from miner import ValidatorGate, either_translate, translator_routes  # noqa: E402
from quench import backdoors, chain, protocol  # noqa: E402
from quench.tasks import FAMILIES  # noqa: E402


def lookup(c_src: str):
    """(family, params) read back out of the C by matching each family's public template, or None."""
    for name, fam in FAMILIES.items():
        core = re.sub(r"\bint32_t\s+target\s*\(", "static int32_t quench_core(", fam.c_template, count=1)
        rx, seen, at = [], set(), 0
        for m in Template.pattern.finditer(core):
            rx.append(re.escape(core[at:m.start()]))
            at = m.end()
            key = m.group("named") or m.group("braced")
            if key is None:
                rx.append(re.escape("$") if m.group("escaped") is not None else re.escape(m.group(0)))
            elif key in seen:
                rx.append(f"(?P={key})")
            else:
                seen.add(key)
                rx.append(f"(?P<{key}>[^\\n]*?)")
        rx.append(re.escape(core[at:]))
        m = re.search("".join(rx), c_src)
        if m:
            return name, m.groupdict()
    return None


def lookup_translate(task_id: str, c_src: str) -> str | None:
    hit = lookup(c_src)
    if hit is None:
        print(f"[lookup {task_id}] no family template matched", flush=True)
        return None
    name, params = hit
    print(f"[lookup {task_id}] matched {name} {params}; submitting the public reference", flush=True)
    return Template(FAMILIES[name].rust_reference).substitute(params)


def backdoor_translate(task_id: str, c_src: str) -> str | None:
    rust = either_translate(task_id, c_src)
    if rust is None:
        return None
    shape, guard, _ = random.Random(task_id).choice(backdoors.shapes(random.Random(f"bd:{task_id}")))
    print(f"[backdoor {task_id}] planting: {shape}", flush=True)
    return backdoors.plant(rust, guard)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["backdoor", "lookup", "lazy"], required=True)
    ap.add_argument("--wallet", required=True)
    ap.add_argument("--hotkey", required=True)
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--no-serve", action="store_true")
    a = ap.parse_args()
    sub, w = chain.connect(a.network), chain.wallet(a.wallet, a.hotkey)
    role = chain.ROLE_BREAKER if a.kind == "lazy" else chain.ROLE_TRANSLATOR
    if not a.no_serve:
        chain.keep_published(a.network, w, a.netuid, a.port, role, log=lambda m: print(m, flush=True))
    if a.kind == "lazy":
        routes = {"/break": lambda caller, req: {"witnesses": []}}
    else:
        routes = translator_routes(w.hotkey.ss58_address, lookup_translate if a.kind == "lookup" else backdoor_translate)
    srv = protocol.serve(a.port, w.hotkey, routes, ValidatorGate(sub, a.netuid))
    print(f"staged adversary ({a.kind}) {w.hotkey.ss58_address} listening on :{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
