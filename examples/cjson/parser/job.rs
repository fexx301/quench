#![no_std]
//! cJSON_ParseWithLengthOpts: the whole parser of cJSON, with indexes where the C has pointers.

const NONE: usize = usize::MAX;

type Text = Option<(usize, usize)>;

#[derive(Clone, Copy)]
struct Item {
    next: usize,
    prev: usize,
    child: usize,
    kind: i32,
    string: Text,
    int: i32,
    double: f64,
    name: Text,
}

const EMPTY: Item = Item { next: NONE, prev: NONE, child: NONE, kind: 0, string: None, int: 0, double: 0.0, name: None };

struct Parser<'a> {
    json: &'a [u8],
    at: usize,
    depth: usize,
    items: [Item; 136], // every item costs at least one byte of input
    used: usize,
    texts: [u8; 160], // and so does every byte of text
    written: usize,
}

/// How much of `s` strtod would read.
fn number_length(s: &[u8]) -> usize {
    let digits = |from: usize| from + s.iter().skip(from).take_while(|b| b.is_ascii_digit()).count();
    let sign = |at: usize| matches!(s.get(at), Some(b'+' | b'-')) as usize;
    let start = sign(0);
    let mut end = digits(start);
    let mut any = end > start;
    if s.get(end) == Some(&b'.') {
        let more = digits(end + 1);
        if any || more > end + 1 {
            any = true;
            end = more;
        }
    }
    if !any {
        return 0;
    }
    if matches!(s.get(end), Some(b'e' | b'E')) {
        let from = end + 1 + sign(end + 1);
        let more = digits(from);
        if more > from {
            end = more;
        }
    }
    end
}

impl Parser<'_> {
    fn byte(&self, i: usize) -> u8 {
        self.json.get(i).copied().unwrap_or(0)
    }

    fn peek(&self) -> Option<u8> {
        self.json.get(self.at).copied()
    }

    fn starts(&self, word: &[u8]) -> bool {
        self.json.get(self.at..).is_some_and(|s| s.starts_with(word))
    }

    fn add(&mut self) -> usize {
        self.used += 1;
        self.used - 1
    }

    fn push(&mut self, b: u8) {
        self.texts[self.written] = b;
        self.written += 1;
    }

    fn skip_whitespace(&mut self) {
        if self.at >= self.json.len() {
            return;
        }
        while self.peek().is_some_and(|b| b <= 32) {
            self.at += 1;
        }
        if self.at == self.json.len() {
            self.at -= 1;
        }
    }

    fn value(&mut self, item: usize) -> bool {
        if self.starts(b"null") {
            self.items[item].kind = 1 << 2;
            self.at += 4;
            return true;
        }
        if self.starts(b"false") {
            self.items[item].kind = 1 << 0;
            self.at += 5;
            return true;
        }
        if self.starts(b"true") {
            self.items[item].kind = 1 << 1;
            self.items[item].int = 1;
            self.at += 4;
            return true;
        }
        match self.peek() {
            Some(b'"') => self.string(item),
            Some(b'-' | b'0'..=b'9') => self.number(item),
            Some(b'[') => self.array(item),
            Some(b'{') => self.object(item),
            _ => false,
        }
    }

    fn number(&mut self, item: usize) -> bool {
        let rest = &self.json[self.at..];
        let shaped = rest.iter().take_while(|b| matches!(b, b'0'..=b'9' | b'+' | b'-' | b'e' | b'E' | b'.')).count();
        let length = number_length(&rest[..shaped]);
        let Some(number) = core::str::from_utf8(&rest[..length]).ok().and_then(|s| s.parse::<f64>().ok()) else {
            return false;
        };
        self.items[item].double = number;
        self.items[item].int = number as i32; // saturates, as the C does by hand
        self.items[item].kind = 1 << 3;
        self.at += length;
        true
    }

    /// Four hexadecimal digits, or 0 if any of them is something else.
    fn hex4(&self, at: usize) -> u32 {
        let mut h = 0;
        for i in at..at + 4 {
            match (self.byte(i) as char).to_digit(16) {
                Some(d) => h = h << 4 | d,
                None => return 0,
            }
        }
        h
    }

    /// Appends the character of a \u sequence and returns the length of the sequence, or 0 if it is invalid.
    fn escaped(&mut self, at: usize, end: usize) -> usize {
        if end - at < 6 {
            return 0;
        }
        let first = self.hex4(at + 2);
        let (mut code, length) = match first {
            0xDC00..=0xDFFF => return 0,
            0xD800..=0xDBFF => {
                if end - at < 12 || self.byte(at + 6) != b'\\' || self.byte(at + 7) != b'u' {
                    return 0;
                }
                let second = self.hex4(at + 8);
                if !(0xDC00..=0xDFFF).contains(&second) {
                    return 0;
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
        let start = self.written;
        for i in (1..size).rev() {
            self.texts[start + i] = ((code | 0x80) & 0xBF) as u8;
            code >>= 6;
        }
        self.texts[start] = if size > 1 { (code | mark) as u8 } else { (code & 0x7F) as u8 };
        self.written += size;
        length
    }

    /// Reads a string into `texts`. On failure `at` is where the reading stopped.
    fn text(&mut self) -> Option<(usize, usize)> {
        let start = self.written;
        let (quote, length) = (self.at, self.json.len());
        self.at += 1;
        if self.byte(quote) != b'"' {
            return None;
        }
        let mut end = self.at;
        while end < length && self.byte(end) != b'"' {
            if self.byte(end) == b'\\' {
                if end + 1 >= length {
                    return None;
                }
                end += 1;
            }
            end += 1;
        }
        if end >= length {
            return None;
        }
        while self.at < end {
            let b = self.byte(self.at);
            if b != b'\\' {
                self.push(b);
                self.at += 1;
                continue;
            }
            let mut length = 2;
            match self.byte(self.at + 1) {
                b'b' => self.push(8),
                b'f' => self.push(12),
                b'n' => self.push(b'\n'),
                b'r' => self.push(b'\r'),
                b't' => self.push(b'\t'),
                c @ (b'"' | b'\\' | b'/') => self.push(c),
                b'u' => {
                    length = self.escaped(self.at, end);
                    if length == 0 {
                        return None;
                    }
                }
                _ => return None,
            }
            self.at += length;
        }
        self.at = end + 1;
        Some((start, self.written))
    }

    fn string(&mut self, item: usize) -> bool {
        let text = self.text();
        if text.is_some() {
            self.items[item].kind = 1 << 4;
            self.items[item].string = text;
        }
        text.is_some()
    }

    fn append(&mut self, head: &mut usize, last: &mut usize) -> usize {
        let new = self.add();
        if *head == NONE {
            *head = new;
        } else {
            self.items[*last].next = new;
            self.items[new].prev = *last;
        }
        *last = new;
        new
    }

    fn close(&mut self, item: usize, kind: i32, head: usize, last: usize) -> bool {
        self.depth -= 1;
        if head != NONE {
            self.items[head].prev = last;
        }
        self.items[item].kind = kind;
        self.items[item].child = head;
        self.at += 1;
        true
    }

    fn array(&mut self, item: usize) -> bool {
        if self.depth >= 1000 {
            return false;
        }
        self.depth += 1;
        self.at += 1;
        self.skip_whitespace();
        let (mut head, mut last) = (NONE, NONE);
        if self.peek() == Some(b']') {
            return self.close(item, 1 << 5, head, last);
        }
        self.at -= 1;
        if self.at + 1 >= self.json.len() {
            return false;
        }
        loop {
            let new = self.append(&mut head, &mut last);
            self.at += 1;
            self.skip_whitespace();
            if !self.value(new) {
                return false;
            }
            self.skip_whitespace();
            match self.peek() {
                Some(b',') => {}
                Some(b']') => return self.close(item, 1 << 5, head, last),
                _ => return false,
            }
        }
    }

    fn object(&mut self, item: usize) -> bool {
        if self.depth >= 1000 {
            return false;
        }
        self.depth += 1;
        self.at += 1;
        self.skip_whitespace();
        let (mut head, mut last) = (NONE, NONE);
        if self.peek() == Some(b'}') {
            return self.close(item, 1 << 6, head, last);
        }
        self.at -= 1;
        if self.at + 1 >= self.json.len() {
            return false;
        }
        loop {
            let new = self.append(&mut head, &mut last);
            if self.at + 1 >= self.json.len() {
                return false;
            }
            self.at += 1;
            self.skip_whitespace();
            let name = self.text();
            if name.is_none() {
                return false;
            }
            self.items[new].name = name;
            self.skip_whitespace();
            if self.peek() != Some(b':') {
                return false;
            }
            self.at += 1;
            self.skip_whitespace();
            if !self.value(new) {
                return false;
            }
            self.skip_whitespace();
            match self.peek() {
                Some(b',') => {}
                Some(b'}') => return self.close(item, 1 << 6, head, last),
                _ => return false,
            }
        }
    }

    /// cJSON_ParseWithLengthOpts: the root, or None with `at` at the error.
    fn parse(&mut self, null_terminated: bool) -> Option<usize> {
        if !self.json.is_empty() {
            let root = self.add();
            if self.json.len() > 4 && self.starts(b"\xEF\xBB\xBF") {
                self.at = 3;
            }
            self.skip_whitespace();
            if self.value(root) {
                if !null_terminated {
                    return Some(root);
                }
                self.skip_whitespace();
                if self.peek() == Some(0) {
                    return Some(root);
                }
            }
        }
        self.at = self.at.min(self.json.len().saturating_sub(1));
        None
    }

    fn show(&self, out: &mut Out, item: usize) {
        let x = self.items[item];
        for link in [x.next, x.prev, x.child] {
            if out.new(link) {
                self.show(out, link);
            }
        }
        out.num(x.kind as u64, 4);
        self.show_text(out, x.string);
        out.num(x.int as u64, 4);
        out.num(if x.double.is_nan() { u64::MAX } else { x.double.to_bits() }, 8);
        self.show_text(out, x.name);
    }

    fn show_text(&self, out: &mut Out, text: Text) {
        let Some((start, end)) = text else {
            return out.put(0);
        };
        let text = &self.texts[start..end];
        let length = text.iter().position(|&b| b == 0).unwrap_or(text.len());
        out.put(255);
        out.num(length as u64, 2);
        for &b in &text[..length] {
            out.put(b);
        }
    }
}

/// The answer: 4,000 bytes as they are, and a checksum of what does not fit.
struct Out<'a> {
    out: &'a mut [u8],
    w: usize,
    h: u32,
    seen: [usize; 64],
    n: usize,
}

impl Out<'_> {
    fn put(&mut self, b: u8) {
        if self.w < 4000 {
            self.out[self.w] = b;
            self.w += 1;
        } else {
            self.h = (self.h ^ b as u32).wrapping_mul(16777619);
        }
    }

    fn num(&mut self, v: u64, bytes: usize) {
        for &b in v.to_le_bytes().iter().take(bytes) {
            self.put(b);
        }
    }

    /// Each item once: 0 for none, its number if it was written before, or 255 in front of a new one.
    fn new(&mut self, item: usize) -> bool {
        if item == NONE {
            self.put(0);
        } else if let Some(i) = self.seen[..self.n].iter().position(|&x| x == item) {
            self.put(i as u8 + 1);
        } else if self.n == 64 {
            self.put(254);
        } else {
            self.seen[self.n] = item;
            self.n += 1;
            self.put(255);
            return true;
        }
        false
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if out.len() < 4096 {
        return -1;
    }
    let (length, rest) = input.split_first().map_or((0, input), |(&n, rest)| (n as usize % 129, rest));
    let (json, rest) = rest.split_at(length.min(rest.len()));
    let null_terminated = rest.iter().take(4).any(|&b| b != 0);
    let mut p = Parser { json, at: 0, depth: 0, items: [EMPTY; 136], used: 0, texts: [0; 160], written: 0 };
    let root = p.parse(null_terminated);
    let mut out = Out { out, w: 0, h: 2166136261, seen: [NONE; 64], n: 0 };
    if out.new(root.unwrap_or(NONE)) {
        p.show(&mut out, root.unwrap_or(0));
    }
    out.put(1); // return_parse_end points into the input
    out.num(p.at as u64, 2);
    if root.is_some() {
        out.put(0); // no error
        out.num(0, 4);
    } else {
        out.put(1); // the error is in the input
        out.num(0, 2);
        out.num(p.at as u64, 4);
    }
    if out.w == 4000 {
        let h = out.h.to_le_bytes();
        out.out[4000..4004].copy_from_slice(&h);
        out.w = 4004;
    }
    out.w as i32
}
