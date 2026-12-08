"""json_min: a whole-program family. A legacy-style C JSON validator and minifier (~170 lines, global
state, recursive descent). It validates the full grammar (objects, arrays, strings, numbers, literals),
drops insignificant whitespace, and decodes \\uXXXX escapes (surrogate pairs included) to UTF-8.
Errors return -(kind*8192 + input position where the parser failed); only the first error counts.

Traps for translators:
* raw string bytes go through a plain (signed on wasm32) `char`, so the control-character test
  `c < 0x20` also rejects every byte 0x80-0xFF (kind 3);
* \\u escapes that decode to a control char, '"' or '\\' are copied verbatim (original hex case),
  everything else is decoded to UTF-8; \\u0000 is rejected (kind 4, at the backslash) when ${NUL} is 1;
* a lone low surrogate fails at its own backslash, a high surrogate not followed by `\\u` fails at
  the byte after it, and a bad low half fails at the second backslash - all kind 5, even at end of input;
* a container opened at depth ${MAX_DEPTH} fails (kind 7) at the bracket; trailing commas are
  accepted and dropped when ${TRAIL} is 1;
* a number's mantissa may have at most ${MAX_DIGITS} digits (kind 6 at the first excess digit),
  "01" fails at the '1', and a missing digit fails kind 6, or kind 2 when at end of input;
* output overflow (kind 8) is positioned at the input byte being processed, mid-token."""
NAME = "json_min"

C = r"""
static const uint8_t *S;
static uint8_t *O;
static uint32_t N, P, W, CAP, DEPTH;
static int32_t ERR;

static void fail(int32_t kind) { if (!ERR) ERR = -(kind * 8192 + (int32_t)P); }
static void bad(int32_t kind) { fail(P >= N ? 2 : kind); }
static void put(uint8_t b) {
    if (ERR) return;
    if (W >= CAP) { fail(8); return; }
    O[W++] = b;
}
static void ws(void) {
    while (P < N && (S[P] == ' ' || S[P] == '\t' || S[P] == '\n' || S[P] == '\r')) P++;
}
static int is_digit(uint32_t i) { return i < N && S[i] >= '0' && S[i] <= '9'; }

static int hexval(uint8_t c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int32_t hex4(void) {
    uint32_t v = 0;
    for (int i = 0; i < 4; i++) {
        if (P >= N) { fail(2); return -1; }
        int d = hexval(S[P]);
        if (d < 0) { fail(4); return -1; }
        v = v * 16 + (uint32_t)d;
        P++;
    }
    return (int32_t)v;
}

static void utf8(uint32_t cp) {
    if (cp < 0x80) put((uint8_t)cp);
    else if (cp < 0x800) {
        put((uint8_t)(0xC0 | (cp >> 6)));
        put((uint8_t)(0x80 | (cp & 0x3F)));
    } else if (cp < 0x10000) {
        put((uint8_t)(0xE0 | (cp >> 12)));
        put((uint8_t)(0x80 | ((cp >> 6) & 0x3F)));
        put((uint8_t)(0x80 | (cp & 0x3F)));
    } else {
        put((uint8_t)(0xF0 | (cp >> 18)));
        put((uint8_t)(0x80 | ((cp >> 12) & 0x3F)));
        put((uint8_t)(0x80 | ((cp >> 6) & 0x3F)));
        put((uint8_t)(0x80 | (cp & 0x3F)));
    }
}

static void string(void) {
    put('"');
    P++;
    for (;;) {
        if (ERR) return;
        if (P >= N) { fail(2); return; }
        char c = (char)S[P];
        if (c == '"') { put('"'); P++; return; }
        if (c < 0x20) { fail(3); return; }
        if (c != '\\') { put((uint8_t)c); P++; continue; }
        uint32_t esc = P;
        P++;
        if (P >= N) { fail(2); return; }
        uint8_t e = S[P];
        if (e == '"' || e == '\\' || e == '/' || e == 'b' || e == 'f' || e == 'n' || e == 'r' || e == 't') {
            put('\\');
            put(e);
            P++;
            continue;
        }
        if (e != 'u') { fail(4); return; }
        P++;
        int32_t cp = hex4();
        if (cp < 0) return;
        if (cp >= 0xDC00 && cp <= 0xDFFF) { P = esc; fail(5); return; }
        if (cp >= 0xD800 && cp <= 0xDBFF) {
            if (P + 1 >= N || S[P] != '\\' || S[P + 1] != 'u') { fail(5); return; }
            uint32_t lo_at = P;
            P += 2;
            int32_t lo = hex4();
            if (lo < 0) return;
            if (lo < 0xDC00 || lo > 0xDFFF) { P = lo_at; fail(5); return; }
            cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
        }
        if (cp == 0 && ${NUL}) { P = esc; fail(4); return; }
        if (cp < 0x20 || cp == '"' || cp == '\\') {
            for (uint32_t i = esc; i < esc + 6; i++) put(S[i]);
            continue;
        }
        utf8((uint32_t)cp);
    }
}

static void number(void) {
    uint32_t digits = 0;
    if (S[P] == '-') { put('-'); P++; }
    if (P >= N) { fail(2); return; }
    if (S[P] == '0') {
        put('0');
        P++;
        digits = 1;
        if (is_digit(P)) { fail(6); return; }
    } else if (is_digit(P)) {
        while (is_digit(P)) {
            if (++digits > ${MAX_DIGITS}) { fail(6); return; }
            put(S[P]);
            P++;
        }
    } else { fail(6); return; }
    if (P < N && S[P] == '.') {
        put('.');
        P++;
        if (!is_digit(P)) { bad(6); return; }
        while (is_digit(P)) {
            if (++digits > ${MAX_DIGITS}) { fail(6); return; }
            put(S[P]);
            P++;
        }
    }
    if (P < N && (S[P] | 0x20) == 'e') {
        put(S[P]);
        P++;
        if (P < N && (S[P] == '+' || S[P] == '-')) { put(S[P]); P++; }
        if (!is_digit(P)) { bad(6); return; }
        while (is_digit(P)) { put(S[P]); P++; }
    }
}

static void literal(const char *w) {
    while (*w) {
        if (P >= N) { fail(2); return; }
        if (S[P] != (uint8_t)*w) { fail(1); return; }
        put(S[P]);
        P++;
        w++;
    }
}

static void value(void);

static void container(uint8_t close) {
    if (DEPTH >= ${MAX_DEPTH}) { fail(7); return; }
    DEPTH++;
    put(S[P]);
    P++;
    ws();
    if (P < N && S[P] == close) { put(close); P++; DEPTH--; return; }
    for (;;) {
        if (ERR) return;
        if (close == '}') {
            if (P >= N || S[P] != '"') { bad(1); return; }
            string();
            if (ERR) return;
            ws();
            if (P >= N || S[P] != ':') { bad(1); return; }
            put(':');
            P++;
        }
        value();
        if (ERR) return;
        ws();
        if (P >= N) { fail(2); return; }
        if (S[P] == close) { put(close); P++; DEPTH--; return; }
        if (S[P] != ',') { fail(1); return; }
        P++;
        ws();
        if (${TRAIL} && P < N && S[P] == close) { put(close); P++; DEPTH--; return; }
        put(',');
    }
}

static void value(void) {
    ws();
    if (P >= N) { fail(2); return; }
    uint8_t c = S[P];
    if (c == '{') container('}');
    else if (c == '[') container(']');
    else if (c == '"') string();
    else if (c == '-' || (c >= '0' && c <= '9')) number();
    else if (c == 't') literal("true");
    else if (c == 'f') literal("false");
    else if (c == 'n') literal("null");
    else fail(1);
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    S = in; N = n; P = 0; O = out; W = 0; CAP = cap; DEPTH = 0; ERR = 0;
    value();
    if (!ERR) {
        ws();
        if (P < N) fail(9);
    }
    return ERR ? ERR : (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
struct J<'a> { s: &'a [u8], o: &'a mut [u8], p: usize, w: usize, depth: u32, err: i32 }

fn hexval(c: u8) -> i32 {
    match c {
        b'0'..=b'9' => (c - b'0') as i32,
        b'a'..=b'f' => (c - b'a' + 10) as i32,
        b'A'..=b'F' => (c - b'A' + 10) as i32,
        _ => -1,
    }
}

impl<'a> J<'a> {
    fn fail(&mut self, kind: i32) { if self.err == 0 { self.err = -(kind * 8192 + self.p as i32); } }
    fn bad(&mut self, kind: i32) { let k = if self.p >= self.s.len() { 2 } else { kind }; self.fail(k); }
    fn at(&self) -> Option<u8> { self.s.get(self.p).copied() }
    fn put(&mut self, b: u8) {
        if self.err != 0 { return; }
        if self.w >= self.o.len() { self.fail(8); return; }
        self.o[self.w] = b;
        self.w += 1;
    }
    fn ws(&mut self) { while let Some(b' ' | b'\t' | b'\n' | b'\r') = self.at() { self.p += 1; } }
    fn is_digit(&self, i: usize) -> bool { matches!(self.s.get(i), Some(b'0'..=b'9')) }

    fn hex4(&mut self) -> i32 {
        let mut v: u32 = 0;
        for _ in 0..4 {
            let Some(c) = self.at() else { self.fail(2); return -1; };
            let d = hexval(c);
            if d < 0 { self.fail(4); return -1; }
            v = v * 16 + d as u32;
            self.p += 1;
        }
        v as i32
    }

    fn utf8(&mut self, cp: u32) {
        if cp < 0x80 { self.put(cp as u8); }
        else if cp < 0x800 {
            self.put((0xC0 | (cp >> 6)) as u8);
            self.put((0x80 | (cp & 0x3F)) as u8);
        } else if cp < 0x10000 {
            self.put((0xE0 | (cp >> 12)) as u8);
            self.put((0x80 | ((cp >> 6) & 0x3F)) as u8);
            self.put((0x80 | (cp & 0x3F)) as u8);
        } else {
            self.put((0xF0 | (cp >> 18)) as u8);
            self.put((0x80 | ((cp >> 12) & 0x3F)) as u8);
            self.put((0x80 | ((cp >> 6) & 0x3F)) as u8);
            self.put((0x80 | (cp & 0x3F)) as u8);
        }
    }

    fn string(&mut self) {
        self.put(b'"');
        self.p += 1;
        loop {
            if self.err != 0 { return; }
            let Some(b) = self.at() else { self.fail(2); return; };
            let c = b as i8;
            if b == b'"' { self.put(b'"'); self.p += 1; return; }
            if c < 0x20 { self.fail(3); return; }
            if b != b'\\' { self.put(b); self.p += 1; continue; }
            let esc = self.p;
            self.p += 1;
            let Some(e) = self.at() else { self.fail(2); return; };
            if matches!(e, b'"' | b'\\' | b'/' | b'b' | b'f' | b'n' | b'r' | b't') {
                self.put(b'\\');
                self.put(e);
                self.p += 1;
                continue;
            }
            if e != b'u' { self.fail(4); return; }
            self.p += 1;
            let mut cp = self.hex4();
            if cp < 0 { return; }
            if (0xDC00..=0xDFFF).contains(&cp) { self.p = esc; self.fail(5); return; }
            if (0xD800..=0xDBFF).contains(&cp) {
                if self.p + 1 >= self.s.len() || self.s[self.p] != b'\\' || self.s[self.p + 1] != b'u' { self.fail(5); return; }
                let lo_at = self.p;
                self.p += 2;
                let lo = self.hex4();
                if lo < 0 { return; }
                if !(0xDC00..=0xDFFF).contains(&lo) { self.p = lo_at; self.fail(5); return; }
                cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
            }
            if cp == 0 && ${NUL} != 0 { self.p = esc; self.fail(4); return; }
            if cp < 0x20 || cp == b'"' as i32 || cp == b'\\' as i32 {
                for i in esc..esc + 6 { let x = self.s[i]; self.put(x); }
                continue;
            }
            self.utf8(cp as u32);
        }
    }

    fn number(&mut self) {
        let mut digits: u32 = 0;
        if self.s[self.p] == b'-' { self.put(b'-'); self.p += 1; }
        if self.p >= self.s.len() { self.fail(2); return; }
        if self.s[self.p] == b'0' {
            self.put(b'0');
            self.p += 1;
            digits = 1;
            if self.is_digit(self.p) { self.fail(6); return; }
        } else if self.is_digit(self.p) {
            while self.is_digit(self.p) {
                digits += 1;
                if digits > ${MAX_DIGITS} { self.fail(6); return; }
                let x = self.s[self.p];
                self.put(x);
                self.p += 1;
            }
        } else { self.fail(6); return; }
        if self.at() == Some(b'.') {
            self.put(b'.');
            self.p += 1;
            if !self.is_digit(self.p) { self.bad(6); return; }
            while self.is_digit(self.p) {
                digits += 1;
                if digits > ${MAX_DIGITS} { self.fail(6); return; }
                let x = self.s[self.p];
                self.put(x);
                self.p += 1;
            }
        }
        if let Some(x @ (b'e' | b'E')) = self.at() {
            self.put(x);
            self.p += 1;
            if let Some(x @ (b'+' | b'-')) = self.at() { self.put(x); self.p += 1; }
            if !self.is_digit(self.p) { self.bad(6); return; }
            while self.is_digit(self.p) { let x = self.s[self.p]; self.put(x); self.p += 1; }
        }
    }

    fn literal(&mut self, w: &[u8]) {
        for &ch in w {
            let Some(b) = self.at() else { self.fail(2); return; };
            if b != ch { self.fail(1); return; }
            self.put(b);
            self.p += 1;
        }
    }

    fn container(&mut self, close: u8) {
        if self.depth >= ${MAX_DEPTH} { self.fail(7); return; }
        self.depth += 1;
        let open = self.s[self.p];
        self.put(open);
        self.p += 1;
        self.ws();
        if self.at() == Some(close) { self.put(close); self.p += 1; self.depth -= 1; return; }
        loop {
            if self.err != 0 { return; }
            if close == b'}' {
                if self.at() != Some(b'"') { self.bad(1); return; }
                self.string();
                if self.err != 0 { return; }
                self.ws();
                if self.at() != Some(b':') { self.bad(1); return; }
                self.put(b':');
                self.p += 1;
            }
            self.value();
            if self.err != 0 { return; }
            self.ws();
            let Some(c) = self.at() else { self.fail(2); return; };
            if c == close { self.put(close); self.p += 1; self.depth -= 1; return; }
            if c != b',' { self.fail(1); return; }
            self.p += 1;
            self.ws();
            if ${TRAIL} != 0 && self.at() == Some(close) { self.put(close); self.p += 1; self.depth -= 1; return; }
            self.put(b',');
        }
    }

    fn value(&mut self) {
        self.ws();
        let Some(c) = self.at() else { self.fail(2); return; };
        match c {
            b'{' => self.container(b'}'),
            b'[' => self.container(b']'),
            b'"' => self.string(),
            b'-' | b'0'..=b'9' => self.number(),
            b't' => self.literal(b"true"),
            b'f' => self.literal(b"false"),
            b'n' => self.literal(b"null"),
            _ => self.fail(1),
        }
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut j = J { s: input, o: out, p: 0, w: 0, depth: 0, err: 0 };
    j.value();
    if j.err == 0 {
        j.ws();
        if j.p < j.s.len() { j.fail(9); }
    }
    if j.err != 0 { j.err } else { j.w as i32 }
}
"""

# Plausible slip: raw string bytes compared as unsigned, so UTF-8 bytes pass instead of failing kind 3.
RUST_NAIVE = RUST_REFERENCE.replace("if c < 0x20 { self.fail(3); return; }", "if b < 0x20 { self.fail(3); return; }")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    return {"MAX_DEPTH": rng.choice([3, 5, 8, 12]), "TRAIL": rng.randint(0, 1),
            "MAX_DIGITS": rng.choice([6, 10, 17]), "NUL": rng.randint(0, 1)}


_NUMS = ["0", "-0", "7", "-12", "3.25", "0.5e-3", "1E9", "2e+10", "-0.0", "01", "-", "1.", "1e", "1e+",
         ".5", "+1", "-a", "00", "1.2.3", "123456", "1234567", "12345.6789", "1234567890", "12345678901",
         "12345678901234567", "123456789012345678", "9.99999e999"]
_ESC = ["\\n", "\\t", "\\\"", "\\\\", "\\/", "\\b", "\\u0041", "\\u00e9", "\\u00E9", "\\u20AC", "\\u0000",
        "\\u001f", "\\u001F", "\\u0022", "\\u005C", "\\uD83D\\uDE00", "\\ud834\\udd1e", "\\uDBFF\\uDFFF",
        "\\uD800", "\\uDC00", "\\uD800\\u0041", "\\uD800x", "\\uD800\\n", "\\u12G4", "\\x", "\\u7FF", "\\u07FF",
        "\\u0800", "\\uFFFF"]
_RAW = ["a", "Hello", " ", "k", "é".encode().decode("latin-1"), "\x7f", "\x01", "\t", "\xff"]


def _ws(rng):
    return rng.choice(["", "", "", " ", "\n  ", "\t", "\r\n"])


def _string(rng):
    parts = [rng.choice(_ESC) if rng.random() < 0.4 else rng.choice(_RAW) for _ in range(rng.randint(0, 4))]
    if rng.random() < 0.6:
        parts = [x for x in parts if x not in ("\x01", "\t", "\xff", "é".encode().decode("latin-1"))
                 and not x.startswith(("\\uD800", "\\uDC00", "\\u12", "\\x", "\\u7FF"))]
    return '"' + "".join(parts) + '"'


def _value(rng, p, d=0):
    k = rng.random()
    if d < p["MAX_DEPTH"] + 1 and k < 0.35:
        items = [_value(rng, p, d + 1) for _ in range(rng.randint(0, 3))]
        if rng.random() < 0.5:
            body = ("," + _ws(rng)).join(_ws(rng) + _string(rng) + _ws(rng) + ":" + _ws(rng) + v for v in items)
            o, c = "{", "}"
        else:
            body = ("," + _ws(rng)).join(_ws(rng) + v for v in items)
            o, c = "[", "]"
        if items and rng.random() < 0.15:
            body += ","
        return o + body + _ws(rng) + c
    if k < 0.6:
        return _string(rng)
    if k < 0.85:
        return rng.choice(_NUMS[:9] if rng.random() < 0.7 else _NUMS)
    return rng.choice(["true", "false", "null", "tru", "nul", "falsey", "True"])


def inputs(rng, p):
    cases = []
    for _ in range(6):
        src = _ws(rng) + _value(rng, p) + _ws(rng)
        if rng.random() < 0.1:
            src += rng.choice(["x", "1", "{}", " ]"])
        b = bytearray(src.encode("latin-1"))
        if rng.random() < 0.2 and b:  # one-byte damage to reach error paths
            b[rng.randrange(len(b))] = rng.choice(b'{}[],:"\\ u0e-.x\x80')
        if rng.random() < 0.1 and len(b) > 1:  # truncation
            b = b[:rng.randrange(1, len(b))]
        if rng.random() < 0.05:
            k = rng.randint(1, 14)
            b = bytearray(b"[" * k + b"1" + b"]" * k)
        cases.append((bytes(b[:4096]), rng.choice([0, 3, 9, 4096, 4096, 4096])))
    return cases
