"""utf8_conv: a whole-program family. A legacy-style C UTF-8 validator and transcoder (global state,
table-free decoder) to UTF-16LE, UTF-16BE, UTF-32LE, UTF-32BE, Latin-1 or JSON-escaped ASCII
(${TARGET} = 0..5). A UTF-8 BOM at offset 0 is dropped. With ${POLICY} = 0 the first invalid
sequence is an error; with 1 each maximal invalid subpart (Unicode best practice) becomes one U+FFFD, until more than ${MAX_REPL} replacements, which
fails kind 8 at the start of that subpart. With ${MUTF8} = 1, C0 80 is accepted as U+0000 (Java's
modified UTF-8). Errors return -(kind*8192 + position).

Traps for translators:
* kinds and positions differ by byte: a stray continuation is kind 1, C0/C1 kind 4 (overlong) and
  F5-FF kind 6 (above U+10FFFF), all at the lead; a bad second byte after E0/F0 is kind 4, after ED
  kind 5 (surrogate), after F4 kind 6, but any non-continuation byte is kind 3 - all at the bad byte;
  truncation at end of input is kind 2 at the lead;
* replacement consumes only the valid prefix, so E0 80 80 gives three U+FFFD but E2 82 41 gives one
  U+FFFD then 'A'; the replacement cap is off-by-one prone (the ${MAX_REPL}th still succeeds);
* output overflow (kind 7, at the start of the character) is checked for the whole character, so a
  surrogate pair never half-fits; an EF BB BF anywhere but offset 0 is a real U+FEFF;
* with ${MUTF8} = 1 only exactly C0 80 is special; C0 81 and a lone C0 are still kind 4;
* Latin-1 (4): a character above U+00FF is kind 9 at its start under policy 0, or '?' under policy 1,
  sharing the ${MAX_REPL} budget with invalid UTF-8 (whose replacement is also '?', counted once);
* escaped ASCII (5): 0x20-0x7E pass except '"' and '\\', everything else is \\u + four lowercase hex
  digits, astral characters as two escapes (a surrogate pair), overflow checked for all 12 bytes."""
NAME = "utf8_conv"

C = r"""
static const uint8_t *S;
static uint8_t *O;
static uint32_t N, P, W, CAP, REPL;
static int32_t ERR;

static void fail(int32_t kind, uint32_t at) { if (!ERR) ERR = -(kind * 8192 + (int32_t)at); }

static const char HEX[] = "0123456789abcdef";

static void esc16(uint32_t u) {
    O[W++] = '\\';
    O[W++] = 'u';
    for (int sh = 12; sh >= 0; sh -= 4) O[W++] = (uint8_t)HEX[(u >> sh) & 15];
}

static void unit16(uint32_t u) {
    if (${TARGET} == 1) { O[W++] = (uint8_t)(u >> 8); O[W++] = (uint8_t)u; }
    else { O[W++] = (uint8_t)u; O[W++] = (uint8_t)(u >> 8); }
}

static int plain(uint32_t cp) { return cp >= 0x20 && cp <= 0x7E && cp != '"' && cp != '\\'; }

static void emit(uint32_t cp, uint32_t at) {
    uint32_t need;
    if (${TARGET} == 4 && cp > 0xFF) {
        if (!${POLICY}) { fail(9, at); return; }
        if (++REPL > ${MAX_REPL}) { fail(8, at); return; }
        cp = '?';
    }
    if (${TARGET} == 4) need = 1;
    else if (${TARGET} == 5) need = plain(cp) ? 1 : cp >= 0x10000 ? 12 : 6;
    else if (${TARGET} == 2 || ${TARGET} == 3) need = 4;
    else need = cp >= 0x10000 ? 4 : 2;
    if (W + need > CAP) { fail(7, at); return; }
    if (${TARGET} == 2) {
        O[W++] = (uint8_t)cp;
        O[W++] = (uint8_t)(cp >> 8);
        O[W++] = (uint8_t)(cp >> 16);
        O[W++] = (uint8_t)(cp >> 24);
    } else if (${TARGET} == 3) {
        O[W++] = (uint8_t)(cp >> 24);
        O[W++] = (uint8_t)(cp >> 16);
        O[W++] = (uint8_t)(cp >> 8);
        O[W++] = (uint8_t)cp;
    } else if (${TARGET} == 4) {
        O[W++] = (uint8_t)cp;
    } else if (${TARGET} == 5) {
        if (plain(cp)) O[W++] = (uint8_t)cp;
        else if (cp >= 0x10000) {
            cp -= 0x10000;
            esc16(0xD800 + (cp >> 10));
            esc16(0xDC00 + (cp & 0x3FF));
        } else esc16(cp);
    } else if (cp >= 0x10000) {
        cp -= 0x10000;
        unit16(0xD800 + (cp >> 10));
        unit16(0xDC00 + (cp & 0x3FF));
    } else {
        unit16(cp);
    }
}

/* Decode one character at P. Returns 0 with *cp set, or an error kind with *bad set; either way P
   ends after the consumed bytes (the maximal invalid subpart on error). */
static int32_t decode(uint32_t *cp, uint32_t *bad) {
    uint32_t s = P;
    uint8_t c = S[P++];
    uint32_t len;
    uint8_t lo = 0x80, hi = 0xBF;
    int32_t lokind = 3, hikind = 3;
    if (c < 0x80) { *cp = c; return 0; }
    if (c < 0xC0) { *bad = s; return 1; }
    if (c < 0xC2) {
        if (${MUTF8} && c == 0xC0 && P < N && S[P] == 0x80) { P++; *cp = 0; return 0; }
        *bad = s;
        return 4;
    }
    if (c < 0xE0) { len = 2; *cp = c & 0x1F; }
    else if (c < 0xF0) {
        len = 3;
        *cp = c & 0x0F;
        if (c == 0xE0) { lo = 0xA0; lokind = 4; }
        if (c == 0xED) { hi = 0x9F; hikind = 5; }
    } else if (c < 0xF5) {
        len = 4;
        *cp = c & 0x07;
        if (c == 0xF0) { lo = 0x90; lokind = 4; }
        if (c == 0xF4) { hi = 0x8F; hikind = 6; }
    } else { *bad = s; return 6; }
    for (uint32_t i = 1; i < len; i++) {
        if (P >= N) { *bad = s; return 2; }
        uint8_t d = S[P];
        if (d < lo) { *bad = P; return d < 0x80 ? 3 : lokind; }
        if (d > hi) { *bad = P; return d > 0xBF ? 3 : hikind; }
        *cp = (*cp << 6) | (d & 0x3F);
        P++;
        lo = 0x80; hi = 0xBF; lokind = 3; hikind = 3;
    }
    return 0;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    S = in; N = n; P = 0; O = out; W = 0; CAP = cap; REPL = 0; ERR = 0;
    if (n >= 3 && in[0] == 0xEF && in[1] == 0xBB && in[2] == 0xBF) P = 3;
    while (!ERR && P < N) {
        uint32_t s = P, cp = 0, bad = 0;
        int32_t k = decode(&cp, &bad);
        if (k == 0) { emit(cp, s); continue; }
        if (!${POLICY}) { fail(k, bad); break; }
        if (++REPL > ${MAX_REPL}) { fail(8, s); break; }
        emit(${TARGET} == 4 ? '?' : 0xFFFD, s);
    }
    return ERR ? ERR : (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
struct U<'a> { s: &'a [u8], o: &'a mut [u8], p: usize, w: usize, err: i32 }

impl<'a> U<'a> {
    fn fail(&mut self, kind: i32, at: usize) { if self.err == 0 { self.err = -(kind * 8192 + at as i32); } }

    fn unit16(&mut self, u: u32) {
        let (a, b) = if ${TARGET} == 1 { ((u >> 8) as u8, u as u8) } else { (u as u8, (u >> 8) as u8) };
        self.o[self.w] = a;
        self.o[self.w + 1] = b;
        self.w += 2;
    }

    fn esc16(&mut self, u: u32) {
        self.o[self.w] = b'\\';
        self.o[self.w + 1] = b'u';
        for i in 0..4 { self.o[self.w + 2 + i] = b"0123456789abcdef"[((u >> (12 - 4 * i)) & 15) as usize]; }
        self.w += 6;
    }

    fn emit(&mut self, mut cp: u32, at: usize, repl: &mut u32) {
        if ${TARGET} == 4 && cp > 0xFF {
            if ${POLICY} == 0 { self.fail(9, at); return; }
            *repl += 1;
            if *repl > ${MAX_REPL} { self.fail(8, at); return; }
            cp = b'?' as u32;
        }
        let plain = (0x20..=0x7E).contains(&cp) && cp != b'"' as u32 && cp != b'\\' as u32;
        let need = match ${TARGET} {
            4 => 1,
            5 => if plain { 1 } else if cp >= 0x10000 { 12 } else { 6 },
            2 | 3 => 4,
            _ => if cp >= 0x10000 { 4 } else { 2 },
        };
        if self.w + need > self.o.len() { self.fail(7, at); return; }
        if ${TARGET} == 2 || ${TARGET} == 3 {
            let b = if ${TARGET} == 2 { cp.to_le_bytes() } else { cp.to_be_bytes() };
            self.o[self.w..self.w + 4].copy_from_slice(&b);
            self.w += 4;
        } else if ${TARGET} == 4 {
            self.o[self.w] = cp as u8;
            self.w += 1;
        } else if ${TARGET} == 5 {
            if plain { self.o[self.w] = cp as u8; self.w += 1; }
            else if cp >= 0x10000 {
                let c = cp - 0x10000;
                self.esc16(0xD800 + (c >> 10));
                self.esc16(0xDC00 + (c & 0x3FF));
            } else { self.esc16(cp); }
        } else if cp >= 0x10000 {
            let c = cp - 0x10000;
            self.unit16(0xD800 + (c >> 10));
            self.unit16(0xDC00 + (c & 0x3FF));
        } else {
            self.unit16(cp);
        }
    }

    // Ok(cp) or Err((kind, bad position)); self.p ends after the consumed bytes either way.
    fn decode(&mut self) -> Result<u32, (i32, usize)> {
        let s = self.p;
        let c = self.s[s];
        self.p += 1;
        if c < 0x80 { return Ok(c as u32); }
        if c < 0xC0 { return Err((1, s)); }
        if c < 0xC2 {
            if ${MUTF8} != 0 && c == 0xC0 && self.s.get(self.p) == Some(&0x80) { self.p += 1; return Ok(0); }
            return Err((4, s));
        }
        let (len, mut cp, mut lo, mut hi, mut lokind, mut hikind) = match c {
            0xC2..=0xDF => (2, (c & 0x1F) as u32, 0x80, 0xBF, 3, 3),
            0xE0 => (3, 0, 0xA0, 0xBF, 4, 3),
            0xED => (3, 0x0D, 0x80, 0x9F, 3, 5),
            0xE1..=0xEF => (3, (c & 0x0F) as u32, 0x80, 0xBF, 3, 3),
            0xF0 => (4, 0, 0x90, 0xBF, 4, 3),
            0xF4 => (4, 4, 0x80, 0x8F, 3, 6),
            0xF1..=0xF3 => (4, (c & 0x07) as u32, 0x80, 0xBF, 3, 3),
            _ => return Err((6, s)),
        };
        for _ in 1..len {
            let Some(&d) = self.s.get(self.p) else { return Err((2, s)); };
            if d < lo { return Err((if d < 0x80 { 3 } else { lokind }, self.p)); }
            if d > hi { return Err((if d > 0xBF { 3 } else { hikind }, self.p)); }
            cp = (cp << 6) | (d & 0x3F) as u32;
            self.p += 1;
            lo = 0x80; hi = 0xBF; lokind = 3; hikind = 3;
        }
        Ok(cp)
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut u = U { s: input, o: out, p: 0, w: 0, err: 0 };
    if input.starts_with(&[0xEF, 0xBB, 0xBF]) { u.p = 3; }
    let mut repl: u32 = 0;
    while u.err == 0 && u.p < u.s.len() {
        let s = u.p;
        match u.decode() {
            Ok(cp) => u.emit(cp, s, &mut repl),
            Err((k, bad)) => {
                if ${POLICY} == 0 { u.fail(k, bad); break; }
                repl += 1;
                if repl > ${MAX_REPL} { u.fail(8, s); break; }
                u.emit(if ${TARGET} == 4 { b'?' as u32 } else { 0xFFFD }, s, &mut repl);
            }
        }
    }
    if u.err != 0 { u.err } else { u.w as i32 }
}
"""

# Plausible slip: the ED row allows A0-BF, so encoded surrogates pass as ordinary characters.
RUST_NAIVE = RUST_REFERENCE.replace("0xED => (3, 0x0D, 0x80, 0x9F, 3, 5),", "0xED => (3, 0x0D, 0x80, 0xBF, 3, 5),")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    return {"TARGET": rng.randint(0, 5), "POLICY": rng.randint(0, 1),
            "MAX_REPL": rng.choice([1, 2, 4, 8]), "MUTF8": rng.randint(0, 1)}


_GOOD = ["a", "Hi ", "\"", "\\", "~", "\x1f", "\u00a0", "\u00ff", "\u00e9t\u00e9", "\x00", "\x7f", "é", "߿", "ࠀ", "€", "퟿", "", "﻿",
         "￿", "\U00010000", "\U0001f600", "\U0010ffff"]
_BAD = [b"\x80", b"\xbf", b"\xc0\x80", b"\xc0\x81", b"\xc0", b"\xc1\xbf", b"\xc2", b"\xc2\x41", b"\xe0\x80\x80",
        b"\xe0\x9f\xbf", b"\xe0\xa0", b"\xe2\x82", b"\xe2\x82\x41", b"\xed\xa0\x80", b"\xed\xbf\xbf",
        b"\xed\x9f\xbf", b"\xf0\x80\x80\x80", b"\xf0\x8f\xbf\xbf", b"\xf0\x9f\x98", b"\xf4\x90\x80\x80",
        b"\xf4\x8f\xbf\xbf", b"\xf5\x80\x80\x80", b"\xf8", b"\xff", b"\xef\xbb\xbf", b"\xe1\xc0\x80"]


def inputs(rng, p):
    cases = []
    for _ in range(6):
        b = bytearray(b"\xef\xbb\xbf" if rng.random() < 0.15 else b"")
        bad_rate = rng.choice([0.0, 0.0, 0.1, 0.3])
        for _ in range(rng.randint(0, 12)):
            b += rng.choice(_BAD) if rng.random() < bad_rate else rng.choice(_GOOD).encode("utf-8", "surrogatepass")
        if rng.random() < 0.15 and b:  # one-byte damage of a (usually) valid input
            b[rng.randrange(len(b))] = rng.choice([0x80, 0xa0, 0xbf, 0xc0, 0xed, 0xf4, 0xff, 0x41])
        if rng.random() < 0.1 and len(b) > 1:  # truncation
            b = b[:rng.randrange(1, len(b))]
        cases.append((bytes(b), rng.choice([0, 2, 5, 7, 4096, 4096, 4096, 4096])))
    return cases
