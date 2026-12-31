//! Stand-in: takes the last branch, the one without special instructions of a processor. WebAssembly has none of them.
#[macro_export]
macro_rules! cfg_if {
    ($(if #[cfg($m:meta)] { $($t:tt)* } else)+ { $($e:tt)* }) => { $($e)* };
}
