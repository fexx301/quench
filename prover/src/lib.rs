//! Proves that a Rust translation does what the C does on every input up to a length, or finds an input where it does not.
//! See docs/proofs.md.

pub mod aig;
pub mod needed;
pub mod prove;
pub mod sat;
pub mod sums;
pub mod sym;
pub mod wasm;

/// For checking a proof in a browser: put three byte strings in memory, call `check_proof`, read a JSON line back.
#[cfg(target_arch = "wasm32")]
mod web {
    #[no_mangle]
    pub extern "C" fn alloc(n: usize) -> *mut u8 {
        Box::leak(vec![0u8; n].into_boxed_slice()).as_mut_ptr()
    }

    /// The three pointers must come from `alloc`. The result is a length (4 bytes, little endian) and that much text.
    #[no_mangle]
    pub unsafe extern "C" fn check_proof(c: *const u8, cn: usize, rust: *const u8, rn: usize, proof: *const u8, pn: usize) -> *const u8 {
        let [c, rust, proof] = [(c, cn), (rust, rn), (proof, pn)].map(|(p, n)| std::slice::from_raw_parts(p, n));
        let text = match crate::prove::check(c, rust, proof) {
            Ok(r) => format!("{{\"result\":\"valid\",{},\"gates\":{},\"lemmas\":{}}}", r.domain.json(), r.gates, r.lemmas),
            Err(e) => format!("{{\"result\":\"error\",\"why\":\"{}\"}}", e.replace('"', "'")),
        };
        let mut out = (text.len() as u32).to_le_bytes().to_vec();
        out.extend(text.bytes());
        Box::leak(out.into_boxed_slice()).as_ptr()
    }
}
