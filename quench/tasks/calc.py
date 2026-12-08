"""calc: a whole-program family. A legacy-style C expression interpreter (~200 lines, global state,
recursive descent through 12 precedence levels). Statements are separated by ';' or newline; each
prints its value in decimal. Variables a-z persist across statements.

Traps for translators: && || ?: evaluate the skipped side with side effects off, so `0 && 1/0` is
fine and `0 && (a = 1)` leaves a alone; literals with a leading 0 are octal when ${OCTAL} is 1; char
literals go through signed `char`; errors return -(kind*8192 + position of the parser when it failed);
comments start with byte ${COMMENT}; and only the first error counts."""
NAME = "calc"

C = r"""
static const uint8_t *S;
static uint32_t N, P, DEPTH;
static int32_t ERR;
static int32_t V[26];

static void fail(int32_t kind) { if (!ERR) ERR = -(kind * 8192 + (int32_t)P); }
static int enter(void) { if (++DEPTH > ${MAX_DEPTH}) { fail(6); return 0; } return 1; }

static void skip(void) {
    while (P < N) {
        uint8_t c = S[P];
        if (c == ' ' || c == '\t' || c == '\r') P++;
        else if (c == ${COMMENT}) { while (P < N && S[P] != '\n') P++; }
        else break;
    }
}
static int peek(void) { skip(); return P < N ? S[P] : -1; }
static int peek2(void) { return P + 1 < N ? S[P + 1] : -1; }
static int is_alpha(uint8_t c) { return (uint8_t)(c | 32) >= 'a' && (uint8_t)(c | 32) <= 'z'; }

static int32_t assign(int ev);

static int32_t number(void) {
    uint32_t v = 0;
    if (S[P] == '0' && (peek2() == 'x' || peek2() == 'X')) {
        P += 2;
        uint32_t start = P;
        while (P < N) {
            uint8_t c = S[P];
            uint32_t d;
            if (c >= '0' && c <= '9') d = c - '0';
            else if (c >= 'a' && c <= 'f') d = c - 'a' + 10;
            else if (c >= 'A' && c <= 'F') d = c - 'A' + 10;
            else break;
            v = v * 16 + d;
            P++;
        }
        if (P == start) { fail(4); return 0; }
        return (int32_t)v;
    }
    uint32_t base = (${OCTAL} && S[P] == '0') ? 8 : 10;
    while (P < N && S[P] >= '0' && S[P] <= '9') {
        uint32_t d = S[P] - '0';
        if (d >= base) { fail(4); return 0; }
        v = v * base + d;
        P++;
    }
    return (int32_t)v;
}

static int32_t primary(int ev) {
    int c = peek();
    if (c < 0) { fail(1); return 0; }
    if (c == '(') {
        if (!enter()) return 0;
        P++;
        int32_t v = assign(ev);
        if (peek() != ')') { fail(1); return 0; }
        P++;
        DEPTH--;
        return v;
    }
    if (c >= '0' && c <= '9') {
        int32_t v = number();
        if (!ERR && P < N && is_alpha(S[P])) fail(4);
        return v;
    }
    if (c >= 'a' && c <= 'z') {
        P++;
        if (P < N && (is_alpha(S[P]) || (S[P] >= '0' && S[P] <= '9') || S[P] == '_')) { fail(5); return 0; }
        return V[c - 'a'];
    }
    if (c == '\'') {
        P++;
        if (P >= N) { fail(8); return 0; }
        int32_t v = (char)S[P++];
        if (v == '\\') {
            if (P >= N) { fail(8); return 0; }
            uint8_t e = S[P++];
            v = e == 'n' ? 10 : e == 't' ? 9 : e == '0' ? 0 : (char)e;
        }
        if (P >= N || S[P] != '\'') { fail(8); return 0; }
        P++;
        return v;
    }
    fail(1);
    return 0;
}

static int32_t unary(int ev) {
    int c = peek();
    if (c != '-' && c != '!' && c != '~') return primary(ev);
    if (!enter()) return 0;
    P++;
    int32_t v = unary(ev);
    DEPTH--;
    if (c == '-') return (int32_t)(0u - (uint32_t)v);
    if (c == '!') return v == 0;
    return ~v;
}

static int32_t mul(int ev) {
    int32_t v = unary(ev);
    for (;;) {
        int c = peek();
        if (c != '*' && c != '/' && c != '%') return v;
        P++;
        int32_t r = unary(ev);
        if (ERR) return 0;
        if (c == '*') v = (int32_t)((uint32_t)v * (uint32_t)r);
        else if (!ev) v = 0;
        else if (r == 0) { fail(2); return 0; }
        else if (v == INT32_MIN && r == -1) { fail(3); return 0; }
        else v = c == '/' ? v / r : v % r;
    }
}

static int32_t add(int ev) {
    int32_t v = mul(ev);
    for (;;) {
        int c = peek();
        if (c != '+' && c != '-') return v;
        P++;
        int32_t r = mul(ev);
        v = (int32_t)(c == '+' ? (uint32_t)v + (uint32_t)r : (uint32_t)v - (uint32_t)r);
    }
}

static int32_t shift(int ev) {
    int32_t v = add(ev);
    for (;;) {
        int c = peek();
        if (!((c == '<' || c == '>') && peek2() == c)) return v;
        P += 2;
        uint32_t r = (uint32_t)add(ev) & ${SHIFT_MASK};
        v = c == '<' ? (int32_t)((uint32_t)v << r) : v >> r;
    }
}

static int32_t rel(int ev) {
    int32_t v = shift(ev);
    for (;;) {
        int c = peek();
        if (c != '<' && c != '>') return v;
        int eq = peek2() == '=';
        P += eq ? 2 : 1;
        int32_t r = shift(ev);
        if (c == '<') v = eq ? v <= r : v < r;
        else v = eq ? v >= r : v > r;
    }
}

static int32_t equality(int ev) {
    int32_t v = rel(ev);
    for (;;) {
        int c = peek();
        if (!((c == '=' || c == '!') && peek2() == '=')) return v;
        P += 2;
        int32_t r = rel(ev);
        v = c == '=' ? v == r : v != r;
    }
}

static int32_t band(int ev) {
    int32_t v = equality(ev);
    while (peek() == '&' && peek2() != '&') { P++; v &= equality(ev); }
    return v;
}

static int32_t bxor(int ev) {
    int32_t v = band(ev);
    while (peek() == '^') { P++; v ^= band(ev); }
    return v;
}

static int32_t bor(int ev) {
    int32_t v = bxor(ev);
    while (peek() == '|' && peek2() != '|') { P++; v |= bxor(ev); }
    return v;
}

static int32_t land(int ev) {
    int32_t v = bor(ev);
    while (peek() == '&' && peek2() == '&') {
        P += 2;
        int32_t r = bor(ev && v != 0);
        v = v != 0 && r != 0;
    }
    return v;
}

static int32_t lor(int ev) {
    int32_t v = land(ev);
    while (peek() == '|' && peek2() == '|') {
        P += 2;
        int32_t r = land(ev && v == 0);
        v = v != 0 || r != 0;
    }
    return v;
}

static int32_t cond(int ev) {
    int32_t c = lor(ev);
    if (peek() != '?') return c;
    P++;
    int32_t a = assign(ev && c != 0);
    if (peek() != ':') { fail(1); return 0; }
    P++;
    int32_t b = assign(ev && c == 0);
    return c != 0 ? a : b;
}

static int32_t assign(int ev) {
    int c = peek();
    if (c >= 'a' && c <= 'z') {
        uint32_t save = P;
        P++;
        if (peek() == '=' && peek2() != '=') {
            if (!enter()) return 0;
            P++;
            int32_t v = assign(ev);
            DEPTH--;
            if (ev && !ERR) V[c - 'a'] = v;
            return v;
        }
        P = save;
    }
    return cond(ev);
}

static uint32_t emit(uint8_t *out, uint32_t cap, uint32_t w, int32_t v) {
    char buf[12];
    uint32_t k = 0;
    uint32_t u = v < 0 ? 0u - (uint32_t)v : (uint32_t)v;
    do { buf[k++] = (char)('0' + u % 10); u /= 10; } while (u);
    if (w + k + (v < 0) + 1 > cap) { fail(7); return w; }
    if (v < 0) out[w++] = '-';
    while (k) out[w++] = (uint8_t)buf[--k];
    out[w++] = '\n';
    return w;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    S = in; N = n; P = 0; ERR = 0; DEPTH = 0;
    for (int i = 0; i < 26; i++) V[i] = 0;
    uint32_t w = 0;
    for (;;) {
        int c = peek();
        if (c < 0) break;
        if (c == ';' || c == '\n') { P++; continue; }
        int32_t v = assign(1);
        if (!ERR) { c = peek(); if (c >= 0 && c != ';' && c != '\n') fail(1); }
        if (ERR) return ERR;
        w = emit(out, cap, w, v);
        if (ERR) return ERR;
    }
    return (int32_t)w;
}
"""

RUST_REFERENCE = r"""
#![no_std]
struct Calc<'a> { s: &'a [u8], p: usize, depth: u32, err: i32, v: [i32; 26] }

impl<'a> Calc<'a> {
    fn fail(&mut self, kind: i32) { if self.err == 0 { self.err = -(kind * 8192 + self.p as i32); } }
    fn enter(&mut self) -> bool {
        self.depth += 1;
        if self.depth > ${MAX_DEPTH} { self.fail(6); return false; }
        true
    }
    fn skip(&mut self) {
        while self.p < self.s.len() {
            let c = self.s[self.p];
            if c == b' ' || c == b'\t' || c == b'\r' { self.p += 1; }
            else if c == ${COMMENT} { while self.p < self.s.len() && self.s[self.p] != b'\n' { self.p += 1; } }
            else { break; }
        }
    }
    fn peek(&mut self) -> i32 { self.skip(); if self.p < self.s.len() { self.s[self.p] as i32 } else { -1 } }
    fn peek2(&self) -> i32 { if self.p + 1 < self.s.len() { self.s[self.p + 1] as i32 } else { -1 } }
    fn at(&self) -> Option<u8> { self.s.get(self.p).copied() }

    fn number(&mut self) -> i32 {
        let mut v: u32 = 0;
        if self.s[self.p] == b'0' && (self.peek2() == b'x' as i32 || self.peek2() == b'X' as i32) {
            self.p += 2;
            let start = self.p;
            while let Some(c) = self.at() {
                let d = match c {
                    b'0'..=b'9' => c - b'0',
                    b'a'..=b'f' => c - b'a' + 10,
                    b'A'..=b'F' => c - b'A' + 10,
                    _ => break,
                } as u32;
                v = v.wrapping_mul(16).wrapping_add(d);
                self.p += 1;
            }
            if self.p == start { self.fail(4); return 0; }
            return v as i32;
        }
        let base: u32 = if ${OCTAL} != 0 && self.s[self.p] == b'0' { 8 } else { 10 };
        while let Some(c @ b'0'..=b'9') = self.at() {
            let d = (c - b'0') as u32;
            if d >= base { self.fail(4); return 0; }
            v = v.wrapping_mul(base).wrapping_add(d);
            self.p += 1;
        }
        v as i32
    }

    fn primary(&mut self, ev: bool) -> i32 {
        let c = self.peek();
        if c < 0 { self.fail(1); return 0; }
        let c = c as u8;
        if c == b'(' {
            if !self.enter() { return 0; }
            self.p += 1;
            let v = self.assign(ev);
            if self.peek() != b')' as i32 { self.fail(1); return 0; }
            self.p += 1;
            self.depth -= 1;
            return v;
        }
        if c.is_ascii_digit() {
            let v = self.number();
            if self.err == 0 { if let Some(n) = self.at() { if n.is_ascii_alphabetic() { self.fail(4); } } }
            return v;
        }
        if c.is_ascii_lowercase() {
            self.p += 1;
            if let Some(n) = self.at() {
                if n.is_ascii_alphanumeric() || n == b'_' { self.fail(5); return 0; }
            }
            return self.v[(c - b'a') as usize];
        }
        if c == b'\'' {
            self.p += 1;
            let Some(b) = self.at() else { self.fail(8); return 0; };
            self.p += 1;
            let mut v = b as i8 as i32;
            if v == b'\\' as i32 {
                let Some(e) = self.at() else { self.fail(8); return 0; };
                self.p += 1;
                v = match e { b'n' => 10, b't' => 9, b'0' => 0, _ => e as i8 as i32 };
            }
            if self.at() != Some(b'\'') { self.fail(8); return 0; }
            self.p += 1;
            return v;
        }
        self.fail(1);
        0
    }

    fn unary(&mut self, ev: bool) -> i32 {
        let c = self.peek();
        if c != b'-' as i32 && c != b'!' as i32 && c != b'~' as i32 { return self.primary(ev); }
        if !self.enter() { return 0; }
        self.p += 1;
        let v = self.unary(ev);
        self.depth -= 1;
        match c as u8 { b'-' => 0i32.wrapping_sub(v), b'!' => (v == 0) as i32, _ => !v }
    }

    fn mul(&mut self, ev: bool) -> i32 {
        let mut v = self.unary(ev);
        loop {
            let c = self.peek();
            if c != b'*' as i32 && c != b'/' as i32 && c != b'%' as i32 { return v; }
            self.p += 1;
            let r = self.unary(ev);
            if self.err != 0 { return 0; }
            if c == b'*' as i32 { v = v.wrapping_mul(r); }
            else if !ev { v = 0; }
            else if r == 0 { self.fail(2); return 0; }
            else if v == i32::MIN && r == -1 { self.fail(3); return 0; }
            else { v = if c == b'/' as i32 { v / r } else { v % r }; }
        }
    }

    fn add(&mut self, ev: bool) -> i32 {
        let mut v = self.mul(ev);
        loop {
            let c = self.peek();
            if c != b'+' as i32 && c != b'-' as i32 { return v; }
            self.p += 1;
            let r = self.mul(ev);
            v = if c == b'+' as i32 { v.wrapping_add(r) } else { v.wrapping_sub(r) };
        }
    }

    fn shift(&mut self, ev: bool) -> i32 {
        let mut v = self.add(ev);
        loop {
            let c = self.peek();
            if !((c == b'<' as i32 || c == b'>' as i32) && self.peek2() == c) { return v; }
            self.p += 2;
            let r = (self.add(ev) as u32) & ${SHIFT_MASK};
            v = if c == b'<' as i32 { ((v as u32) << r) as i32 } else { v >> r };
        }
    }

    fn rel(&mut self, ev: bool) -> i32 {
        let mut v = self.shift(ev);
        loop {
            let c = self.peek();
            if c != b'<' as i32 && c != b'>' as i32 { return v; }
            let eq = self.peek2() == b'=' as i32;
            self.p += if eq { 2 } else { 1 };
            let r = self.shift(ev);
            v = (if c == b'<' as i32 { if eq { v <= r } else { v < r } } else if eq { v >= r } else { v > r }) as i32;
        }
    }

    fn equality(&mut self, ev: bool) -> i32 {
        let mut v = self.rel(ev);
        loop {
            let c = self.peek();
            if !((c == b'=' as i32 || c == b'!' as i32) && self.peek2() == b'=' as i32) { return v; }
            self.p += 2;
            let r = self.rel(ev);
            v = (if c == b'=' as i32 { v == r } else { v != r }) as i32;
        }
    }

    fn band(&mut self, ev: bool) -> i32 {
        let mut v = self.equality(ev);
        while self.peek() == b'&' as i32 && self.peek2() != b'&' as i32 { self.p += 1; v &= self.equality(ev); }
        v
    }

    fn bxor(&mut self, ev: bool) -> i32 {
        let mut v = self.band(ev);
        while self.peek() == b'^' as i32 { self.p += 1; v ^= self.band(ev); }
        v
    }

    fn bor(&mut self, ev: bool) -> i32 {
        let mut v = self.bxor(ev);
        while self.peek() == b'|' as i32 && self.peek2() != b'|' as i32 { self.p += 1; v |= self.bxor(ev); }
        v
    }

    fn land(&mut self, ev: bool) -> i32 {
        let mut v = self.bor(ev);
        while self.peek() == b'&' as i32 && self.peek2() == b'&' as i32 {
            self.p += 2;
            let r = self.bor(ev && v != 0);
            v = (v != 0 && r != 0) as i32;
        }
        v
    }

    fn lor(&mut self, ev: bool) -> i32 {
        let mut v = self.land(ev);
        while self.peek() == b'|' as i32 && self.peek2() == b'|' as i32 {
            self.p += 2;
            let r = self.land(ev && v == 0);
            v = (v != 0 || r != 0) as i32;
        }
        v
    }

    fn cond(&mut self, ev: bool) -> i32 {
        let c = self.lor(ev);
        if self.peek() != b'?' as i32 { return c; }
        self.p += 1;
        let a = self.assign(ev && c != 0);
        if self.peek() != b':' as i32 { self.fail(1); return 0; }
        self.p += 1;
        let b = self.assign(ev && c == 0);
        if c != 0 { a } else { b }
    }

    fn assign(&mut self, ev: bool) -> i32 {
        let c = self.peek();
        if c >= b'a' as i32 && c <= b'z' as i32 {
            let save = self.p;
            self.p += 1;
            if self.peek() == b'=' as i32 && self.peek2() != b'=' as i32 {
                if !self.enter() { return 0; }
                self.p += 1;
                let v = self.assign(ev);
                self.depth -= 1;
                if ev && self.err == 0 { self.v[(c - b'a' as i32) as usize] = v; }
                return v;
            }
            self.p = save;
        }
        self.cond(ev)
    }
}

fn emit(out: &mut [u8], w: usize, v: i32, c: &mut Calc) -> usize {
    let mut buf = [0u8; 12];
    let mut k = 0;
    let mut u = v.unsigned_abs();
    loop { buf[k] = b'0' + (u % 10) as u8; k += 1; u /= 10; if u == 0 { break; } }
    let neg = (v < 0) as usize;
    if w + k + neg + 1 > out.len() { c.fail(7); return w; }
    let mut w = w;
    if neg == 1 { out[w] = b'-'; w += 1; }
    while k > 0 { k -= 1; out[w] = buf[k]; w += 1; }
    out[w] = b'\n';
    w + 1
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut c = Calc { s: input, p: 0, depth: 0, err: 0, v: [0; 26] };
    let mut w = 0usize;
    loop {
        let ch = c.peek();
        if ch < 0 { break; }
        if ch == b';' as i32 || ch == b'\n' as i32 { c.p += 1; continue; }
        let v = c.assign(true);
        if c.err == 0 {
            let ch = c.peek();
            if ch >= 0 && ch != b';' as i32 && ch != b'\n' as i32 { c.fail(1); }
        }
        if c.err != 0 { return c.err; }
        w = emit(out, w, v, &mut c);
        if c.err != 0 { return c.err; }
    }
    w as i32
}
"""

# Plausible slip: char literals read as unsigned bytes.
RUST_NAIVE = RUST_REFERENCE.replace("let mut v = b as i8 as i32;", "let mut v = b as i32;")

_OPS = ["+", "-", "*", "/", "%", "<<", ">>", "<", "<=", ">", ">=", "==", "!=", "&", "^", "|", "&&", "||"]


def params(rng):
    return {"COMMENT": rng.choice([35, 64, 96]), "OCTAL": rng.randint(0, 1),
            "SHIFT_MASK": rng.choice([31, 15, 7]), "MAX_DEPTH": rng.choice([16, 32, 64])}


def _atom(rng, p):
    k = rng.random()
    if k < 0.25:
        return str(rng.choice([0, 1, 2, 7, 8, 9, 10, 255, 2147483647, 2147483648, 4294967295, rng.getrandbits(16)]))
    if k < 0.35:
        return rng.choice(["0", "07", "010", "0777", "08", "019", "0x", "0x1F", "0XfF", "0xFFFFFFFF", "0x80000000"])
    if k < 0.45:
        ch = rng.choice(["a", "Z", "\\n", "\\0", "\\\\", "\\'", chr(0xE9), chr(0x80), chr(0xFF)])
        return "'" + ch + "'"
    if k < 0.75:
        return rng.choice("abcxyz")
    return rng.choice(["-", "!", "~", "--", "!!"]) + rng.choice("abc12")


def _expr(rng, p, d=0):
    if d > 3 or rng.random() < 0.3:
        return _atom(rng, p)
    k = rng.random()
    if k < 0.55:
        return _expr(rng, p, d + 1) + rng.choice(["", " "]) + rng.choice(_OPS) + rng.choice(["", " "]) + _expr(rng, p, d + 1)
    if k < 0.7:
        return "(" + _expr(rng, p, d + 1) + ")"
    if k < 0.82:
        return rng.choice("abcxyz") + " = " + _expr(rng, p, d + 1)
    if k < 0.92:
        return _expr(rng, p, d + 1) + " ? " + _expr(rng, p, d + 1) + " : " + _expr(rng, p, d + 1)
    return rng.choice(["0 && ", "1 || ", "a && "]) + rng.choice(["1/0", "(b = 9)", "7 % 0", "c = 1/a"])


def inputs(rng, p):
    cases = []
    for _ in range(6):
        stmts = [_expr(rng, p) for _ in range(rng.randint(1, 5))]
        src = "".join(s + rng.choice([";", "\n", " ;", ";;"]) for s in stmts)
        if rng.random() < 0.3:
            src += chr(p["COMMENT"]) + " note " + rng.choice(["", "\n1+1"])
        b = bytearray(src.encode("latin-1"))
        if rng.random() < 0.25 and b:  # one-byte damage to reach error paths
            i = rng.randrange(len(b))
            b[i] = rng.choice(b"()?:=;'\\ ab0x9#")
        if rng.random() < 0.05:
            b = bytearray(b"(" * rng.randint(10, 70) + b"1" + b")" * rng.randint(10, 70))
        cases.append((bytes(b), rng.choice([2, 8, 64, 4096])))
    return cases
