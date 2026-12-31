//! Stand-in: jumphash can make itself a random key. The test gives it one.
pub trait RngCore { fn next_u64(&mut self) -> u64; }
pub struct Rng;
impl RngCore for Rng { fn next_u64(&mut self) -> u64 { 4 } }
pub fn thread_rng() -> Rng { Rng }
