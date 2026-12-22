//! Drop-in replacement for picohttpparser.o. All `unsafe` in this migration is here, at the C boundary.
//! Callers must meet the pointer requirements documented in picohttpparser.h.
#![allow(clippy::missing_safety_doc, clippy::too_many_arguments)]
use quench_http::{parse_headers, ChunkedDecoder, Error, Header, Request, Response};
use std::ffi::{c_char, c_int};
use std::ptr::null;
use std::slice::{from_raw_parts, from_raw_parts_mut};

#[repr(C)]
pub struct PhrHeader {
    name: *const c_char,
    name_len: usize,
    value: *const c_char,
    value_len: usize,
}

impl From<Header<'_>> for PhrHeader {
    fn from(h: Header) -> Self {
        let (name, name_len) = raw(h.name);
        let (value, value_len) = raw(Some(h.value));
        PhrHeader { name, name_len, value, value_len }
    }
}

fn raw(s: Option<&[u8]>) -> (*const c_char, usize) {
    s.map_or((null(), 0), |s| (s.as_ptr().cast(), s.len()))
}

fn code(r: Result<usize, Error>) -> isize {
    match r {
        Ok(n) => n as isize,
        Err(Error::Invalid) => -1,
        Err(Error::Partial) => -2,
    }
}

// C permits null with a zero length, Rust slices do not.
unsafe fn input<'a>(p: *const c_char, n: usize) -> &'a [u8] {
    if n == 0 { &[] } else { from_raw_parts(p.cast(), n) }
}

unsafe fn slots<'a>(p: *mut PhrHeader, n: usize) -> &'a mut [PhrHeader] {
    if n == 0 { &mut [] } else { from_raw_parts_mut(p, n) }
}

#[no_mangle]
pub unsafe extern "C" fn phr_parse_request(
    buf: *const c_char, len: usize, method: *mut *const c_char, method_len: *mut usize,
    path: *mut *const c_char, path_len: *mut usize, minor_version: *mut c_int,
    headers: *mut PhrHeader, num_headers: *mut usize, last_len: usize,
) -> c_int {
    let mut r = Request::new(slots(headers, *num_headers));
    let ret = r.parse(input(buf, len), last_len);
    (*method, *method_len) = raw(r.method);
    (*path, *path_len) = raw(r.path);
    *minor_version = r.minor_version.map_or(-1, c_int::from);
    *num_headers = r.headers().len();
    code(ret) as c_int
}

#[no_mangle]
pub unsafe extern "C" fn phr_parse_response(
    buf: *const c_char, len: usize, minor_version: *mut c_int, status: *mut c_int,
    msg: *mut *const c_char, msg_len: *mut usize,
    headers: *mut PhrHeader, num_headers: *mut usize, last_len: usize,
) -> c_int {
    let mut r = Response::new(slots(headers, *num_headers));
    let ret = r.parse(input(buf, len), last_len);
    *minor_version = r.minor_version.map_or(-1, c_int::from);
    *status = r.status.map_or(0, c_int::from);
    (*msg, *msg_len) = raw(r.reason);
    *num_headers = r.headers().len();
    code(ret) as c_int
}

#[no_mangle]
pub unsafe extern "C" fn phr_parse_headers(
    buf: *const c_char, len: usize, headers: *mut PhrHeader, num_headers: *mut usize, last_len: usize,
) -> c_int {
    let mut count = 0;
    let ret = parse_headers(input(buf, len), slots(headers, *num_headers), &mut count, last_len);
    *num_headers = count;
    code(ret) as c_int
}

#[no_mangle]
pub unsafe extern "C" fn phr_decode_chunked(decoder: *mut ChunkedDecoder, buf: *mut c_char, bufsz: *mut usize) -> isize {
    let bytes = if *bufsz == 0 { &mut [][..] } else { from_raw_parts_mut(buf.cast(), *bufsz) };
    let (len, ret) = (*decoder).decode(bytes);
    *bufsz = len;
    code(ret)
}

#[no_mangle]
pub unsafe extern "C" fn phr_decode_chunked_is_in_data(decoder: *const ChunkedDecoder) -> c_int {
    (*decoder).is_in_data().into()
}
