//! Minimal zero-dependency dynamic FFI bindings to the Wasmtime 51 C API (`_libwasmtime.{dylib,so}`).
//! Struct layouts match `wasmtime==51.0.0` (verified via Python `wasmtime._bindings`).
#![allow(dead_code, non_camel_case_types)]

use std::ffi::{c_char, c_void, CString};
use std::path::Path;

pub const WASMTIME_EXTERN_FUNC: u8 = 0;
pub const WASMTIME_EXTERN_GLOBAL: u8 = 1;
pub const WASMTIME_EXTERN_MEMORY: u8 = 3;

#[repr(C)]
pub struct wasm_config_t {
    _opaque: [u8; 0],
}
#[repr(C)]
pub struct wasm_engine_t {
    _opaque: [u8; 0],
}
#[repr(C)]
pub struct wasmtime_module_t {
    _opaque: [u8; 0],
}
#[repr(C)]
pub struct wasmtime_store_t {
    _opaque: [u8; 0],
}
#[repr(C)]
pub struct wasmtime_context_t {
    _opaque: [u8; 0],
}
#[repr(C)]
pub struct wasmtime_error_t {
    _opaque: [u8; 0],
}
#[repr(C)]
pub struct wasm_trap_t {
    _opaque: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct wasmtime_instance_t {
    pub store_id: u64,
    pub _private: u64,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct wasmtime_func_t {
    pub store_id: u64,
    pub _private: usize,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct wasmtime_memory_t {
    pub data: [u64; 3],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct wasmtime_global_t {
    pub data: [u64; 3],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct wasmtime_extern_t {
    pub kind: u8,
    pub _pad: [u8; 7],
    pub of: [u64; 3],
}

impl wasmtime_extern_t {
    pub fn as_func(&self) -> wasmtime_func_t {
        wasmtime_func_t {
            store_id: self.of[0],
            _private: self.of[1] as usize,
        }
    }
    pub fn as_memory(&self) -> wasmtime_memory_t {
        wasmtime_memory_t { data: self.of }
    }
    pub fn as_global(&self) -> wasmtime_global_t {
        wasmtime_global_t { data: self.of }
    }
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct wasmtime_val_t {
    pub kind: u8,
    pub _pad: [u8; 7],
    pub of: [u64; 3],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct wasmtime_val_raw_t {
    pub raw: [u64; 2],
}

impl wasmtime_val_raw_t {
    #[inline(always)]
    pub fn from_i32(v: i32) -> Self {
        Self {
            raw: [v as u32 as u64, 0],
        }
    }
    #[inline(always)]
    pub fn as_i32(self) -> i32 {
        (self.raw[0] & 0xFFFF_FFFF) as u32 as i32
    }
}

extern "C" {
    fn dlopen(filename: *const c_char, flag: i32) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
}

const RTLD_NOW: i32 = 2;

pub struct WasmtimeApi {
    _handle: *mut c_void,
    pub wasm_config_new: unsafe extern "C" fn() -> *mut wasm_config_t,
    pub config_consume_fuel_set: unsafe extern "C" fn(*mut wasm_config_t, bool),
    pub config_nan_canon_set: unsafe extern "C" fn(*mut wasm_config_t, bool),
    pub config_memory_init_cow_set: unsafe extern "C" fn(*mut wasm_config_t, bool),
    pub engine_new_with_config: unsafe extern "C" fn(*mut wasm_config_t) -> *mut wasm_engine_t,
    pub engine_delete: unsafe extern "C" fn(*mut wasm_engine_t),
    pub module_new: unsafe extern "C" fn(
        *mut wasm_engine_t,
        *const u8,
        usize,
        *mut *mut wasmtime_module_t,
    ) -> *mut wasmtime_error_t,
    pub module_delete: unsafe extern "C" fn(*mut wasmtime_module_t),
    pub store_new: unsafe extern "C" fn(
        *mut wasm_engine_t,
        *mut c_void,
        Option<unsafe extern "C" fn(*mut c_void)>,
    ) -> *mut wasmtime_store_t,
    pub store_context: unsafe extern "C" fn(*mut wasmtime_store_t) -> *mut wasmtime_context_t,
    pub store_delete: unsafe extern "C" fn(*mut wasmtime_store_t),
    pub store_limiter:
        unsafe extern "C" fn(*mut wasmtime_store_t, i64, i64, i64, i64, i64),
    pub context_set_fuel:
        unsafe extern "C" fn(*mut wasmtime_context_t, u64) -> *mut wasmtime_error_t,
    pub context_get_fuel:
        unsafe extern "C" fn(*mut wasmtime_context_t, *mut u64) -> *mut wasmtime_error_t,
    pub instance_new: unsafe extern "C" fn(
        *mut wasmtime_context_t,
        *const wasmtime_module_t,
        *const wasmtime_extern_t,
        usize,
        *mut wasmtime_instance_t,
        *mut *mut wasm_trap_t,
    ) -> *mut wasmtime_error_t,
    pub instance_export_get: unsafe extern "C" fn(
        *mut wasmtime_context_t,
        *const wasmtime_instance_t,
        *const c_char,
        usize,
        *mut wasmtime_extern_t,
    ) -> bool,
    pub instance_export_nth: unsafe extern "C" fn(
        *mut wasmtime_context_t,
        *const wasmtime_instance_t,
        usize,
        *mut *const c_char,
        *mut usize,
        *mut wasmtime_extern_t,
    ) -> bool,
    pub memory_data:
        unsafe extern "C" fn(*mut wasmtime_context_t, *const wasmtime_memory_t) -> *mut u8,
    pub memory_data_size:
        unsafe extern "C" fn(*mut wasmtime_context_t, *const wasmtime_memory_t) -> usize,
    pub memory_size:
        unsafe extern "C" fn(*mut wasmtime_context_t, *const wasmtime_memory_t) -> u64,
    pub func_call_unchecked: unsafe extern "C" fn(
        *mut wasmtime_context_t,
        *const wasmtime_func_t,
        *mut wasmtime_val_raw_t,
        usize,
        *mut *mut wasm_trap_t,
    ) -> *mut wasmtime_error_t,
    pub global_get: unsafe extern "C" fn(
        *mut wasmtime_context_t,
        *const wasmtime_global_t,
        *mut wasmtime_val_t,
    ),
    pub global_set: unsafe extern "C" fn(
        *mut wasmtime_context_t,
        *const wasmtime_global_t,
        *const wasmtime_val_t,
    ) -> *mut wasmtime_error_t,
    pub error_delete: unsafe extern "C" fn(*mut wasmtime_error_t),
    pub trap_delete: unsafe extern "C" fn(*mut wasm_trap_t),
}

// Function pointers loaded from a global shared library are safe to share across threads.
unsafe impl Send for WasmtimeApi {}
unsafe impl Sync for WasmtimeApi {}

unsafe fn load_sym<T>(handle: *mut c_void, name: &str) -> Result<T, String> {
    let cname = CString::new(name).unwrap();
    let ptr = dlsym(handle, cname.as_ptr());
    if ptr.is_null() {
        return Err(format!("missing symbol: {name}"));
    }
    Ok(std::mem::transmute_copy(&ptr))
}

impl WasmtimeApi {
    pub fn load(path: &Path) -> Result<Self, String> {
        let cpath = CString::new(path.to_string_lossy().as_bytes())
            .map_err(|_| "invalid library path".to_string())?;
        let handle = unsafe { dlopen(cpath.as_ptr(), RTLD_NOW) };
        if handle.is_null() {
            return Err(format!("dlopen failed for {}", path.display()));
        }
        unsafe {
            Ok(Self {
                _handle: handle,
                wasm_config_new: load_sym(handle, "wasm_config_new")?,
                config_consume_fuel_set: load_sym(handle, "wasmtime_config_consume_fuel_set")?,
                config_nan_canon_set: load_sym(
                    handle,
                    "wasmtime_config_cranelift_nan_canonicalization_set",
                )?,
                config_memory_init_cow_set: load_sym(
                    handle,
                    "wasmtime_config_memory_init_cow_set",
                )?,
                engine_new_with_config: load_sym(handle, "wasm_engine_new_with_config")?,
                engine_delete: load_sym(handle, "wasm_engine_delete")?,
                module_new: load_sym(handle, "wasmtime_module_new")?,
                module_delete: load_sym(handle, "wasmtime_module_delete")?,
                store_new: load_sym(handle, "wasmtime_store_new")?,
                store_context: load_sym(handle, "wasmtime_store_context")?,
                store_delete: load_sym(handle, "wasmtime_store_delete")?,
                store_limiter: load_sym(handle, "wasmtime_store_limiter")?,
                context_set_fuel: load_sym(handle, "wasmtime_context_set_fuel")?,
                context_get_fuel: load_sym(handle, "wasmtime_context_get_fuel")?,
                instance_new: load_sym(handle, "wasmtime_instance_new")?,
                instance_export_get: load_sym(handle, "wasmtime_instance_export_get")?,
                instance_export_nth: load_sym(handle, "wasmtime_instance_export_nth")?,
                memory_data: load_sym(handle, "wasmtime_memory_data")?,
                memory_data_size: load_sym(handle, "wasmtime_memory_data_size")?,
                memory_size: load_sym(handle, "wasmtime_memory_size")?,
                func_call_unchecked: load_sym(handle, "wasmtime_func_call_unchecked")?,
                global_get: load_sym(handle, "wasmtime_global_get")?,
                global_set: load_sym(handle, "wasmtime_global_set")?,
                error_delete: load_sym(handle, "wasmtime_error_delete")?,
                trap_delete: load_sym(handle, "wasm_trap_delete")?,
            })
        }
    }
}
