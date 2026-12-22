#![no_std]
#![forbid(unsafe_code)]
//! A safe Rust migration of the complete [picohttpparser](https://github.com/h2o/picohttpparser)
//! library. No allocation and no dependencies. Parsed fields borrow from the input.
//!
//! ```
//! use quench_http::{Error, Header, Request};
//!
//! let mut headers = [Header::EMPTY; 16];
//! let mut request = Request::new(&mut headers);
//! let wire = b"GET /hoge HTTP/1.1\r\nHost: example.com\r\n\r\n";
//! assert_eq!(request.parse(&wire[..20], 0), Err(Error::Partial));
//! assert_eq!(request.parse(wire, 20), Ok(wire.len()));
//! assert_eq!(request.path, Some(&b"/hoge"[..]));
//! assert_eq!(request.headers()[0].value, b"example.com");
//! ```
mod parser;
pub use parser::*;
