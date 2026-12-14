"""Run a compiled WASM module in an import-free, fuel- and memory-metered wasmtime sandbox.

Provides both one-shot `run(wasm, data, cap)` and a reusable `Runner(wasm)` that snapshots initial
linear memory + mutable globals once and restores them before each call: bit-identical to a fresh
instantiation (fuel included, no state carried between inputs) and 2.5-3x the throughput of `run`
on 600 inputs of crc32 and json_min (scripts/bench_fuzz.py, Dec 13 2026).
"""
from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from dataclasses import dataclass

import wasmtime

FUEL_LIMIT = 50_000_000
MAX_MEMORY_BYTES = 4 * 1024 * 1024   # 4 MiB linear memory cap (blocks safe-Rust static BSS OOM bombs)
MAX_TABLE_ELEMENTS = 1024
MAX_MODULE_CACHE = 256

_LOCK = threading.Lock()
_ENGINE: wasmtime.Engine | None = None
_MODULES: OrderedDict[bytes, wasmtime.Module] = OrderedDict()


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
    with _LOCK:
        if _ENGINE is None:
            cfg = wasmtime.Config()
            cfg.consume_fuel = True
            cfg.cranelift_nan_canonicalization = True
            cfg.wasm_relaxed_simd_deterministic = True
            cfg.memory_init_cow = True
            _ENGINE = wasmtime.Engine(cfg)
        return _ENGINE


def _module(wasm: bytes) -> wasmtime.Module:
    key = hashlib.sha256(wasm).digest()
    with _LOCK:
        mod = _MODULES.get(key)
        if mod is not None:
            _MODULES.move_to_end(key)
            return mod
    engine = _engine()
    mod = wasmtime.Module(engine, wasm)
    with _LOCK:
        _MODULES[key] = mod
        if len(_MODULES) > MAX_MODULE_CACHE:
            _MODULES.popitem(last=False)
    return mod


def _new_store(engine: wasmtime.Engine, fuel: int) -> wasmtime.Store:
    store = wasmtime.Store(engine)
    store.set_limits(memory_size=MAX_MEMORY_BYTES, table_elements=MAX_TABLE_ELEMENTS,
                     instances=1, tables=4, memories=1)
    store.set_fuel(fuel)
    return store


class Runner:
    """Reusable WASM runner with deterministic memory + mutable-global reset per call."""

    def __init__(self, wasm: bytes):
        self._engine = _engine()
        self._mod = _module(wasm)
        self._ok = False
        self._reset_instance()

    def _reset_instance(self) -> None:
        self._ok = False
        self._store = _new_store(self._engine, FUEL_LIMIT)
        try:
            inst = wasmtime.Instance(self._store, self._mod, [])  # no imports: no host access
        except (wasmtime.WasmtimeError, wasmtime.Trap):
            return
        ex = inst.exports(self._store)
        self._mem = ex["memory"]
        self._in_ptr = ex["in_ptr"](self._store)
        self._out_ptr = ex["out_ptr"](self._store)
        self._run_case = ex["run_case"]
        self._init_pages = self._mem.size(self._store)
        self._init_mem = bytes(self._mem.read(self._store, 0, self._mem.data_len(self._store)))
        self._mut_globals = [
            (item, item.value(self._store))
            for item in ex.values()
            if isinstance(item, wasmtime.Global) and item.type(self._store).mutable
        ]
        self._dirty = False
        self._ok = True

    def run(self, data: bytes, cap: int = 4096, fuel: int = FUEL_LIMIT) -> Outcome:
        if len(data) > 4096:
            raise ValueError("input over 4096 bytes")
        if not self._ok:
            return Outcome(True, False, None, b"", 0)
        if self._dirty:
            if self._mem.size(self._store) != self._init_pages:
                self._reset_instance()
                if not self._ok:
                    return Outcome(True, False, None, b"", 0)
            else:
                self._mem.write(self._store, self._init_mem, 0)
                for g, val in self._mut_globals:
                    g.set_value(self._store, val)
        self._store.set_fuel(fuel)
        self._mem.write(self._store, data, self._in_ptr)
        self._dirty = True
        try:
            rc = self._run_case(self._store, len(data), cap)
        except wasmtime.Trap as e:
            used = fuel - self._store.get_fuel()
            self._reset_instance()  # a trap may leave internal WASM stack pointer dirty
            return Outcome(True, e.trap_code == wasmtime.TrapCode.OUT_OF_FUEL, None, b"", used)
        used = fuel - self._store.get_fuel()
        out = b""
        if rc > 0:
            out = bytes(self._mem.read(self._store, self._out_ptr, self._out_ptr + min(rc, cap)))
        return Outcome(False, False, rc, out, used)


def run(wasm: bytes, data: bytes, cap: int = 4096, fuel: int = FUEL_LIMIT) -> Outcome:
    if len(data) > 4096:
        raise ValueError("input over 4096 bytes")
    engine = _engine()
    try:
        module = _module(wasm)
        store = _new_store(engine, FUEL_LIMIT)
        ex = wasmtime.Instance(store, module, []).exports(store)  # no imports: no host access
    except (wasmtime.WasmtimeError, wasmtime.Trap):
        return Outcome(True, False, None, b"", 0)
    mem = ex["memory"]
    mem.write(store, data, ex["in_ptr"](store))
    out_ptr = ex["out_ptr"](store)
    store.set_fuel(fuel)
    try:
        rc = ex["run_case"](store, len(data), cap)
    except wasmtime.Trap as e:
        used = fuel - store.get_fuel()
        return Outcome(True, e.trap_code == wasmtime.TrapCode.OUT_OF_FUEL, None, b"", used)
    used = fuel - store.get_fuel()
    out = b""
    if rc > 0:
        out = bytes(mem.read(store, out_ptr, out_ptr + min(rc, cap)))
    return Outcome(False, False, rc, out, used)
