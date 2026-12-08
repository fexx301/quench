"""Run a compiled module on one input in a fresh, import-free, fuel-metered wasmtime store."""
from __future__ import annotations

from dataclasses import dataclass

import wasmtime

FUEL_LIMIT = 50_000_000
_ENGINE: wasmtime.Engine | None = None
_MODULES: dict[bytes, wasmtime.Module] = {}


@dataclass(frozen=True)
class Outcome:
    trapped: bool
    out_of_fuel: bool
    rc: int | None
    output: bytes
    fuel: int

    def observable(self):
        """What two programs must agree on: trap or (rc, output)."""
        return ("trap",) if self.trapped else (self.rc, self.output)


def _engine() -> wasmtime.Engine:
    global _ENGINE
    if _ENGINE is None:
        cfg = wasmtime.Config()
        cfg.consume_fuel = True
        _ENGINE = wasmtime.Engine(cfg)
    return _ENGINE


def run(wasm: bytes, data: bytes, cap: int = 4096, fuel: int = FUEL_LIMIT) -> Outcome:
    if len(data) > 4096:
        raise ValueError("input over 4096 bytes")
    engine = _engine()
    module = _MODULES.get(wasm)
    if module is None:
        module = _MODULES[wasm] = wasmtime.Module(engine, wasm)
    store = wasmtime.Store(engine)
    store.set_fuel(fuel)
    ex = wasmtime.Instance(store, module, []).exports(store)  # no imports: no host access
    mem = ex["memory"]
    mem.write(store, data, ex["in_ptr"](store))
    try:
        rc = ex["run_case"](store, len(data), cap)
    except wasmtime.Trap as e:
        used = fuel - store.get_fuel()
        return Outcome(True, "fuel" in str(e).lower() or used >= fuel, None, b"", used)
    used = fuel - store.get_fuel()
    out = b""
    if rc > 0:
        p = ex["out_ptr"](store)
        out = bytes(mem.read(store, p, p + min(rc, cap)))
    return Outcome(False, False, rc, out, used)
