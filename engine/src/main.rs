//! Native multi-threaded coverage-guided + Redqueen CMP-log WASM differential fuzzer (`quench-fuzz`).
//!
//! Architecture:
//! - Links dynamically at runtime against the exact `wasmtime==51.0.0` shared library bundled with
//!   Quench's Python environment (zero external crates, <1s build, identical Cranelift JIT + fuel).
//! - Instruments the Rust WASM binary in-memory with a 64 KiB edge-coverage bitmap + 4096-entry
//!   branchless Redqueen CMP-log ring buffer (no host function crossings in the hot loop).
//! - Uses `wasmtime_func_call_unchecked` + in-place memory snapshot reset across `threads` OS
//!   threads to hit 100k-1M+ pair-executions/sec.
//! - Confirms every hit against uninstrumented `c_wasm` vs uninstrumented `r_wasm` before returning.

mod instrument;
mod json_mini;
mod wasmtime_ffi;

use std::ffi::c_char;
use std::path::Path;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use instrument::{CMP_CURSOR_OFF, CMP_RING_CAP, COV_MAP_LEN};
use wasmtime_ffi::*;

const FUEL_LIMIT: u64 = 50_000_000;
const MAX_MEM_BYTES: i64 = 6 * 1024 * 1024; // 4 MiB user + 128 KiB instrumentation
const INTERESTING: [u8; 12] = [0x00, 0x01, 0x02, 0x0F, 0x10, 0x7F, 0x80, 0x81, 0xC8, 0xF0, 0xFE, 0xFF];
const CAPS: [u32; 12] = [0, 1, 3, 4, 5, 8, 16, 64, 255, 256, 300, 4096];

#[derive(Clone, Copy)]
struct Rng(u64);
impl Rng {
    fn new(seed: u64) -> Self {
        Self(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15).wrapping_add(1))
    }
    #[inline(always)]
    fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }
    #[inline(always)]
    fn range(&mut self, n: usize) -> usize {
        if n <= 1 {
            0
        } else {
            (self.next_u64() as usize) % n
        }
    }
}

struct SendEngine {
    api: Arc<WasmtimeApi>,
    ptr: *mut wasm_engine_t,
}
unsafe impl Send for SendEngine {}
unsafe impl Sync for SendEngine {}
impl Drop for SendEngine {
    fn drop(&mut self) {
        unsafe { (self.api.engine_delete)(self.ptr) }
    }
}

struct SendModule {
    api: Arc<WasmtimeApi>,
    ptr: *mut wasmtime_module_t,
}
unsafe impl Send for SendModule {}
unsafe impl Sync for SendModule {}
impl Drop for SendModule {
    fn drop(&mut self) {
        unsafe { (self.api.module_delete)(self.ptr) }
    }
}

#[derive(PartialEq, Eq)]
enum RunResult {
    Trap,
    Ok(i32, Vec<u8>),
}

struct WasmRunner<'a> {
    api: &'a WasmtimeApi,
    engine: *mut wasm_engine_t,
    module: *mut wasmtime_module_t,
    store: *mut wasmtime_store_t,
    ctx: *mut wasmtime_context_t,
    mem: wasmtime_memory_t,
    in_ptr: usize,
    out_ptr: usize,
    run_case: wasmtime_func_t,
    init_pages: u64,
    snap_start: usize,
    init_mem: Vec<u8>,
    mut_globals: Vec<(wasmtime_global_t, wasmtime_val_t)>,
    dirty: bool,
    cov_base: Option<usize>,
    cmp_base: Option<usize>,
    cov_edges: usize,
    ok: bool,
}

impl<'a> WasmRunner<'a> {
    fn new(
        api: &'a WasmtimeApi,
        engine: *mut wasm_engine_t,
        module: *mut wasmtime_module_t,
        cov_base: Option<usize>,
        cmp_base: Option<usize>,
        cov_edges: usize,
    ) -> Self {
        let mut r = Self {
            api,
            engine,
            module,
            store: ptr::null_mut(),
            ctx: ptr::null_mut(),
            mem: wasmtime_memory_t::default(),
            in_ptr: 0,
            out_ptr: 0,
            run_case: wasmtime_func_t::default(),
            init_pages: 0,
            snap_start: 0,
            init_mem: Vec::new(),
            mut_globals: Vec::new(),
            dirty: false,
            cov_base,
            cmp_base,
            cov_edges,
            ok: false,
        };
        r.reset_instance();
        r
    }

    fn reset_instance(&mut self) {
        unsafe {
            if !self.store.is_null() {
                (self.api.store_delete)(self.store);
                self.store = ptr::null_mut();
            }
            self.ok = false;
            self.store = (self.api.store_new)(self.engine, ptr::null_mut(), None);
            if self.store.is_null() {
                return;
            }
            (self.api.store_limiter)(self.store, MAX_MEM_BYTES, 1024, 1, 4, 1);
            self.ctx = (self.api.store_context)(self.store);
            let err = (self.api.context_set_fuel)(self.ctx, FUEL_LIMIT);
            if !err.is_null() {
                (self.api.error_delete)(err);
                return;
            }
            let mut inst = wasmtime_instance_t::default();
            let mut trap: *mut wasm_trap_t = ptr::null_mut();
            let err = (self.api.instance_new)(
                self.ctx,
                self.module,
                ptr::null(),
                0,
                &mut inst,
                &mut trap,
            );
            if !err.is_null() {
                (self.api.error_delete)(err);
                return;
            }
            if !trap.is_null() {
                (self.api.trap_delete)(trap);
                return;
            }
            let get_exp = |name: &str| -> Option<wasmtime_extern_t> {
                let mut ex = wasmtime_extern_t::default();
                if (self.api.instance_export_get)(
                    self.ctx,
                    &inst,
                    name.as_ptr() as *const c_char,
                    name.len(),
                    &mut ex,
                ) {
                    Some(ex)
                } else {
                    None
                }
            };
            let mem_ex = match get_exp("memory") {
                Some(e) if e.kind == WASMTIME_EXTERN_MEMORY => e.as_memory(),
                _ => return,
            };
            let in_fn = match get_exp("in_ptr") {
                Some(e) if e.kind == WASMTIME_EXTERN_FUNC => e.as_func(),
                _ => return,
            };
            let out_fn = match get_exp("out_ptr") {
                Some(e) if e.kind == WASMTIME_EXTERN_FUNC => e.as_func(),
                _ => return,
            };
            let run_fn = match get_exp("run_case") {
                Some(e) if e.kind == WASMTIME_EXTERN_FUNC => e.as_func(),
                _ => return,
            };
            let mut raw = [wasmtime_val_raw_t::default(); 1];
            let err = (self.api.func_call_unchecked)(self.ctx, &in_fn, raw.as_mut_ptr(), 1, &mut trap);
            if !err.is_null() || !trap.is_null() {
                if !err.is_null() { (self.api.error_delete)(err); }
                if !trap.is_null() { (self.api.trap_delete)(trap); }
                return;
            }
            self.in_ptr = raw[0].as_i32() as u32 as usize;
            let err = (self.api.func_call_unchecked)(self.ctx, &out_fn, raw.as_mut_ptr(), 1, &mut trap);
            if !err.is_null() || !trap.is_null() {
                if !err.is_null() { (self.api.error_delete)(err); }
                if !trap.is_null() { (self.api.trap_delete)(trap); }
                return;
            }
            self.out_ptr = raw[0].as_i32() as u32 as usize;
            self.mem = mem_ex;
            self.run_case = run_fn;
            self.init_pages = (self.api.memory_size)(self.ctx, &self.mem);
            let data_ptr = (self.api.memory_data)(self.ctx, &self.mem);
            let data_sz = (self.api.memory_data_size)(self.ctx, &self.mem);
            let snap_len = self.cov_base.unwrap_or(data_sz).min(data_sz);
            let full_init = std::slice::from_raw_parts(data_ptr, snap_len);
            // Skip restoring the zero-initialized call stack below `.data`/`.bss` (saves 128 KiB memcpy/exec;
            // every candidate hit is re-confirmed on a fresh uninstrumented WasmRunner + Python judge).
            let stack_cut = 131_072usize;
            self.snap_start = if self.in_ptr >= stack_cut
                && self.out_ptr >= stack_cut
                && snap_len > stack_cut
                && full_init[..stack_cut].iter().all(|&b| b == 0)
            {
                stack_cut
            } else {
                0
            };
            self.init_mem = full_init[self.snap_start..].to_vec();

            // Snapshot any exported mutable globals
            self.mut_globals.clear();
            let mut idx = 0usize;
            loop {
                let mut np: *const c_char = ptr::null();
                let mut nl: usize = 0;
                let mut ex = wasmtime_extern_t::default();
                if !(self.api.instance_export_nth)(self.ctx, &inst, idx, &mut np, &mut nl, &mut ex) {
                    break;
                }
                idx += 1;
                if ex.kind == WASMTIME_EXTERN_GLOBAL {
                    let g = ex.as_global();
                    let mut v = wasmtime_val_t::default();
                    (self.api.global_get)(self.ctx, &g, &mut v);
                    // Probe mutability via global_set with its own value
                    let e = (self.api.global_set)(self.ctx, &g, &v);
                    if e.is_null() {
                        self.mut_globals.push((g, v));
                    } else {
                        (self.api.error_delete)(e);
                    }
                }
            }
            self.dirty = false;
            self.ok = true;
        }
    }

    #[inline]
    fn run(&mut self, data: &[u8], cap: u32, out_buf: &mut Vec<u8>) -> RunResult {
        if !self.ok || data.len() > 4096 || cap > 4096 {
            return RunResult::Trap;
        }
        unsafe {
            if self.dirty {
                if (self.api.memory_size)(self.ctx, &self.mem) != self.init_pages {
                    self.reset_instance();
                    if !self.ok {
                        return RunResult::Trap;
                    }
                } else {
                    let mptr = (self.api.memory_data)(self.ctx, &self.mem);
                    ptr::copy_nonoverlapping(
                        self.init_mem.as_ptr(),
                        mptr.add(self.snap_start),
                        self.init_mem.len(),
                    );
                    if let Some(cb) = self.cov_base {
                        // Zero ONLY the active edge slots + 4-byte CMP cursor (typically <1 KiB instead of 64 KiB!)
                        let zlen = self.cov_edges.min(COV_MAP_LEN);
                        if zlen > 0 {
                            ptr::write_bytes(mptr.add(cb), 0, zlen);
                        }
                        ptr::write_unaligned(mptr.add(cb + CMP_CURSOR_OFF) as *mut u32, 0);
                    }
                    for (g, val) in &self.mut_globals {
                        let e = (self.api.global_set)(self.ctx, g, val);
                        if !e.is_null() {
                            (self.api.error_delete)(e);
                        }
                    }
                }
            }
            let e = (self.api.context_set_fuel)(self.ctx, FUEL_LIMIT);
            if !e.is_null() {
                (self.api.error_delete)(e);
                return RunResult::Trap;
            }
            let mptr = (self.api.memory_data)(self.ctx, &self.mem);
            ptr::copy_nonoverlapping(data.as_ptr(), mptr.add(self.in_ptr), data.len());
            self.dirty = true;
            let mut args = [
                wasmtime_val_raw_t::from_i32(data.len() as i32),
                wasmtime_val_raw_t::from_i32(cap as i32),
            ];
            let mut trap: *mut wasm_trap_t = ptr::null_mut();
            let err = (self.api.func_call_unchecked)(
                self.ctx,
                &self.run_case,
                args.as_mut_ptr(),
                2,
                &mut trap,
            );
            if !err.is_null() || !trap.is_null() {
                if !err.is_null() { (self.api.error_delete)(err); }
                if !trap.is_null() { (self.api.trap_delete)(trap); }
                self.reset_instance();
                return RunResult::Trap;
            }
            let rc = args[0].as_i32();
            out_buf.clear();
            if rc > 0 {
                let n = (rc as u32).min(cap) as usize;
                let mptr = (self.api.memory_data)(self.ctx, &self.mem);
                out_buf.extend_from_slice(std::slice::from_raw_parts(mptr.add(self.out_ptr), n));
            }
            RunResult::Ok(rc, std::mem::take(out_buf))
        }
    }

    /// Scan coverage bitmap against `global_cov`; returns true if any new basic-block edge was hit.
    #[inline]
    fn check_new_coverage(&self, global_cov: &mut [u8], max_edges: usize) -> bool {
        let Some(cb) = self.cov_base else {
            return false;
        };
        let n = max_edges.min(COV_MAP_LEN).min(global_cov.len());
        if n == 0 || !self.ok {
            return false;
        }
        let mut novelty = false;
        unsafe {
            let mptr = (self.api.memory_data)(self.ctx, &self.mem).add(cb);
            let slice = std::slice::from_raw_parts(mptr, n);
            for i in 0..n {
                if slice[i] != 0 && global_cov[i] == 0 {
                    global_cov[i] = 1;
                    novelty = true;
                }
            }
        }
        novelty
    }

    /// Extract logged `(lhs, rhs)` CMP-log pairs from the instrumented memory ring buffer.
    fn collect_cmps(&self, out: &mut Vec<(u32, u32)>) {
        out.clear();
        let (Some(cb), Some(cmp_b)) = (self.cov_base, self.cmp_base) else {
            return;
        };
        if !self.ok {
            return;
        }
        unsafe {
            let mptr = (self.api.memory_data)(self.ctx, &self.mem);
            let cursor = ptr::read_unaligned(mptr.add(cb + CMP_CURSOR_OFF) as *const u32) as usize;
            let count = cursor.min(CMP_RING_CAP).min(256);
            let base = mptr.add(cmp_b) as *const u32;
            for k in 0..count {
                let a = ptr::read_unaligned(base.add(k * 2));
                let b = ptr::read_unaligned(base.add(k * 2 + 1));
                if a != b {
                    out.push((a, b));
                }
            }
        }
    }
}

impl<'a> Drop for WasmRunner<'a> {
    fn drop(&mut self) {
        if !self.store.is_null() {
            unsafe { (self.api.store_delete)(self.store) }
        }
    }
}

fn random_input(rng: &mut Rng) -> (Vec<u8>, u32) {
    let lens = [0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 24, 64, 180];
    let mut n = lens[rng.range(lens.len())];
    if n >= 24 {
        n = rng.range(n) + 1;
    }
    let mode = rng.range(3);
    let mut data = Vec::with_capacity(n);
    match mode {
        0 => {
            for _ in 0..n {
                data.push((rng.next_u64() & 0xFF) as u8);
            }
        }
        1 => {
            for _ in 0..n {
                data.push(INTERESTING[rng.range(INTERESTING.len())]);
            }
        }
        _ => {
            let start = (rng.next_u64() & 0xFF) as i32;
            let steps = [-37i32, -1, 1, 3, 101];
            let step = steps[rng.range(steps.len())];
            for i in 0..n {
                data.push((start + (i as i32) * step) as u8);
            }
        }
    }
    (data, CAPS[rng.range(CAPS.len())])
}

fn mutate(
    rng: &mut Rng,
    base: &[u8],
    tokens: &[Vec<u8>],
    pool: &[(Vec<u8>, u32)],
) -> Vec<u8> {
    let mut b = base.to_vec();
    let reps = 1 + rng.range(4);
    for _ in 0..reps {
        let op = rng.range(100);
        if !tokens.is_empty() && op < 30 {
            let tok = &tokens[rng.range(tokens.len())];
            if !tok.is_empty() {
                let at = rng.range(b.len() + 1);
                if rng.range(10) < 6 && at < b.len() {
                    let end = (at + tok.len()).min(b.len());
                    let take = end - at;
                    b[at..end].copy_from_slice(&tok[..take]);
                } else if b.len() + tok.len() <= 4096 {
                    b.splice(at..at, tok.iter().copied());
                }
            }
        } else if op < 48 && !b.is_empty() {
            let idx = rng.range(b.len());
            if rng.range(2) == 0 {
                b[idx] ^= 1u8 << rng.range(8);
            } else {
                let deltas = [-8i16, -2, -1, 1, 2, 8];
                b[idx] = (b[idx] as i16 + deltas[rng.range(deltas.len())]) as u8;
            }
        } else if op < 62 && !b.is_empty() {
            let idx = rng.range(b.len());
            b[idx] = if rng.range(2) == 0 {
                INTERESTING[rng.range(INTERESTING.len())]
            } else {
                (rng.next_u64() & 0xFF) as u8
            };
        } else if op < 76 && pool.len() >= 2 && !b.is_empty() {
            let other = &pool[rng.range(pool.len())].0;
            if !other.is_empty() {
                let p1 = rng.range(b.len() + 1);
                let p2 = rng.range(other.len());
                b.truncate(p1);
                b.extend_from_slice(&other[p2..]);
            }
        } else if op < 88 && b.len() < 4096 {
            let at = rng.range(b.len() + 1);
            b.insert(at, (rng.next_u64() & 0xFF) as u8);
        } else if !b.is_empty() {
            let at = rng.range(b.len());
            b.remove(at);
        }
    }
    b.truncate(4096);
    b
}

/// Redqueen Input-to-State (I2S): replace bytes in `data` matching `lhs` with `rhs` (and vice-versa)
/// for 1-, 2-, and 4-byte LE & BE patterns logged by CMP-log.
fn apply_redqueen(data: &[u8], cmps: &[(u32, u32)], out_cands: &mut Vec<Vec<u8>>) {
    out_cands.clear();
    if data.is_empty() || cmps.is_empty() {
        return;
    }
    for &(a, b) in cmps.iter().take(64) {
        if out_cands.len() >= 32 {
            break;
        }
        // Try 4-byte LE & BE, 2-byte LE & BE, and 1-byte (when value < 256)
        let pairs: [(&[u8], &[u8]); 4] = [
            (&a.to_le_bytes(), &b.to_le_bytes()),
            (&a.to_be_bytes(), &b.to_be_bytes()),
            (&(a as u16).to_le_bytes(), &(b as u16).to_le_bytes()),
            (&(a as u16).to_be_bytes(), &(b as u16).to_be_bytes()),
        ];
        for (pat, rep) in pairs {
            if pat.len() > data.len() || pat == rep {
                continue;
            }
            if let Some(pos) = data.windows(pat.len()).position(|w| w == pat) {
                let mut cand = data.to_vec();
                cand[pos..pos + rep.len()].copy_from_slice(rep);
                out_cands.push(cand);
            } else if let Some(pos) = data.windows(rep.len()).position(|w| w == rep) {
                let mut cand = data.to_vec();
                cand[pos..pos + pat.len()].copy_from_slice(pat);
                out_cands.push(cand);
            }
        }
        if a <= 0xFF && b <= 0xFF {
            let (ab, bb) = (a as u8, b as u8);
            if let Some(pos) = data.iter().position(|&x| x == ab) {
                let mut cand = data.to_vec();
                cand[pos] = bb;
                out_cands.push(cand);
            }
        }
    }
}

fn compile_module(api: &Arc<WasmtimeApi>, eng: &SendEngine, bytes: &[u8]) -> Result<SendModule, String> {
    let mut mp: *mut wasmtime_module_t = ptr::null_mut();
    let err = unsafe { (api.module_new)(eng.ptr, bytes.as_ptr(), bytes.len(), &mut mp) };
    if !err.is_null() {
        unsafe { (api.error_delete)(err) };
        return Err("wasmtime_module_new failed".into());
    }
    Ok(SendModule {
        api: api.clone(),
        ptr: mp,
    })
}

fn main() {
    let cfg_path = match std::env::args().nth(1) {
        Some(p) => p,
        None => {
            eprintln!("usage: quench-fuzz <config.json>");
            std::process::exit(2);
        }
    };
    let cfg_src = std::fs::read_to_string(&cfg_path).expect("read config");
    let cfg = json_mini::parse_config(&cfg_src).expect("parse config");
    let c_bytes = std::fs::read(&cfg.c_wasm).expect("read c_wasm");
    let r_bytes = std::fs::read(&cfg.r_wasm).expect("read r_wasm");

    let api = Arc::new(WasmtimeApi::load(Path::new(&cfg.libwasmtime)).expect("load libwasmtime"));
    let engine = unsafe {
        let wcfg = (api.wasm_config_new)();
        (api.config_consume_fuel_set)(wcfg, true);
        (api.config_nan_canon_set)(wcfg, true);
        (api.config_memory_init_cow_set)(wcfg, true);
        let e = (api.engine_new_with_config)(wcfg);
        assert!(!e.is_null(), "engine_new_with_config failed");
        Arc::new(SendEngine {
            api: api.clone(),
            ptr: e,
        })
    };

    let c_mod = Arc::new(compile_module(&api, &engine, &c_bytes).expect("compile c_wasm"));
    let r_mod_plain = Arc::new(compile_module(&api, &engine, &r_bytes).expect("compile r_wasm"));

    // Instrument r_wasm for coverage + Redqueen CMP-log; fall back gracefully if unsupported opcode.
    let (r_mod_fuzz, cov_base, cmp_base, total_edges) = match instrument::instrument_wasm(&r_bytes) {
        Some(ins) => match compile_module(&api, &engine, &ins.wasm) {
            Ok(m) => (Arc::new(m), Some(ins.cov_base), Some(ins.cmp_base), ins.edges),
            Err(_) => (r_mod_plain.clone(), None, None, 0),
        },
        None => (r_mod_plain.clone(), None, None, 0),
    };

    let start = Instant::now();
    let deadline = start + Duration::from_millis(cfg.budget_ms);
    let stop = Arc::new(AtomicBool::new(false));
    let total_execs = Arc::new(AtomicU64::new(0));
    let hit: Arc<Mutex<Option<(Vec<u8>, u32)>>> = Arc::new(Mutex::new(None));
    let base_corpus = Arc::new(cfg.corpus);
    let base_tokens = Arc::new(cfg.tokens);

    std::thread::scope(|s| {
        for tid in 0..cfg.threads {
            let api = api.clone();
            let engine = engine.clone();
            let c_mod = c_mod.clone();
            let r_mod_fuzz = r_mod_fuzz.clone();
            let r_mod_plain = r_mod_plain.clone();
            let stop = stop.clone();
            let total_execs = total_execs.clone();
            let hit = hit.clone();
            let base_corpus = base_corpus.clone();
            let base_tokens = base_tokens.clone();

            s.spawn(move || {
                let mut c_run = WasmRunner::new(&api, engine.ptr, c_mod.ptr, None, None, 0);
                let mut r_run = WasmRunner::new(&api, engine.ptr, r_mod_fuzz.ptr, cov_base, cmp_base, total_edges);
                let mut rng = Rng::new(cfg.seed ^ ((tid as u64).wrapping_add(1).wrapping_mul(0x517C_C1B7_2722_0A95)));
                let mut pool: Vec<(Vec<u8>, u32)> = (*base_corpus).clone();
                let mut tokens: Vec<Vec<u8>> = (*base_tokens).clone();
                let mut global_cov = vec![0u8; total_edges.min(COV_MAP_LEN).max(1)];
                let mut c_out = Vec::with_capacity(4096);
                let mut r_out = Vec::with_capacity(4096);
                let mut cmps: Vec<(u32, u32)> = Vec::with_capacity(256);
                let mut rq_cands: Vec<Vec<u8>> = Vec::with_capacity(32);
                let mut local_execs: u64 = 0;

                let check_pair = |data: &[u8], cap: u32,
                                  c_run: &mut WasmRunner, r_run: &mut WasmRunner,
                                  c_out: &mut Vec<u8>, r_out: &mut Vec<u8>|
                 -> Option<bool> {
                    // Returns Some(true) if confirmed divergence, Some(false) if C+Rust match, None if C UB
                    let co = c_run.run(data, cap, c_out);
                    if matches!(co, RunResult::Trap) {
                        return None;
                    }
                    let ro = r_run.run(data, cap, r_out);
                    if co != ro {
                        // Confirm on uninstrumented r_wasm before claiming a hit
                        let mut r_plain = WasmRunner::new(&api, engine.ptr, r_mod_plain.ptr, None, None, 0);
                        let mut po = Vec::with_capacity(4096);
                        if r_plain.run(data, cap, &mut po) != co {
                            return Some(true);
                        }
                    }
                    Some(false)
                };

                // First evaluate seed corpus to populate coverage + initial Redqueen hits
                for idx in 0..pool.len() {
                    if stop.load(Ordering::Relaxed) || Instant::now() >= deadline {
                        break;
                    }
                    let (d, cap) = (pool[idx].0.clone(), pool[idx].1);
                    local_execs += 1;
                    if check_pair(&d, cap, &mut c_run, &mut r_run, &mut c_out, &mut r_out) == Some(true) {
                        *hit.lock().unwrap() = Some((d, cap));
                        stop.store(true, Ordering::Relaxed);
                        break;
                    }
                    let _ = r_run.check_new_coverage(&mut global_cov, total_edges);
                }

                // Main high-speed fuzz loop
                while !stop.load(Ordering::Relaxed) {
                    if (local_execs & 0xFF) == 0 && Instant::now() >= deadline {
                        break;
                    }
                    let (data, cap) = if !pool.is_empty() && rng.range(100) < 75 {
                        let (ref base, bcap) = pool[rng.range(pool.len())];
                        let d = mutate(&mut rng, base, &tokens, &pool);
                        let c = if rng.range(10) < 6 { bcap } else { CAPS[rng.range(CAPS.len())] };
                        (d, c)
                    } else {
                        random_input(&mut rng)
                    };
                    local_execs += 1;
                    match check_pair(&data, cap, &mut c_run, &mut r_run, &mut c_out, &mut r_out) {
                        Some(true) => {
                            *hit.lock().unwrap() = Some((data, cap));
                            stop.store(true, Ordering::Relaxed);
                            break;
                        }
                        Some(false) => {
                            let new_cov = r_run.check_new_coverage(&mut global_cov, total_edges);
                            if new_cov {
                                if pool.len() < 1024 {
                                    pool.push((data.clone(), cap));
                                } else {
                                    let slot = rng.range(pool.len());
                                    pool[slot] = (data.clone(), cap);
                                }
                                // Trigger Redqueen I2S on every coverage-expanding input!
                                r_run.collect_cmps(&mut cmps);
                                // Also harvest new non-trivial constants into thread dictionary
                                if tokens.len() < 1024 {
                                    for &(_, rhs) in cmps.iter().take(8) {
                                        if rhs > 0xFF {
                                            tokens.push(rhs.to_le_bytes().to_vec());
                                        }
                                    }
                                }
                                apply_redqueen(&data, &cmps, &mut rq_cands);
                                for cand in &rq_cands {
                                    if stop.load(Ordering::Relaxed) {
                                        break;
                                    }
                                    local_execs += 1;
                                    if check_pair(cand, cap, &mut c_run, &mut r_run, &mut c_out, &mut r_out) == Some(true) {
                                        *hit.lock().unwrap() = Some((cand.clone(), cap));
                                        stop.store(true, Ordering::Relaxed);
                                        break;
                                    }
                                    if r_run.check_new_coverage(&mut global_cov, total_edges) && pool.len() < 1024 {
                                        pool.push((cand.clone(), cap));
                                    }
                                }
                            } else if pool.len() < 64 {
                                pool.push((data, cap));
                            } else if (local_execs & 0x1FF) == 0 && cmp_base.is_some() {
                                // Periodic Redqueen probe even without new coverage (breaks deep magic branches!)
                                r_run.collect_cmps(&mut cmps);
                                apply_redqueen(&data, &cmps, &mut rq_cands);
                                for cand in &rq_cands {
                                    if stop.load(Ordering::Relaxed) {
                                        break;
                                    }
                                    local_execs += 1;
                                    if check_pair(cand, cap, &mut c_run, &mut r_run, &mut c_out, &mut r_out) == Some(true) {
                                        *hit.lock().unwrap() = Some((cand.clone(), cap));
                                        stop.store(true, Ordering::Relaxed);
                                        break;
                                    }
                                }
                            }
                        }
                        None => {}
                    }
                }
                total_execs.fetch_add(local_execs, Ordering::Relaxed);
            });
        }
    });

    let elapsed_ms = start.elapsed().as_millis();
    let execs = total_execs.load(Ordering::Relaxed);
    let found = hit.lock().unwrap().take();
    match found {
        Some((data, cap)) => {
            println!(
                "{{\"found\":true,\"hex\":\"{}\",\"cap\":{},\"execs\":{},\"edges\":{},\"elapsed_ms\":{}}}",
                json_mini::encode_hex(&data),
                cap,
                execs,
                total_edges,
                elapsed_ms
            );
        }
        None => {
            println!(
                "{{\"found\":false,\"execs\":{},\"edges\":{},\"elapsed_ms\":{}}}",
                execs, total_edges, elapsed_ms
            );
        }
    }
}
