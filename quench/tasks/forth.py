"""forth: a whole-program family. A legacy-style C Forth-like interpreter (~240 lines, global state).
The whole program is first compiled to a flat code array (definitions are skipped over by a jump), then
run with a step budget. Tokens are whitespace-separated (space, tab, CR, LF). Lookup order: the
compile-time words (: ; if else then do loop begin until), then user words newest first, then built-ins,
then numbers (decimal, `$` prefix for hex, optional leading `-`). `.` prints signed decimal plus a space.

Traps for translators:
- `/` and `mod` are floored when ${FLOORED} is 1 (-7 2 / gives -4, -7 2 mod gives 1), truncated otherwise;
  INT32_MIN -1 / wraps to INT32_MIN and its mod is 0 instead of trapping.
- `rshift` is logical, `2/` is arithmetic; shift counts outside 0..31 give 0.
- comparisons and 0= push -1 for true, so `3 4 < 1 and` is 1, not 0 or -1.
- calls bind at compile time: redefining `a` does not change an earlier word that called `a`; user words
  can shadow built-ins and even numbers (`: 5 6 ;`); a word is invisible inside its own definition.
- `do` runs its body at least once and continues while index+1 < limit (signed), so `5 5 do` loops until
  the step budget (${STEPS} ops, counted before each op including the final halt) runs out.
- names match case-insensitively when ${NOCASE} is 1; the data stack holds ${MAX_STACK} cells.
- errors return -(kind*8192 + byte offset of the token): 1 underflow, 2 overflow, 3 unknown word,
  4 division by zero, 5 unterminated definition (at the ':'), 6 step budget, 7 output full, 8 control
  mismatch, 9 code/dictionary full or name > 15 bytes, 10 nesting too deep, 11 `i` outside a loop.
  Compile errors win over everything (nothing runs); `.` that does not fit writes nothing."""
NAME = "forth"

C = r"""
#define MAXC 256
#define MAXW 16
#define NPRIM 25
enum { O_HALT, O_LIT, O_CALL, O_RET, O_JMP, O_JZ, O_DO, O_LOOP, O_I, O_PRIM };
static const char *const PRIMS[NPRIM] = { "dup", "drop", "swap", "over", "rot", "+", "-", "*", "/", "mod",
    "negate", "=", "<", ">", "0=", "and", "or", "xor", "invert", "lshift", "rshift", "2/", "emit", ".", "cr" };
static const uint8_t ARITY[NPRIM] = { 1, 1, 2, 2, 3, 2, 2, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 1, 1, 1, 0 };

static const uint8_t *S;
static uint32_t N, P;
static int32_t ERR;
static uint8_t OP[MAXC];
static int32_t ARG[MAXC];
static uint32_t POS[MAXC];
static uint32_t NC;
static uint8_t WNAME[MAXW][16];
static uint32_t WLEN[MAXW], WSTART[MAXW], NW;
static uint32_t CTL[8], CTK[8], CTP[8], NCTL;
static int DEF;
static uint32_t DEFPOS, DEFNS, DEFNL, DEFJMP;
static int32_t D[${MAX_STACK}];
static uint32_t SP;
static int32_t LI[8], LL[8];
static uint32_t LP;
static uint32_t RS[MAXW + 1];
static uint32_t RP;

static int fail(int32_t kind, uint32_t pos) {
    if (!ERR) ERR = -(kind * 8192 + (int32_t)pos);
    return 1;
}

static int is_ws(uint8_t c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r'; }
static uint8_t fold(uint8_t c) { return (${NOCASE} && c >= 'A' && c <= 'Z') ? (uint8_t)(c + 32) : c; }

static int next(uint32_t *s, uint32_t *len) {
    while (P < N && is_ws(S[P])) P++;
    if (P >= N) return 0;
    *s = P;
    while (P < N && !is_ws(S[P])) P++;
    *len = P - *s;
    return 1;
}

static int is(uint32_t s, uint32_t len, const char *name) {
    uint32_t k = 0;
    for (; k < len; k++)
        if (name[k] == 0 || fold(S[s + k]) != (uint8_t)name[k]) return 0;
    return name[k] == 0;
}

static int emit(uint8_t op, int32_t arg, uint32_t pos) {
    if (NC >= MAXC) return fail(9, pos);
    OP[NC] = op; ARG[NC] = arg; POS[NC] = pos; NC++;
    return 0;
}

static int push_ctl(uint32_t kind, uint32_t pos) {
    if (NCTL >= 8) return fail(10, pos);
    CTK[NCTL] = kind; CTL[NCTL] = NC; CTP[NCTL] = pos; NCTL++;
    return 0;
}

static int top_is(uint32_t kind) { return NCTL > 0 && CTK[NCTL - 1] == kind; }

static int number(uint32_t s, uint32_t len, int32_t *out) {
    uint32_t k = 0, base = 10, v = 0;
    int neg = 0;
    if (k < len && S[s + k] == '-') { neg = 1; k++; }
    if (k < len && S[s + k] == '$$') { base = 16; k++; }
    if (k == len) return 0;
    for (; k < len; k++) {
        uint8_t c = S[s + k], l = (uint8_t)(c | 32);
        uint32_t d;
        if (c >= '0' && c <= '9') d = c - '0';
        else if (base == 16 && l >= 'a' && l <= 'f') d = l - 'a' + 10;
        else return 0;
        v = v * base + d;
    }
    *out = (int32_t)(neg ? 0u - v : v);
    return 1;
}

static int word(uint32_t s, uint32_t len) {
    if (is(s, len, ":")) {
        uint32_t ns, nl;
        if (DEF || NCTL) return fail(8, s);
        if (!next(&ns, &nl)) return fail(5, s);
        if (nl > 15 || NW >= MAXW) return fail(9, ns);
        DEF = 1; DEFPOS = s; DEFNS = ns; DEFNL = nl; DEFJMP = NC;
        return emit(O_JMP, 0, s);
    }
    if (is(s, len, ";")) {
        if (!DEF || NCTL) return fail(8, s);
        if (emit(O_RET, 0, s)) return 1;
        ARG[DEFJMP] = (int32_t)NC;
        for (uint32_t k = 0; k < DEFNL; k++) WNAME[NW][k] = fold(S[DEFNS + k]);
        WLEN[NW] = DEFNL; WSTART[NW] = DEFJMP + 1; NW++;
        DEF = 0;
        return 0;
    }
    if (is(s, len, "if")) { if (push_ctl(1, s)) return 1; return emit(O_JZ, 0, s); }
    if (is(s, len, "else")) {
        if (!top_is(1)) return fail(8, s);
        if (emit(O_JMP, 0, s)) return 1;
        ARG[CTL[NCTL - 1]] = (int32_t)NC;
        CTK[NCTL - 1] = 2; CTL[NCTL - 1] = NC - 1; CTP[NCTL - 1] = s;
        return 0;
    }
    if (is(s, len, "then")) {
        if (!top_is(1) && !top_is(2)) return fail(8, s);
        NCTL--;
        ARG[CTL[NCTL]] = (int32_t)NC;
        return 0;
    }
    if (is(s, len, "do")) { if (push_ctl(3, s)) return 1; return emit(O_DO, 0, s); }
    if (is(s, len, "loop")) {
        if (!top_is(3)) return fail(8, s);
        if (emit(O_LOOP, (int32_t)CTL[NCTL - 1] + 1, s)) return 1;
        NCTL--;
        return 0;
    }
    if (is(s, len, "begin")) return push_ctl(4, s);
    if (is(s, len, "until")) {
        if (!top_is(4)) return fail(8, s);
        if (emit(O_JZ, (int32_t)CTL[NCTL - 1], s)) return 1;
        NCTL--;
        return 0;
    }
    for (uint32_t k = NW; k-- > 0;) {
        if (WLEN[k] != len) continue;
        uint32_t j = 0;
        while (j < len && WNAME[k][j] == fold(S[s + j])) j++;
        if (j == len) return emit(O_CALL, (int32_t)WSTART[k], s);
    }
    for (uint32_t k = 0; k < NPRIM; k++)
        if (is(s, len, PRIMS[k])) return emit((uint8_t)(O_PRIM + k), 0, s);
    if (is(s, len, "i")) return emit(O_I, 0, s);
    int32_t v;
    if (number(s, len, &v)) return emit(O_LIT, v, s);
    return fail(3, s);
}

static int need(uint32_t k, uint32_t pos) { return SP < k ? fail(1, pos) : 0; }
static int push(int32_t v, uint32_t pos) {
    if (SP >= ${MAX_STACK}) return fail(2, pos);
    D[SP++] = v;
    return 0;
}

static int dot(uint8_t *out, uint32_t cap, uint32_t *w, int32_t v, uint32_t pos) {
    uint8_t buf[12];
    uint32_t k = 0;
    uint32_t u = v < 0 ? 0u - (uint32_t)v : (uint32_t)v;
    do { buf[k++] = (uint8_t)('0' + u % 10); u /= 10; } while (u);
    if (*w + k + (v < 0) + 1 > cap) return fail(7, pos);
    if (v < 0) out[(*w)++] = '-';
    while (k) out[(*w)++] = buf[--k];
    out[(*w)++] = ' ';
    return 0;
}

static int prim(uint32_t k, uint8_t *out, uint32_t cap, uint32_t *w, uint32_t pos) {
    int32_t a, b, r, q, m;
    if (need(ARITY[k], pos)) return 1;
    switch (k) {
    case 0: return push(D[SP - 1], pos);
    case 1: SP--; return 0;
    case 2: a = D[SP - 1]; D[SP - 1] = D[SP - 2]; D[SP - 2] = a; return 0;
    case 3: return push(D[SP - 2], pos);
    case 4: a = D[SP - 3]; D[SP - 3] = D[SP - 2]; D[SP - 2] = D[SP - 1]; D[SP - 1] = a; return 0;
    case 22:
        a = D[--SP];
        if (*w >= cap) return fail(7, pos);
        out[(*w)++] = (uint8_t)a;
        return 0;
    case 23: a = D[--SP]; return dot(out, cap, w, a, pos);
    case 24:
        if (*w >= cap) return fail(7, pos);
        out[(*w)++] = '\n';
        return 0;
    }
    if (ARITY[k] == 1) {
        a = D[SP - 1];
        D[SP - 1] = k == 10 ? (int32_t)(0u - (uint32_t)a) : k == 14 ? (a == 0 ? -1 : 0) : k == 18 ? ~a : a >> 1;
        return 0;
    }
    b = D[--SP];
    a = D[SP - 1];
    switch (k) {
    case 5: r = (int32_t)((uint32_t)a + (uint32_t)b); break;
    case 6: r = (int32_t)((uint32_t)a - (uint32_t)b); break;
    case 7: r = (int32_t)((uint32_t)a * (uint32_t)b); break;
    case 8: case 9:
        if (b == 0) return fail(4, pos);
        if (a == INT32_MIN && b == -1) { r = k == 8 ? INT32_MIN : 0; break; }
        q = a / b; m = a % b;
        if (${FLOORED} && m != 0 && (m ^ b) < 0) { q--; m += b; }
        r = k == 8 ? q : m;
        break;
    case 11: r = a == b ? -1 : 0; break;
    case 12: r = a < b ? -1 : 0; break;
    case 13: r = a > b ? -1 : 0; break;
    case 15: r = a & b; break;
    case 16: r = a | b; break;
    case 17: r = a ^ b; break;
    case 19: r = (uint32_t)b >= 32 ? 0 : (int32_t)((uint32_t)a << b); break;
    default: r = (uint32_t)b >= 32 ? 0 : (int32_t)((uint32_t)a >> b); break;
    }
    D[SP - 1] = r;
    return 0;
}

static int32_t run(uint8_t *out, uint32_t cap) {
    uint32_t pc = 0, steps = 0, w = 0;
    for (;;) {
        uint8_t op = OP[pc];
        uint32_t pos = POS[pc];
        int32_t arg = ARG[pc], a;
        if (++steps > ${STEPS}) { fail(6, pos); return ERR; }
        pc++;
        switch (op) {
        case O_HALT: return (int32_t)w;
        case O_LIT: if (push(arg, pos)) return ERR; break;
        case O_CALL:
            if (RP >= MAXW + 1) { fail(10, pos); return ERR; }
            RS[RP++] = pc; pc = (uint32_t)arg;
            break;
        case O_RET:
            if (!RP) { fail(11, pos); return ERR; }
            pc = RS[--RP];
            break;
        case O_JMP: pc = (uint32_t)arg; break;
        case O_JZ:
            if (need(1, pos)) return ERR;
            if (D[--SP] == 0) pc = (uint32_t)arg;
            break;
        case O_DO:
            if (need(2, pos)) return ERR;
            if (LP >= 8) { fail(10, pos); return ERR; }
            LI[LP] = D[--SP]; LL[LP] = D[--SP]; LP++;
            break;
        case O_LOOP:
            if (!LP) { fail(11, pos); return ERR; }
            a = (int32_t)((uint32_t)LI[LP - 1] + 1u);
            if (a < LL[LP - 1]) { LI[LP - 1] = a; pc = (uint32_t)arg; } else LP--;
            break;
        case O_I:
            if (!LP) { fail(11, pos); return ERR; }
            if (push(LI[LP - 1], pos)) return ERR;
            break;
        default:
            if (prim(op - O_PRIM, out, cap, &w, pos)) return ERR;
        }
    }
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t s, len;
    S = in; N = n; P = 0; ERR = 0; NC = 0; NW = 0; NCTL = 0; DEF = 0; SP = 0; LP = 0; RP = 0;
    while (next(&s, &len))
        if (word(s, len)) return ERR;
    if (DEF) { fail(5, DEFPOS); return ERR; }
    if (NCTL) { fail(8, CTP[NCTL - 1]); return ERR; }
    if (emit(O_HALT, 0, n)) return ERR;
    return run(out, cap);
}
"""

RUST_REFERENCE = r"""
#![no_std]
const MAXC: usize = 256;
const MAXW: usize = 16;
const O_HALT: u8 = 0;
const O_LIT: u8 = 1;
const O_CALL: u8 = 2;
const O_RET: u8 = 3;
const O_JMP: u8 = 4;
const O_JZ: u8 = 5;
const O_DO: u8 = 6;
const O_LOOP: u8 = 7;
const O_I: u8 = 8;
const O_PRIM: u8 = 9;
const PRIMS: [&[u8]; 25] = [b"dup", b"drop", b"swap", b"over", b"rot", b"+", b"-", b"*", b"/", b"mod",
    b"negate", b"=", b"<", b">", b"0=", b"and", b"or", b"xor", b"invert", b"lshift", b"rshift", b"2/",
    b"emit", b".", b"cr"];
const ARITY: [usize; 25] = [1, 1, 2, 2, 3, 2, 2, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 1, 1, 1, 0];

fn is_ws(c: u8) -> bool { c == b' ' || c == b'\t' || c == b'\n' || c == b'\r' }
fn fold(c: u8) -> u8 { if ${NOCASE} != 0 && c.is_ascii_uppercase() { c + 32 } else { c } }

struct F<'a> {
    s: &'a [u8], p: usize, err: i32,
    op: [u8; MAXC], arg: [i32; MAXC], pos: [usize; MAXC], nc: usize,
    wname: [[u8; 16]; MAXW], wlen: [usize; MAXW], wstart: [usize; MAXW], nw: usize,
    ctl: [usize; 8], ctk: [u8; 8], ctp: [usize; 8], nctl: usize,
    def: bool, defpos: usize, defns: usize, defnl: usize, defjmp: usize,
    d: [i32; ${MAX_STACK}], sp: usize,
    li: [i32; 8], ll: [i32; 8], lp: usize,
    rs: [usize; MAXW + 1], rp: usize,
}

impl<'a> F<'a> {
    fn fail(&mut self, kind: i32, pos: usize) -> bool {
        if self.err == 0 { self.err = -(kind * 8192 + pos as i32); }
        true
    }
    fn next(&mut self) -> Option<(usize, usize)> {
        while self.p < self.s.len() && is_ws(self.s[self.p]) { self.p += 1; }
        if self.p >= self.s.len() { return None; }
        let st = self.p;
        while self.p < self.s.len() && !is_ws(self.s[self.p]) { self.p += 1; }
        Some((st, self.p - st))
    }
    fn is(&self, s: usize, len: usize, name: &[u8]) -> bool {
        len == name.len() && (0..len).all(|k| fold(self.s[s + k]) == name[k])
    }
    fn emit(&mut self, op: u8, arg: i32, pos: usize) -> bool {
        if self.nc >= MAXC { return self.fail(9, pos); }
        self.op[self.nc] = op; self.arg[self.nc] = arg; self.pos[self.nc] = pos; self.nc += 1;
        false
    }
    fn push_ctl(&mut self, kind: u8, pos: usize) -> bool {
        if self.nctl >= 8 { return self.fail(10, pos); }
        self.ctk[self.nctl] = kind; self.ctl[self.nctl] = self.nc; self.ctp[self.nctl] = pos; self.nctl += 1;
        false
    }
    fn top_is(&self, kind: u8) -> bool { self.nctl > 0 && self.ctk[self.nctl - 1] == kind }

    fn number(&self, s: usize, len: usize) -> Option<i32> {
        let t = &self.s[s..s + len];
        let (mut k, mut neg, mut base, mut v) = (0usize, false, 10u32, 0u32);
        if k < len && t[k] == b'-' { neg = true; k += 1; }
        if k < len && t[k] == b'$$' { base = 16; k += 1; }
        if k == len { return None; }
        while k < len {
            let (c, l) = (t[k], t[k] | 32);
            let d = if c.is_ascii_digit() { (c - b'0') as u32 }
                else if base == 16 && l >= b'a' && l <= b'f' { (l - b'a' + 10) as u32 }
                else { return None; };
            v = v.wrapping_mul(base).wrapping_add(d);
            k += 1;
        }
        Some((if neg { 0u32.wrapping_sub(v) } else { v }) as i32)
    }

    fn word(&mut self, s: usize, len: usize) -> bool {
        if self.is(s, len, b":") {
            if self.def || self.nctl > 0 { return self.fail(8, s); }
            let Some((ns, nl)) = self.next() else { return self.fail(5, s); };
            if nl > 15 || self.nw >= MAXW { return self.fail(9, ns); }
            self.def = true; self.defpos = s; self.defns = ns; self.defnl = nl; self.defjmp = self.nc;
            return self.emit(O_JMP, 0, s);
        }
        if self.is(s, len, b";") {
            if !self.def || self.nctl > 0 { return self.fail(8, s); }
            if self.emit(O_RET, 0, s) { return true; }
            self.arg[self.defjmp] = self.nc as i32;
            for k in 0..self.defnl { self.wname[self.nw][k] = fold(self.s[self.defns + k]); }
            self.wlen[self.nw] = self.defnl; self.wstart[self.nw] = self.defjmp + 1; self.nw += 1;
            self.def = false;
            return false;
        }
        if self.is(s, len, b"if") { if self.push_ctl(1, s) { return true; } return self.emit(O_JZ, 0, s); }
        if self.is(s, len, b"else") {
            if !self.top_is(1) { return self.fail(8, s); }
            if self.emit(O_JMP, 0, s) { return true; }
            let t = self.nctl - 1;
            self.arg[self.ctl[t]] = self.nc as i32;
            self.ctk[t] = 2; self.ctl[t] = self.nc - 1; self.ctp[t] = s;
            return false;
        }
        if self.is(s, len, b"then") {
            if !self.top_is(1) && !self.top_is(2) { return self.fail(8, s); }
            self.nctl -= 1;
            self.arg[self.ctl[self.nctl]] = self.nc as i32;
            return false;
        }
        if self.is(s, len, b"do") { if self.push_ctl(3, s) { return true; } return self.emit(O_DO, 0, s); }
        if self.is(s, len, b"loop") {
            if !self.top_is(3) { return self.fail(8, s); }
            if self.emit(O_LOOP, self.ctl[self.nctl - 1] as i32 + 1, s) { return true; }
            self.nctl -= 1;
            return false;
        }
        if self.is(s, len, b"begin") { return self.push_ctl(4, s); }
        if self.is(s, len, b"until") {
            if !self.top_is(4) { return self.fail(8, s); }
            if self.emit(O_JZ, self.ctl[self.nctl - 1] as i32, s) { return true; }
            self.nctl -= 1;
            return false;
        }
        let mut k = self.nw;
        while k > 0 {
            k -= 1;
            if self.wlen[k] == len && (0..len).all(|j| self.wname[k][j] == fold(self.s[s + j])) {
                return self.emit(O_CALL, self.wstart[k] as i32, s);
            }
        }
        for k in 0..PRIMS.len() {
            if self.is(s, len, PRIMS[k]) { return self.emit(O_PRIM + k as u8, 0, s); }
        }
        if self.is(s, len, b"i") { return self.emit(O_I, 0, s); }
        if let Some(v) = self.number(s, len) { return self.emit(O_LIT, v, s); }
        self.fail(3, s)
    }

    fn need(&mut self, k: usize, pos: usize) -> bool { if self.sp < k { self.fail(1, pos) } else { false } }
    fn push(&mut self, v: i32, pos: usize) -> bool {
        if self.sp >= self.d.len() { return self.fail(2, pos); }
        self.d[self.sp] = v;
        self.sp += 1;
        false
    }

    fn dot(&mut self, out: &mut [u8], w: &mut usize, v: i32, pos: usize) -> bool {
        let mut buf = [0u8; 12];
        let mut k = 0;
        let mut u = v.unsigned_abs();
        loop { buf[k] = b'0' + (u % 10) as u8; k += 1; u /= 10; if u == 0 { break; } }
        let neg = (v < 0) as usize;
        if *w + k + neg + 1 > out.len() { return self.fail(7, pos); }
        if neg == 1 { out[*w] = b'-'; *w += 1; }
        while k > 0 { k -= 1; out[*w] = buf[k]; *w += 1; }
        out[*w] = b' ';
        *w += 1;
        false
    }

    fn prim(&mut self, k: usize, out: &mut [u8], w: &mut usize, pos: usize) -> bool {
        if self.need(ARITY[k], pos) { return true; }
        let sp = self.sp;
        match k {
            0 => { let a = self.d[sp - 1]; return self.push(a, pos); }
            1 => { self.sp -= 1; return false; }
            2 => { self.d.swap(sp - 1, sp - 2); return false; }
            3 => { let a = self.d[sp - 2]; return self.push(a, pos); }
            4 => {
                let a = self.d[sp - 3];
                self.d[sp - 3] = self.d[sp - 2]; self.d[sp - 2] = self.d[sp - 1]; self.d[sp - 1] = a;
                return false;
            }
            22 => {
                self.sp -= 1;
                let a = self.d[self.sp];
                if *w >= out.len() { return self.fail(7, pos); }
                out[*w] = a as u8;
                *w += 1;
                return false;
            }
            23 => { self.sp -= 1; let a = self.d[self.sp]; return self.dot(out, w, a, pos); }
            24 => {
                if *w >= out.len() { return self.fail(7, pos); }
                out[*w] = b'\n';
                *w += 1;
                return false;
            }
            _ => {}
        }
        if ARITY[k] == 1 {
            let a = self.d[sp - 1];
            self.d[sp - 1] = match k { 10 => a.wrapping_neg(), 14 => if a == 0 { -1 } else { 0 }, 18 => !a, _ => a >> 1 };
            return false;
        }
        self.sp -= 1;
        let b = self.d[self.sp];
        let a = self.d[self.sp - 1];
        let r = match k {
            5 => a.wrapping_add(b),
            6 => a.wrapping_sub(b),
            7 => a.wrapping_mul(b),
            8 | 9 => {
                if b == 0 { return self.fail(4, pos); }
                if a == i32::MIN && b == -1 { if k == 8 { i32::MIN } else { 0 } }
                else {
                    let (mut q, mut m) = (a / b, a % b);
                    if ${FLOORED} != 0 && m != 0 && (m ^ b) < 0 { q -= 1; m += b; }
                    if k == 8 { q } else { m }
                }
            }
            11 => -((a == b) as i32),
            12 => -((a < b) as i32),
            13 => -((a > b) as i32),
            15 => a & b,
            16 => a | b,
            17 => a ^ b,
            19 => if (b as u32) >= 32 { 0 } else { ((a as u32) << b) as i32 },
            _ => if (b as u32) >= 32 { 0 } else { ((a as u32) >> b) as i32 },
        };
        self.d[self.sp - 1] = r;
        false
    }

    fn run(&mut self, out: &mut [u8]) -> i32 {
        let (mut pc, mut steps, mut w) = (0usize, 0u32, 0usize);
        loop {
            let (op, pos, arg) = (self.op[pc], self.pos[pc], self.arg[pc]);
            steps += 1;
            if steps > ${STEPS} { self.fail(6, pos); return self.err; }
            pc += 1;
            let bad = match op {
                O_HALT => return w as i32,
                O_LIT => self.push(arg, pos),
                O_CALL => {
                    if self.rp >= MAXW + 1 { self.fail(10, pos) }
                    else { self.rs[self.rp] = pc; self.rp += 1; pc = arg as usize; false }
                }
                O_RET => {
                    if self.rp == 0 { self.fail(11, pos) }
                    else { self.rp -= 1; pc = self.rs[self.rp]; false }
                }
                O_JMP => { pc = arg as usize; false }
                O_JZ => {
                    if self.need(1, pos) { true }
                    else { self.sp -= 1; if self.d[self.sp] == 0 { pc = arg as usize; } false }
                }
                O_DO => {
                    if self.need(2, pos) { true }
                    else if self.lp >= 8 { self.fail(10, pos) }
                    else {
                        self.li[self.lp] = self.d[self.sp - 1];
                        self.ll[self.lp] = self.d[self.sp - 2];
                        self.sp -= 2;
                        self.lp += 1;
                        false
                    }
                }
                O_LOOP => {
                    if self.lp == 0 { self.fail(11, pos) }
                    else {
                        let a = self.li[self.lp - 1].wrapping_add(1);
                        if a < self.ll[self.lp - 1] { self.li[self.lp - 1] = a; pc = arg as usize; } else { self.lp -= 1; }
                        false
                    }
                }
                O_I => {
                    if self.lp == 0 { self.fail(11, pos) } else { let v = self.li[self.lp - 1]; self.push(v, pos) }
                }
                _ => self.prim((op - O_PRIM) as usize, out, &mut w, pos),
            };
            if bad { return self.err; }
        }
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut f = F {
        s: input, p: 0, err: 0,
        op: [0; MAXC], arg: [0; MAXC], pos: [0; MAXC], nc: 0,
        wname: [[0; 16]; MAXW], wlen: [0; MAXW], wstart: [0; MAXW], nw: 0,
        ctl: [0; 8], ctk: [0; 8], ctp: [0; 8], nctl: 0,
        def: false, defpos: 0, defns: 0, defnl: 0, defjmp: 0,
        d: [0; ${MAX_STACK}], sp: 0,
        li: [0; 8], ll: [0; 8], lp: 0,
        rs: [0; MAXW + 1], rp: 0,
    };
    while let Some((s, len)) = f.next() {
        if f.word(s, len) { return f.err; }
    }
    if f.def { let p = f.defpos; f.fail(5, p); return f.err; }
    if f.nctl > 0 { let p = f.ctp[f.nctl - 1]; f.fail(8, p); return f.err; }
    if f.emit(O_HALT, 0, input.len()) { return f.err; }
    f.run(out)
}
"""

# Plausible slip: rshift done as a signed (arithmetic) shift, like `2/`.
_LOGICAL = "((a as u32) >> b) as i32"
assert _LOGICAL in RUST_REFERENCE
RUST_NAIVE = RUST_REFERENCE.replace(_LOGICAL, "a >> b")

_SNIPS = [
    "-7 2 / . -7 2 mod . 7 -2 / . 7 -2 mod . -8 2 / .",
    "-2147483648 -1 / . -2147483648 -1 mod .",
    "-16 2 rshift . -16 2/ . 1 31 lshift . 1 32 lshift . -1 0 rshift . -1 -1 lshift .",
    "-1 28 rshift . -256 4 rshift .",
    "3 4 < . 4 3 < . 3 4 < 1 and . 0 0= . 5 0= invert . 2 2 = .",
    ": sq dup * ; 7 sq . -46341 sq .",
    ": a 1 ; : b a ; : a 2 ; b . a .",
    ": dup 99 ; 1 dup . .",
    ": 5 6 ; 5 5 + .",
    "10 0 do i . loop",
    "0 begin 1 + dup 5 = until .",
    "$ff . -$10 . $7FFFFFFF 1 + . $DeadBeef .",
    "72 emit 105 emit 10 emit 321 emit cr",
    "1 2 3 rot . . . 1 2 over . . .",
    "5 if 1 . else 2 . then 0 if 3 . else 4 . then",
    "3 4 < if 7 . then -1 if 8 . then",
    ": cnt 0 do i 2 * . loop ; 4 cnt",
    "-3 0 do i . loop 0 -3 do i . loop",
    "100 0 do i drop loop 1 .",
    ": averyverylongnm 1 ; averyverylongnm .",
    ": half 2 / ; -9 half . 9 half .",
    ": inner 3 0 do i . loop ; : outer 2 0 do inner loop ; outer",
    "1 2 swap - . 10 3 - negate .",
    "65 0 0 xor or emit 6 3 and . 6 3 xor . 0 invert .",
]

_BAD = [
    ": f dup if 1 - f then ; 3 f .",
    "$ .",
    "5 5 do i . loop",
    "i .",
    ": idx i ; idx .",
    "drop",
    "1 2 + + .",
    "1 0 /",
    "7 0 mod .",
    ": x 1 2",
    "1 if 2 .",
    "then",
    ": ;",
    ":",
    "loop",
    "until",
    ": bad if ; 1 bad",
    "1 0 do " * 9 + "i " + "loop " * 9,
    ": averyveryverylongname 1 ;",
]


def _arith(rng):
    toks = []
    for _ in range(rng.randint(2, 8)):
        if rng.random() < 0.55:
            toks.append(str(rng.choice([0, 1, -1, 2, 3, -7, 31, 32, 255, 2147483647, -2147483648, rng.randint(-999, 999)])))
        else:
            toks.append(rng.choice(["+", "-", "*", "/", "mod", "negate", "=", "<", ">", "0=", "and", "or", "xor",
                                    "invert", "lshift", "rshift", "2/", "dup", "swap", "over", "rot", "drop"]))
    return " ".join(toks) + " ."


def inputs(rng, p):
    cases = []
    for _ in range(6):
        parts = [rng.choice(_SNIPS) if rng.random() < 0.7 else _arith(rng) for _ in range(rng.randint(1, 3))]
        if rng.random() < 0.4:
            parts.insert(rng.randint(0, len(parts)), rng.choice(_BAD))
        if rng.random() < 0.15:  # case: an error unless names fold
            k = rng.randrange(len(parts))
            parts[k] = parts[k].upper()
        if rng.random() < 0.08:
            parts.append("1 " * (p["MAX_STACK"] + rng.randint(-1, 1)) + ".")
        src = "".join(x + rng.choice([" ", "\n", "\t", "  \r\n"]) for x in parts)
        b = bytearray(src.encode())
        if rng.random() < 0.2 and b:  # one-byte damage to reach error paths
            b[rng.randrange(len(b))] = rng.choice(b" :;-$0i.x\n")
        cases.append((bytes(b), rng.choice([1, 4, 16, 64] + [4096] * 6)))
    return cases


def params(rng):
    return {"MAX_STACK": rng.choice([8, 16, 32]), "STEPS": rng.choice([300, 1000, 5000]),
            "NOCASE": rng.randint(0, 1), "FLOORED": rng.randint(0, 1)}
