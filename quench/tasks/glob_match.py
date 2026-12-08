"""glob_match: a whole-program family. A legacy-style fnmatch (~110 lines, global cursor state).
Input is a pattern line, then candidate lines; the output is one byte per candidate, '1' for a
match and '0' otherwise. Supports *, ?, [...] with ! or ^ negation and ranges, and backslash
escapes. Per round: ${STAR_SLASH} = 1 lets *, ? and classes match '/', ${NOCASE} = 1 folds ASCII
case, ${PERIOD} = 1 hides leading dots, and each candidate gets ${BUDGET} matcher steps.

Traps for translators: in pathname mode (${STAR_SLASH} = 0) not even [/] or [!a] matches '/';
with ${PERIOD} = 1 a dot at the start (or after '/' in pathname mode) only matches a literal '.';
class ranges compare bytes as signed char, so [a-\xe9] matches nothing above 0x7f and [\x80-\x7f]
matches every byte; ']' first in a class is literal, a reversed range matches nothing, and an
unterminated '[' is a plain literal; with ${NOCASE} = 1 the byte, its lower and its upper case are
each tested against the raw range; the step budget counts every loop turn, exactly; a final newline
does not start an empty candidate but a blank line in the middle is one. Errors are
-(kind*8192 + position): 1 no pattern line (n), 2 trailing backslash (its offset),
3 step budget (candidate index), 4 output full (candidate index)."""
NAME = "glob_match"

C = r"""
static const uint8_t *PAT, *STR;
static uint32_t PN, SN, ADV;

static uint8_t lower(uint8_t c) { return (c >= 'A' && c <= 'Z') ? (uint8_t)(c + 32) : c; }
static uint8_t upper(uint8_t c) { return (c >= 'a' && c <= 'z') ? (uint8_t)(c - 32) : c; }
static int same(uint8_t a, uint8_t b) { return ${NOCASE} ? lower(a) == lower(b) : a == b; }

/* the original target had a signed plain char, and range tests went through it */
static int in_range(uint8_t lo, uint8_t hi, uint8_t c) {
    return (signed char)lo <= (signed char)c && (signed char)c <= (signed char)hi;
}

static int leading(uint32_t si) { return si == 0 || (!${STAR_SLASH} && STR[si - 1] == '/'); }
static int hidden(uint32_t si) { return ${PERIOD} && STR[si] == '.' && leading(si); }

/* length of the bracket expression at i, both brackets included; 0 if it never closes */
static uint32_t class_len(uint32_t i) {
    uint32_t j = i + 1;
    if (j < PN && (PAT[j] == '!' || PAT[j] == '^')) j++;
    if (j < PN && PAT[j] == ']') j++;
    while (j < PN && PAT[j] != ']') {
        if (PAT[j] == '\\') j++;
        j++;
    }
    return j < PN ? j - i + 1 : 0;
}

static int class_match(uint32_t i, uint32_t len, uint8_t c) {
    uint32_t j = i + 1, end = i + len - 1;
    int neg = 0, hit = 0;
    if (PAT[j] == '!' || PAT[j] == '^') { neg = 1; j++; }
    while (j < end) {
        uint8_t lo = PAT[j];
        if (lo == '\\') lo = PAT[++j];
        j++;
        uint8_t hi = lo;
        if (j + 1 < end && PAT[j] == '-') {
            hi = PAT[++j];
            if (hi == '\\') hi = PAT[++j];
            j++;
        }
        if (in_range(lo, hi, c)) hit = 1;
        if (${NOCASE} && (in_range(lo, hi, lower(c)) || in_range(lo, hi, upper(c)))) hit = 1;
    }
    return hit != neg;
}

/* does pattern item at pi match STR[si]? sets ADV to the item's length */
static int match_one(uint32_t pi, uint32_t si) {
    uint8_t pc = PAT[pi], c = STR[si];
    ADV = 1;
    if (pc == '?') return (${STAR_SLASH} || c != '/') && !hidden(si);
    if (pc == '[') {
        uint32_t len = class_len(pi);
        if (len == 0) return c == '[';
        ADV = len;
        if ((!${STAR_SLASH} && c == '/') || hidden(si)) return 0;
        return class_match(pi, len, c);
    }
    if (pc == '\\') { ADV = 2; return same(PAT[pi + 1], c); }
    return same(pc, c);
}

/* 1 match, 0 no match, -1 out of steps; backtracks to the last star only */
static int match(void) {
    uint32_t pi = 0, si = 0, sp = 0, ss = 0, steps = 0;
    int star = 0;
    for (;;) {
        if (++steps > ${BUDGET}) return -1;
        if (pi < PN && PAT[pi] == '*') {
            while (pi < PN && PAT[pi] == '*') pi++;
            star = 1; sp = pi; ss = si;
            continue;
        }
        if (pi < PN && si < SN && match_one(pi, si)) { pi += ADV; si++; continue; }
        if (pi >= PN && si >= SN) return 1;
        if (!star || ss >= SN) return 0;
        if ((!${STAR_SLASH} && STR[ss] == '/') || hidden(ss)) return 0;
        ss++;
        pi = sp;
        si = ss;
    }
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t i = 0;
    while (i < n && in[i] != '\n') i++;
    if (i >= n) return -(1 * 8192 + (int32_t)n);
    PAT = in; PN = i;
    for (uint32_t k = 0; k < PN; k++) {
        if (PAT[k] != '\\') continue;
        if (k + 1 >= PN) return -(2 * 8192 + (int32_t)k);
        k++;
    }
    uint32_t pos = i + 1, w = 0, idx = 0;
    while (pos < n) {
        uint32_t e = pos;
        while (e < n && in[e] != '\n') e++;
        STR = in + pos; SN = e - pos;
        int r = match();
        if (r < 0) return -(3 * 8192 + (int32_t)idx);
        if (w >= cap) return -(4 * 8192 + (int32_t)idx);
        out[w++] = r ? '1' : '0';
        idx++;
        pos = e + 1;
    }
    return (int32_t)w;
}
"""

RUST_REFERENCE = r"""
#![no_std]
fn lower(c: u8) -> u8 { c.to_ascii_lowercase() }
fn upper(c: u8) -> u8 { c.to_ascii_uppercase() }
fn same(a: u8, b: u8) -> bool { if ${NOCASE} != 0 { lower(a) == lower(b) } else { a == b } }
fn in_range(lo: u8, hi: u8, c: u8) -> bool {
    let (lo, hi, c) = (lo as i8, hi as i8, c as i8);
    lo <= c && c <= hi
}

struct G<'a> { inp: &'a [u8], pn: usize, s: &'a [u8], adv: usize }

impl<'a> G<'a> {
    fn leading(&self, si: usize) -> bool { si == 0 || (${STAR_SLASH} == 0 && self.s[si - 1] == b'/') }
    fn hidden(&self, si: usize) -> bool { ${PERIOD} != 0 && self.s[si] == b'.' && self.leading(si) }
    fn class_len(&self, i: usize) -> usize {
        let p = self.inp;
        let mut j = i + 1;
        if j < self.pn && (p[j] == b'!' || p[j] == b'^') { j += 1; }
        if j < self.pn && p[j] == b']' { j += 1; }
        while j < self.pn && p[j] != b']' {
            if p[j] == b'\\' { j += 1; }
            j += 1;
        }
        if j < self.pn { j - i + 1 } else { 0 }
    }
    fn class_match(&self, i: usize, len: usize, c: u8) -> bool {
        let p = self.inp;
        let (mut j, end) = (i + 1, i + len - 1);
        let (mut neg, mut hit) = (false, false);
        if p[j] == b'!' || p[j] == b'^' { neg = true; j += 1; }
        while j < end {
            let mut lo = p[j];
            if lo == b'\\' { j += 1; lo = p[j]; }
            j += 1;
            let mut hi = lo;
            if j + 1 < end && p[j] == b'-' {
                j += 1;
                hi = p[j];
                if hi == b'\\' { j += 1; hi = p[j]; }
                j += 1;
            }
            if in_range(lo, hi, c) { hit = true; }
            if ${NOCASE} != 0 && (in_range(lo, hi, lower(c)) || in_range(lo, hi, upper(c))) { hit = true; }
        }
        hit != neg
    }
    fn match_one(&mut self, pi: usize, si: usize) -> bool {
        let (pc, c) = (self.inp[pi], self.s[si]);
        self.adv = 1;
        if pc == b'?' { return (${STAR_SLASH} != 0 || c != b'/') && !self.hidden(si); }
        if pc == b'[' {
            let len = self.class_len(pi);
            if len == 0 { return c == b'['; }
            self.adv = len;
            if (${STAR_SLASH} == 0 && c == b'/') || self.hidden(si) { return false; }
            return self.class_match(pi, len, c);
        }
        if pc == b'\\' { self.adv = 2; return same(self.inp[pi + 1], c); }
        same(pc, c)
    }
    fn matches(&mut self) -> i32 {
        let (pn, sn) = (self.pn, self.s.len());
        let (mut pi, mut si, mut sp, mut ss, mut steps) = (0usize, 0usize, 0usize, 0usize, 0u32);
        let mut star = false;
        loop {
            steps += 1;
            if steps > ${BUDGET} { return -1; }
            if pi < pn && self.inp[pi] == b'*' {
                while pi < pn && self.inp[pi] == b'*' { pi += 1; }
                star = true; sp = pi; ss = si;
                continue;
            }
            if pi < pn && si < sn && self.match_one(pi, si) { pi += self.adv; si += 1; continue; }
            if pi >= pn && si >= sn { return 1; }
            if !star || ss >= sn { return 0; }
            if (${STAR_SLASH} == 0 && self.s[ss] == b'/') || self.hidden(ss) { return 0; }
            ss += 1;
            pi = sp;
            si = ss;
        }
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    let Some(pn) = input.iter().position(|&b| b == b'\n') else { return -(8192 + n as i32); };
    let mut k = 0;
    while k < pn {
        if input[k] == b'\\' {
            if k + 1 >= pn { return -(2 * 8192 + k as i32); }
            k += 1;
        }
        k += 1;
    }
    let mut g = G { inp: input, pn, s: &[], adv: 1 };
    let (mut pos, mut w, mut idx) = (pn + 1, 0usize, 0i32);
    while pos < n {
        let e = input[pos..].iter().position(|&b| b == b'\n').map_or(n, |x| pos + x);
        g.s = &input[pos..e];
        let r = g.matches();
        if r < 0 { return -(3 * 8192 + idx); }
        if w >= out.len() { return -(4 * 8192 + idx); }
        out[w] = if r != 0 { b'1' } else { b'0' };
        w += 1;
        idx += 1;
        pos = e + 1;
    }
    w as i32
}
"""

# Plausible slip: class ranges compared as unsigned bytes.
RUST_NAIVE = RUST_REFERENCE.replace("let (lo, hi, c) = (lo as i8, hi as i8, c as i8);", "")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    return {"STAR_SLASH": rng.randint(0, 1), "NOCASE": rng.randint(0, 1), "PERIOD": rng.randint(0, 1),
            "BUDGET": rng.choice([80, 200, 500])}


_ALPHA = b"abAB./x"
_HIGH = bytes([0x80, 0xA0, 0xE9, 0xFF])
_CLASSES = [b"[a-c]", b"[!a]", b"[^/]", b"[/]", b"[]a]", b"[!]]", b"[z-a]", b"[\\]x]", b"[a-]", b"[.]",
            b"[A-Z]", b"[Z-a]", b"[a-\xe9]", b"[\x80-\xff]", b"[ -\xff]", b"[\x80-\x7f]", b"[!\xa0-\xff]",
            b"[\\!a]", b"[a-\\]]"]
_ODD = [b"[ab", b"[", b"\\*", b"\\?", b"\\[", b"\\\\", b"**", b"[!"]


def _pattern(rng):
    out = bytearray()
    for _ in range(rng.randint(1, 7)):
        r = rng.random()
        if r < 0.35:
            out.append(rng.choice(_ALPHA))
        elif r < 0.55:
            out += b"*"
        elif r < 0.65:
            out += b"?"
        elif r < 0.88:
            out += rng.choice(_CLASSES)
        else:
            out += rng.choice(_ODD)
    return out


def _instance(rng, pat):
    """A candidate built by walking the pattern, so matches are common."""
    s = bytearray()
    i = 0
    while i < len(pat):
        c = pat[i]
        if c == ord("*"):
            s += bytes(rng.choice(_ALPHA + _HIGH) for _ in range(rng.randint(0, 3)))
        elif c == ord("?"):
            s.append(rng.choice(_ALPHA + _HIGH))
        elif c == ord("["):
            j = pat.find(b"]", i + 2)
            if j > 0 and rng.random() < 0.8:
                body = pat[i + 1:j].replace(b"\\", b"").lstrip(b"!^") or b"a"
                s.append(rng.choice(body + _HIGH[:1]))
                i = j
            else:
                s.append(c)
        elif c == ord("\\") and i + 1 < len(pat):
            i += 1
            s.append(pat[i])
        else:
            s.append(c)
        i += 1
    if rng.random() < 0.3 and s:
        s[rng.randrange(len(s))] = rng.choice(_ALPHA + _HIGH)
    if rng.random() < 0.2:
        s = bytearray(s.swapcase())
    return bytes(s)


def inputs(rng, p):
    cases = []
    for _ in range(6):
        if rng.random() < 0.08:  # backtracking blow-up
            pat = b"*a*" + b"a" * rng.randint(3, 12) + b"b"
            cands = [b"a" * rng.randint(10, 120), b"a" * 8 + b"b"]
        else:
            pat = _pattern(rng)
            cands = []
            for _ in range(rng.randint(1, 6)):
                if rng.random() < 0.6:
                    cands.append(_instance(rng, pat))
                else:
                    cands.append(bytes(rng.choice(_ALPHA + _HIGH) for _ in range(rng.randint(0, 8))))
        src = bytearray(pat + b"\n" + b"\n".join(cands) + rng.choice([b"", b"\n", b"\n\n"]))
        r = rng.random()
        if r < 0.15:  # one-byte damage
            src[rng.randrange(len(src))] = rng.choice(b"\\*?[]!-/.\na")
        elif r < 0.2:
            src = bytearray(pat + rng.choice([b"", b"\\\nab"]))  # no pattern line, or trailing backslash
        cases.append((bytes(src), rng.choice([0, 1, 3] + [64] * 5)))
    return cases
