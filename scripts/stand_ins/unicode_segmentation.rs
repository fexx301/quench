//! Stand-in: in a word of the letters a to z, every letter is one grapheme.
pub trait UnicodeSegmentation {
    fn graphemes(&self, extended: bool) -> impl Iterator<Item = &str>;
}
impl UnicodeSegmentation for str {
    fn graphemes(&self, _: bool) -> impl Iterator<Item = &str> { (0..self.len()).map(|i| &self[i..i + 1]) }
}
