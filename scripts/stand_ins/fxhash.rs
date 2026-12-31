//! Stand-in: only the names that hashers passes on.
macro_rules! names { ($($name:ident)*) => { $(
    #[derive(Default)]
    pub struct $name;
    impl std::hash::Hasher for $name {
        fn finish(&self) -> u64 { 0 }
        fn write(&mut self, _: &[u8]) {}
    }
)* } }
names!(FxHasher FxHasher32 FxHasher64);
