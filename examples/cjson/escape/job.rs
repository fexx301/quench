#![no_std]
//! utf16_literal_to_utf8: decodes a \u escape, or a surrogate pair of them.

struct Out<'a> {
    out: &'a mut [u8],
    w: usize,
}

impl Out<'_> {
    fn put(&mut self, b: u8) {
        self.out[self.w] = b;
        self.w += 1;
    }

    fn num(&mut self, v: u64, bytes: usize) {
        for &b in v.to_le_bytes().iter().take(bytes) {
            self.put(b);
        }
    }

    /// A buffer without the zeros at its end.
    fn mem(&mut self, p: &[u8]) {
        let n = p.iter().rposition(|&b| b != 0).map_or(0, |i| i + 1);
        self.num(n as u64, 2);
        for &b in &p[..n] {
            self.put(b);
        }
    }
}

/// Four hexadecimal digits, or 0 if any of them is something else.
fn hex4(s: &[u8]) -> u32 {
    let mut h = 0;
    for &b in &s[..4] {
        match (b as char).to_digit(16) {
            Some(d) => h = h << 4 | d,
            None => return 0,
        }
    }
    h
}

/// Decodes one \u sequence, or a surrogate pair of them, into `to`. Returns how much it read and wrote, or None.
fn decode(s: &[u8], to: &mut [u8]) -> Option<(usize, usize)> {
    if s.len() < 6 {
        return None;
    }
    let first = hex4(&s[2..]);
    let (mut code, read) = match first {
        0xDC00..=0xDFFF => return None,
        0xD800..=0xDBFF => {
            if s.len() < 12 || s[6] != b'\\' || s[7] != b'u' {
                return None;
            }
            let second = hex4(&s[8..]);
            if !(0xDC00..=0xDFFF).contains(&second) {
                return None;
            }
            (0x10000 + ((first & 0x3FF) << 10 | second & 0x3FF), 12)
        }
        _ => (first, 6),
    };
    let (size, mark) = match code {
        0..=0x7F => (1, 0),
        0x80..=0x7FF => (2, 0xC0),
        0x800..=0xFFFF => (3, 0xE0),
        _ => (4, 0xF0),
    };
    for i in (1..size).rev() {
        to[i] = ((code | 0x80) & 0xBF) as u8;
        code >>= 6;
    }
    to[0] = (code | mark) as u8;
    Some((read, size))
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if out.len() < 4096 {
        return -1;
    }
    let mut rest = input;
    let mut take = || {
        let (n, tail) = rest.split_first().map_or((0, rest), |(&n, tail)| (n as usize % 129, tail));
        let (bytes, tail) = tail.split_at(n.min(tail.len()));
        rest = tail;
        bytes
    };
    let (source, before) = (take(), take());
    let mut buffer = [0u8; 512];
    buffer[..before.len()].copy_from_slice(before);
    let (read, wrote) = decode(source, &mut buffer).unwrap_or((0, 0));
    let mut out = Out { out, w: 0 };
    out.num(read as u64, 1);
    out.mem(&buffer);
    out.put(2);
    out.num(wrote as u64, 2);
    out.w as i32
}
