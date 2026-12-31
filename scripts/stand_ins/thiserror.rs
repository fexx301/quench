//! Stand-in: accepts the attributes and makes no code.
extern crate proc_macro;
use proc_macro::TokenStream;
#[proc_macro_derive(Error, attributes(error, from, source))]
pub fn error(_: TokenStream) -> TokenStream { TokenStream::new() }
