"""url_norm: a whole-program family. An RFC 3986 URL normaliser in one C file with global state.
The scheme is lower-cased. With an authority ("//"), the host is lower-cased, the userinfo kept, and
the port dropped when it is empty or numerically equal to ${PORT}. Every component has its percent-escapes
normalised: an escape of an unreserved byte (ALPHA DIGIT - . _ ~) is decoded, any other escape gets
upper-case hex. When bit 1 of ${MODE} is set, raw bytes <= 0x20 or >= 0x7f are escaped too. The path
then loses its dot segments (RFC 3986 5.2.4), and an empty path after an authority becomes "/". When
bit 0 of ${MODE} is set the fragment is dropped.

Traps for translators:
  * escapes are decoded before dot-segment removal, so "%2E%2e" is a ".." segment, while "%2F" stays
    an escaped slash and never splits a segment;
  * the host is lower-cased byte by byte as it is emitted, so decoded letters are lowered but the hex
    of a kept escape stays upper case;
  * the port is compared as a number ("080" equals 80) but printed as written; a '[' anywhere in the
    host is refused (no IP literals);
  * a dropped fragment is never parsed, so a bad escape in it is not an error;
  * errors are -(kind*65536 + offset): 1 bad scheme (at 0 or at the byte that ends it), 2 bad host
    or port byte, 3 bad escape (at the '%'), 7 output full (at the input length)."""
NAME = "url_norm"

C = r"""
#define TMAX 12288

static uint8_t *O;
static uint32_t W, CAP;
static int FULL, SINK, LOW;
static const uint8_t *S;
static uint8_t T[TMAX], P[TMAX];
static uint32_t TL, PL;
static const char HEX[] = "0123456789ABCDEF";

static int32_t err(int32_t kind, uint32_t pos) { return -(kind * 65536 + (int32_t)pos); }

static void put(uint8_t c) {
    if (W >= CAP) { FULL = 1; return; }
    O[W++] = c;
}

static void emit(uint8_t c) {
    if (LOW && c >= 'A' && c <= 'Z') c = (uint8_t)(c + 32);
    if (SINK) T[TL++] = c;
    else put(c);
}

static void emit_esc(uint8_t d) {
    int low = LOW;
    LOW = 0;
    emit('%');
    emit((uint8_t)HEX[d >> 4]);
    emit((uint8_t)HEX[d & 15]);
    LOW = low;
}

static int hexv(uint8_t c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
}

static int alpha(uint8_t c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'); }
static int digit(uint8_t c) { return c >= '0' && c <= '9'; }
static int unreserved(uint8_t c) { return alpha(c) || digit(c) || c == '-' || c == '.' || c == '_' || c == '~'; }

static int32_t norm(uint32_t a, uint32_t b) {
    uint32_t i;
    for (i = a; i < b; i++) {
        uint8_t c = S[i];
        if (c == '%') {
            int h, l;
            if (i + 2 >= b || (h = hexv(S[i + 1])) < 0 || (l = hexv(S[i + 2])) < 0) return err(3, i);
            uint8_t d = (uint8_t)(h * 16 + l);
            if (unreserved(d)) emit(d);
            else emit_esc(d);
            i += 2;
        } else if ((${MODE} & 2) && (c <= 0x20 || c >= 0x7f)) {
            emit_esc(c);
        } else {
            emit(c);
        }
    }
    return 0;
}

static void pop(void) {
    while (PL > 0 && P[PL - 1] != '/') PL--;
    if (PL > 0) PL--;
}

static void dots(void) {
    uint32_t i = 0, n = TL;
    PL = 0;
    while (i < n) {
        uint32_t r = n - i;
        uint8_t *t = T + i;
        if (r >= 3 && t[0] == '.' && t[1] == '.' && t[2] == '/') i += 3;
        else if (r >= 2 && t[0] == '.' && t[1] == '/') i += 2;
        else if (r >= 3 && t[0] == '/' && t[1] == '.' && t[2] == '/') i += 2;
        else if (r == 2 && t[0] == '/' && t[1] == '.') { i += 1; T[i] = '/'; }
        else if (r >= 4 && t[0] == '/' && t[1] == '.' && t[2] == '.' && t[3] == '/') { i += 3; pop(); }
        else if (r == 3 && t[0] == '/' && t[1] == '.' && t[2] == '.') { i += 2; T[i] = '/'; pop(); }
        else if ((r == 1 && t[0] == '.') || (r == 2 && t[0] == '.' && t[1] == '.')) i = n;
        else {
            if (T[i] == '/') P[PL++] = T[i++];
            while (i < n && T[i] != '/') P[PL++] = T[i++];
        }
    }
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t i = 0, a, k;
    int32_t r;
    int auth = 0;
    O = out; W = 0; CAP = cap; FULL = 0; S = in; SINK = 0; LOW = 0; TL = 0; PL = 0;
    if (n == 0 || !alpha(in[0])) return err(1, 0);
    while (i < n && (alpha(in[i]) || digit(in[i]) || in[i] == '+' || in[i] == '-' || in[i] == '.')) i++;
    if (i >= n || in[i] != ':') return err(1, i);
    for (a = 0; a < i; a++) put(alpha(in[a]) && in[a] <= 'Z' ? (uint8_t)(in[a] + 32) : in[a]);
    put(':');
    i++;
    if (i + 1 < n && in[i] == '/' && in[i + 1] == '/') {
        uint32_t at, colon;
        auth = 1;
        i += 2;
        put('/');
        put('/');
        a = i;
        while (i < n && in[i] != '/' && in[i] != '?' && in[i] != '#') i++;
        at = a;
        for (k = a; k < i; k++) if (in[k] == '@') at = k + 1;
        if (at > a) {
            if ((r = norm(a, at - 1))) return r;
            put('@');
        }
        colon = i;
        for (k = at; k < i; k++) {
            if (in[k] == '[') return err(2, k);
            if (in[k] == ':') colon = k;
        }
        for (k = colon + 1; k < i; k++) if (!digit(in[k])) return err(2, k);
        LOW = 1;
        r = norm(at, colon);
        LOW = 0;
        if (r) return r;
        if (colon + 1 < i) {
            uint32_t v = 0;
            for (k = colon + 1; k < i; k++) if (v < 100000) v = v * 10 + (uint32_t)(in[k] - '0');
            if (v != ${PORT}) for (k = colon; k < i; k++) put(in[k]);
        }
    }
    a = i;
    while (i < n && in[i] != '?' && in[i] != '#') i++;
    SINK = 1;
    r = norm(a, i);
    SINK = 0;
    if (r) return r;
    dots();
    if (auth && PL == 0) put('/');
    for (k = 0; k < PL; k++) put(P[k]);
    if (i < n && in[i] == '?') {
        a = ++i;
        while (i < n && in[i] != '#') i++;
        put('?');
        if ((r = norm(a, i))) return r;
    }
    if (i < n && !(${MODE} & 1)) {
        put('#');
        if ((r = norm(i + 1, n))) return r;
    }
    if (FULL) return err(7, n);
    return (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
const TMAX: usize = 12288;
const HEX: &[u8; 16] = b"0123456789ABCDEF";

fn err(kind: i32, pos: usize) -> i32 { -(kind * 65536 + pos as i32) }
fn hexv(c: u8) -> Option<u8> { (c as char).to_digit(16).map(|d| d as u8) }
fn unreserved(c: u8) -> bool { c.is_ascii_alphanumeric() || c == b'-' || c == b'.' || c == b'_' || c == b'~' }

struct N<'a, 'b> {
    s: &'a [u8],
    o: &'b mut [u8],
    w: usize,
    full: bool,
    sink: bool,
    low: bool,
    t: [u8; TMAX],
    tl: usize,
    p: [u8; TMAX],
    pl: usize,
}

impl<'a, 'b> N<'a, 'b> {
    fn put(&mut self, c: u8) {
        if self.w >= self.o.len() { self.full = true; return; }
        self.o[self.w] = c;
        self.w += 1;
    }
    fn emit(&mut self, c: u8) {
        let c = if self.low { c.to_ascii_lowercase() } else { c };
        if self.sink { self.t[self.tl] = c; self.tl += 1; } else { self.put(c); }
    }
    fn emit_esc(&mut self, d: u8) {
        let low = self.low;
        self.low = false;
        self.emit(b'%');
        self.emit(HEX[(d >> 4) as usize]);
        self.emit(HEX[(d & 15) as usize]);
        self.low = low;
    }
    fn norm(&mut self, a: usize, b: usize) -> Result<(), i32> {
        let mut i = a;
        while i < b {
            let c = self.s[i];
            if c == b'%' {
                if i + 2 >= b { return Err(err(3, i)); }
                let (h, l) = match (hexv(self.s[i + 1]), hexv(self.s[i + 2])) {
                    (Some(h), Some(l)) => (h, l),
                    _ => return Err(err(3, i)),
                };
                let d = h * 16 + l;
                if unreserved(d) { self.emit(d); } else { self.emit_esc(d); }
                i += 2;
            } else if (${MODE} & 2) != 0 && (c <= 0x20 || c >= 0x7f) {
                self.emit_esc(c);
            } else {
                self.emit(c);
            }
            i += 1;
        }
        Ok(())
    }
    fn pop(&mut self) {
        while self.pl > 0 && self.p[self.pl - 1] != b'/' { self.pl -= 1; }
        if self.pl > 0 { self.pl -= 1; }
    }
    fn dots(&mut self) {
        let n = self.tl;
        let mut i = 0;
        self.pl = 0;
        while i < n {
            let t = &self.t[i..n];
            if t.starts_with(b"../") { i += 3; }
            else if t.starts_with(b"./") { i += 2; }
            else if t.starts_with(b"/./") { i += 2; }
            else if t == b"/." { i += 1; self.t[i] = b'/'; }
            else if t.starts_with(b"/../") { i += 3; self.pop(); }
            else if t == b"/.." { i += 2; self.t[i] = b'/'; self.pop(); }
            else if t == b"." || t == b".." { i = n; }
            else {
                if self.t[i] == b'/' { self.p[self.pl] = b'/'; self.pl += 1; i += 1; }
                while i < n && self.t[i] != b'/' { self.p[self.pl] = self.t[i]; self.pl += 1; i += 1; }
            }
        }
    }
}

fn run(x: &mut N) -> Result<(), i32> {
    let s = x.s;
    let n = s.len();
    if n == 0 || !s[0].is_ascii_alphabetic() { return Err(err(1, 0)); }
    let mut i = 0;
    while i < n && (s[i].is_ascii_alphanumeric() || s[i] == b'+' || s[i] == b'-' || s[i] == b'.') { i += 1; }
    if i >= n || s[i] != b':' { return Err(err(1, i)); }
    for k in 0..i { x.put(s[k].to_ascii_lowercase()); }
    x.put(b':');
    i += 1;
    let mut auth = false;
    if i + 1 < n && s[i] == b'/' && s[i + 1] == b'/' {
        auth = true;
        i += 2;
        x.put(b'/');
        x.put(b'/');
        let a = i;
        while i < n && s[i] != b'/' && s[i] != b'?' && s[i] != b'#' { i += 1; }
        let at = match s[a..i].iter().rposition(|&c| c == b'@') { Some(k) => a + k + 1, None => a };
        if at > a {
            x.norm(a, at - 1)?;
            x.put(b'@');
        }
        let mut colon = i;
        for k in at..i {
            if s[k] == b'[' { return Err(err(2, k)); }
            if s[k] == b':' { colon = k; }
        }
        for k in colon + 1..i { if !s[k].is_ascii_digit() { return Err(err(2, k)); } }
        x.low = true;
        let r = x.norm(at, colon);
        x.low = false;
        r?;
        if colon + 1 < i {
            let mut v = 0u32;
            for k in colon + 1..i { if v < 100000 { v = v * 10 + (s[k] - b'0') as u32; } }
            if v != ${PORT} { for k in colon..i { x.put(s[k]); } }
        }
    }
    let a = i;
    while i < n && s[i] != b'?' && s[i] != b'#' { i += 1; }
    x.sink = true;
    let r = x.norm(a, i);
    x.sink = false;
    r?;
    x.dots();
    if auth && x.pl == 0 { x.put(b'/'); }
    for k in 0..x.pl { let c = x.p[k]; x.put(c); }
    if i < n && s[i] == b'?' {
        i += 1;
        let a = i;
        while i < n && s[i] != b'#' { i += 1; }
        x.put(b'?');
        x.norm(a, i)?;
    }
    if i < n && (${MODE} & 1) == 0 {
        x.put(b'#');
        x.norm(i + 1, n)?;
    }
    Ok(())
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut x = N { s: input, o: out, w: 0, full: false, sink: false, low: false,
                    t: [0; TMAX], tl: 0, p: [0; TMAX], pl: 0 };
    if let Err(e) = run(&mut x) { return e; }
    if x.full { return err(7, input.len()); }
    x.w as i32
}
"""

# Plausible slip: ".." removes the last segment but leaves its slash behind.
RUST_NAIVE = RUST_REFERENCE.replace("        if self.pl > 0 { self.pl -= 1; }\n", "")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    return {"PORT": rng.choice([80, 443, 8080, 21]), "MODE": rng.randint(0, 3)}


SEGS = ["a", "b", "docs", ".", "..", "%2E", "%2e%2E", "%7E", "%7euser", "%2F", "%2f", "c d",
        "caf\xe9", "", "A%41", "x.y", "%41%42"]


def inputs(rng, p):
    cases = []
    for _ in range(6):
        scheme = rng.choice(["http", "HTTP", "Https", "h2+x.y-z", "mailto", "http", "FILE"]) if rng.random() < 0.9 else rng.choice(["1abc", "", "ht tp"])
        url = scheme + ":"
        if rng.random() < 0.75:
            url += "//"
            if rng.random() < 0.25:
                url += rng.choice(["User:Pa%73s@", "a@b@", "%7Eme@", "u%zz@" if rng.random() < 0.3 else "me@"])
            url += rng.choice(["Example.COM", "ex%41mple.com", "%7euser.org", "HOST", "h%2Fx", "", "[::1]" if rng.random() < 0.3 else "a.b"])
            url += rng.choice(["", "", ":", ":%d" % p["PORT"], ":0%d" % p["PORT"], ":8081", ":99999999", ":x1" if rng.random() < 0.3 else ""])
        k = rng.randint(0, 6)
        path = "/".join(rng.choice(SEGS) for _ in range(k))
        if rng.random() < 0.8 and (k or rng.random() < 0.5):
            path = "/" + path
        if rng.random() < 0.3:
            path += "/"
        if rng.random() < 0.12:
            path += rng.choice(["/%zz", "/%4", "%"])
        url += path
        if rng.random() < 0.4:
            url += "?" + rng.choice(["q=1&x=%7e", "a%2Fb", "", "s p", "../x", "%G1" if rng.random() < 0.3 else "k"])
        if rng.random() < 0.3:
            url += "#" + rng.choice(["frag", "%7Euser", "%%", "a/../b", "%41"])
        b = bytearray(url.encode("latin-1"))
        if rng.random() < 0.08 and b:
            b[rng.randrange(len(b))] = rng.choice(b"%/.:@?#[\x00\xff ")
        cases.append((bytes(b[:4096]), rng.choice([4, 20, 4096, 4096, 4096])))
    return cases
