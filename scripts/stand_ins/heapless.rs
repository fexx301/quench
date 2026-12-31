//! Stand-in: the names that cobs uses. The functions we test don't use them.
#[derive(Default, Debug)]
pub struct Vec<T, const N: usize>(std::vec::Vec<T>);

impl<T: Clone + Default, const N: usize> Vec<T, N> {
    pub fn new() -> Self { Vec(std::vec::Vec::new()) }
    pub fn resize(&mut self, n: usize, v: T) -> Result<(), ()> { self.0.resize(n, v); Ok(()) }
    pub fn resize_default(&mut self, n: usize) -> Result<(), ()> { self.resize(n, T::default()) }
    pub fn capacity(&self) -> usize { N }
    pub fn clear(&mut self) { self.0.clear() }
}

impl<T, const N: usize> std::ops::Deref for Vec<T, N> {
    type Target = [T];
    fn deref(&self) -> &[T] { &self.0 }
}

impl<T, const N: usize> std::ops::DerefMut for Vec<T, N> {
    fn deref_mut(&mut self) -> &mut [T] { &mut self.0 }
}
