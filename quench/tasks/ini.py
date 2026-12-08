"""ini: a whole-program family. A legacy-style INI/config parser (~200 lines of C, global state) that
prints every key once as `section.key=value\\n`, in order of first appearance, with the last value
winning. Physical lines ending in a backslash are joined before anything else is parsed; sections are
`[name]`; keys and values are split by byte ${SEP}; values are trimmed, may be "quoted" with \\n \\t
\\0 escapes, and lose an inline comment that starts with byte ${COMMENT}. Keys and section names are
ASCII-lowercased when ${FOLD} is 1. At most ${MAXKEYS} distinct keys, 256 bytes of value pool (every
assignment appends), 31-byte names and 200-byte logical lines.

Traps for translators:
  * name characters are checked through a signed `char`, so bytes >= 0x80 are rejected in keys and
    section names (they are fine in values);
  * continuation needs the backslash right before '\\n' ("\\\\\\r\\n" is not one, a backslash at EOF is
    literal) and joins lines before comments are seen, so a comment ending in '\\' eats the next line;
  * an inline comment only starts at a comment byte that follows whitespace inside the value; one at
    the very start of the value is data;
  * last-wins keeps the first position, and a global key "a.b" is the same entry as key b in [a];
  * "[]" goes back to the global section; names are limited to 31 bytes (the 32nd byte errors);
  * errors are -(kind*65536 + input offset of the offending byte, or of the line end; the key-limit
    and pool-full errors use the offset of the line's first non-blank byte); output-full
    is -(10*65536 + index of the entry being written), checked after each whole entry."""
NAME = "ini"

C = r"""
#define LMAX 200
#define POOL 256
#define MAXK ${MAXKEYS}

static const uint8_t *S;
static uint32_t N, P;
static uint8_t LINE[LMAX];
static uint16_t LPOS[LMAX];
static uint32_t LLEN, LEND;
static uint8_t SEC[32];
static uint32_t SECLEN;
static uint8_t NAME[MAXK][64];
static uint32_t NLEN[MAXK], VOFF[MAXK], VLEN[MAXK];
static uint8_t VP[POOL];
static uint32_t VUSED, COUNT;
static uint8_t TMP[LMAX];
static uint8_t *O;
static uint32_t W, CAP;
static int FULL;

static int32_t err(int32_t kind, uint32_t pos) { return -(kind * 65536 + (int32_t)pos); }
static int is_ws(uint8_t c) { return c == ' ' || c == '\t' || c == '\r'; }
static uint8_t fold(uint8_t c) { return (${FOLD} && c >= 'A' && c <= 'Z') ? (uint8_t)(c + 32) : c; }
static int name_ok(uint8_t b) {
    char c = (char)b;
    return c >= '!' && c != '[' && c != ']' && b != ${SEP};
}

/* Join physical lines ending in a backslash into LINE, remembering each byte's input offset. */
static int32_t read_line(void) {
    LLEN = 0;
    for (;;) {
        uint32_t start = P;
        while (P < N && S[P] != '\n') {
            if (LLEN >= LMAX) return err(1, P);
            LINE[LLEN] = S[P];
            LPOS[LLEN] = (uint16_t)P;
            LLEN++;
            P++;
        }
        LEND = P;
        int cont = P < N && P > start && LINE[LLEN - 1] == '\\';
        if (P < N) P++;
        if (!cont) return 0;
        LLEN--;
    }
}

/* After a closing ']' or '"': only whitespace or a comment may follow. */
static int32_t tail(uint32_t j, uint32_t e) {
    while (j < e && is_ws(LINE[j])) j++;
    if (j < e && LINE[j] != ${COMMENT}) return err(5, LPOS[j]);
    return 0;
}

static int32_t store(const uint8_t *key, uint32_t kl, uint32_t vl, uint32_t at) {
    uint8_t nm[64];
    uint32_t nl = 0, k, idx;
    for (k = 0; k < SECLEN; k++) nm[nl++] = SEC[k];
    if (SECLEN) nm[nl++] = '.';
    for (k = 0; k < kl; k++) nm[nl++] = key[k];
    for (idx = 0; idx < COUNT; idx++) {
        if (NLEN[idx] != nl) continue;
        for (k = 0; k < nl && NAME[idx][k] == nm[k]; k++) {}
        if (k == nl) break;
    }
    if (idx == COUNT) {
        if (COUNT >= MAXK) return err(9, at);
        for (k = 0; k < nl; k++) NAME[idx][k] = nm[k];
        NLEN[idx] = nl;
        COUNT++;
    }
    if (VUSED + vl > POOL) return err(7, at);
    VOFF[idx] = VUSED;
    VLEN[idx] = vl;
    for (k = 0; k < vl; k++) VP[VUSED++] = TMP[k];
    return 0;
}

static int32_t parse_line(void) {
    uint32_t i = 0, e = LLEN, j, kl = 0, vl = 0;
    uint8_t key[32];
    while (i < e && is_ws(LINE[i])) i++;
    while (e > i && is_ws(LINE[e - 1])) e--;
    if (i == e || LINE[i] == ${COMMENT}) return 0;
    if (LINE[i] == '[') {
        uint32_t k = 0;
        for (j = i + 1; j < e && LINE[j] != ']'; j++) {
            if (!name_ok(LINE[j])) return err(2, LPOS[j]);
            if (k >= 31) return err(8, LPOS[j]);
            SEC[k++] = fold(LINE[j]);
        }
        if (j >= e) return err(2, LEND);
        SECLEN = k;
        return tail(j + 1, e);
    }
    j = i;
    while (j < e && LINE[j] != ${SEP}) {
        if (is_ws(LINE[j])) {
            while (is_ws(LINE[j])) j++;  /* stops before e: LINE[e-1] is not whitespace */
            if (LINE[j] != ${SEP}) return err(3, LPOS[j]);
            break;
        }
        if (!name_ok(LINE[j])) return err(3, LPOS[j]);
        if (kl >= 31) return err(8, LPOS[j]);
        key[kl++] = fold(LINE[j]);
        j++;
    }
    if (j >= e) return err(6, LEND);
    if (kl == 0) return err(3, LPOS[j]);
    j++;
    while (j < e && is_ws(LINE[j])) j++;
    if (j < e && LINE[j] == '"') {
        uint32_t q = j++;
        for (;;) {
            if (j >= e) return err(4, LPOS[q]);
            uint8_t c = LINE[j++];
            if (c == '"') break;
            if (c == '\\') {
                if (j >= e) return err(4, LPOS[q]);
                c = LINE[j++];
                c = c == 'n' ? '\n' : c == 't' ? '\t' : c == '0' ? 0 : c;
            }
            TMP[vl++] = c;
        }
        int32_t r = tail(j, e);
        if (r) return r;
    } else {
        uint32_t s = j, m = j;
        for (; j < e; j++) {
            if (LINE[j] == ${COMMENT} && j > s && is_ws(LINE[j - 1])) break;
            if (!is_ws(LINE[j])) m = j + 1;
        }
        for (j = s; j < m; j++) TMP[vl++] = LINE[j];
    }
    return store(key, kl, vl, LPOS[i]);
}

static void put(uint8_t c) {
    if (W >= CAP) { FULL = 1; return; }
    O[W++] = c;
}

static void put_val(uint8_t c) {
    if (c == '\n') { put('\\'); put('n'); }
    else if (c == '\t') { put('\\'); put('t'); }
    else if (c == '\\') { put('\\'); put('\\'); }
    else if (c < 0x20) put('?');
    else put(c);
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    S = in; N = n; P = 0; LLEN = 0; LEND = 0; SECLEN = 0; VUSED = 0; COUNT = 0;
    O = out; W = 0; CAP = cap; FULL = 0;
    while (P < N) {
        int32_t r = read_line();
        if (r) return r;
        r = parse_line();
        if (r) return r;
    }
    for (uint32_t i = 0; i < COUNT; i++) {
        for (uint32_t k = 0; k < NLEN[i]; k++) put(NAME[i][k]);
        put('=');
        for (uint32_t k = 0; k < VLEN[i]; k++) put_val(VP[VOFF[i] + k]);
        put('\n');
        if (FULL) return err(10, i);
    }
    return (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
const LMAX: usize = 200;
const POOL: usize = 256;
const MAXK: usize = ${MAXKEYS};

fn err(kind: i32, pos: usize) -> i32 { -(kind * 65536 + pos as i32) }
fn is_ws(c: u8) -> bool { c == b' ' || c == b'\t' || c == b'\r' }
fn fold(c: u8) -> u8 { if ${FOLD} != 0 && c.is_ascii_uppercase() { c + 32 } else { c } }
fn name_ok(b: u8) -> bool {
    let c = b as i8;
    c >= b'!' as i8 && b != b'[' && b != b']' && b != ${SEP}
}

struct Ini<'a> {
    s: &'a [u8],
    p: usize,
    line: [u8; LMAX],
    lpos: [usize; LMAX],
    llen: usize,
    lend: usize,
    sec: [u8; 32],
    seclen: usize,
    name: [[u8; 64]; MAXK],
    nlen: [usize; MAXK],
    voff: [usize; MAXK],
    vlen: [usize; MAXK],
    vp: [u8; POOL],
    vused: usize,
    count: usize,
    tmp: [u8; LMAX],
}

impl<'a> Ini<'a> {
    fn read_line(&mut self) -> i32 {
        self.llen = 0;
        loop {
            let start = self.p;
            while self.p < self.s.len() && self.s[self.p] != b'\n' {
                if self.llen >= LMAX { return err(1, self.p); }
                self.line[self.llen] = self.s[self.p];
                self.lpos[self.llen] = self.p;
                self.llen += 1;
                self.p += 1;
            }
            self.lend = self.p;
            let cont = self.p < self.s.len() && self.p > start && self.line[self.llen - 1] == b'\\';
            if self.p < self.s.len() { self.p += 1; }
            if !cont { return 0; }
            self.llen -= 1;
        }
    }

    fn tail(&self, mut j: usize, e: usize) -> i32 {
        while j < e && is_ws(self.line[j]) { j += 1; }
        if j < e && self.line[j] != ${COMMENT} { return err(5, self.lpos[j]); }
        0
    }

    fn store(&mut self, key: &[u8], vl: usize, at: usize) -> i32 {
        let mut nm = [0u8; 64];
        let mut nl = 0;
        for k in 0..self.seclen { nm[nl] = self.sec[k]; nl += 1; }
        if self.seclen > 0 { nm[nl] = b'.'; nl += 1; }
        for &c in key { nm[nl] = c; nl += 1; }
        let mut idx = 0;
        while idx < self.count {
            if self.nlen[idx] == nl && self.name[idx][..nl] == nm[..nl] { break; }
            idx += 1;
        }
        if idx == self.count {
            if self.count >= MAXK { return err(9, at); }
            self.name[idx][..nl].copy_from_slice(&nm[..nl]);
            self.nlen[idx] = nl;
            self.count += 1;
        }
        if self.vused + vl > POOL { return err(7, at); }
        self.voff[idx] = self.vused;
        self.vlen[idx] = vl;
        self.vp[self.vused..self.vused + vl].copy_from_slice(&self.tmp[..vl]);
        self.vused += vl;
        0
    }

    fn parse_line(&mut self) -> i32 {
        let mut i = 0;
        let mut e = self.llen;
        while i < e && is_ws(self.line[i]) { i += 1; }
        while e > i && is_ws(self.line[e - 1]) { e -= 1; }
        if i == e || self.line[i] == ${COMMENT} { return 0; }
        if self.line[i] == b'[' {
            let mut k = 0;
            let mut j = i + 1;
            while j < e && self.line[j] != b']' {
                if !name_ok(self.line[j]) { return err(2, self.lpos[j]); }
                if k >= 31 { return err(8, self.lpos[j]); }
                self.sec[k] = fold(self.line[j]);
                k += 1;
                j += 1;
            }
            if j >= e { return err(2, self.lend); }
            self.seclen = k;
            return self.tail(j + 1, e);
        }
        let mut key = [0u8; 32];
        let mut kl = 0;
        let mut j = i;
        while j < e && self.line[j] != ${SEP} {
            if is_ws(self.line[j]) {
                while is_ws(self.line[j]) { j += 1; }
                if self.line[j] != ${SEP} { return err(3, self.lpos[j]); }
                break;
            }
            if !name_ok(self.line[j]) { return err(3, self.lpos[j]); }
            if kl >= 31 { return err(8, self.lpos[j]); }
            key[kl] = fold(self.line[j]);
            kl += 1;
            j += 1;
        }
        if j >= e { return err(6, self.lend); }
        if kl == 0 { return err(3, self.lpos[j]); }
        j += 1;
        while j < e && is_ws(self.line[j]) { j += 1; }
        let mut vl = 0;
        if j < e && self.line[j] == b'"' {
            let q = j;
            j += 1;
            loop {
                if j >= e { return err(4, self.lpos[q]); }
                let mut c = self.line[j];
                j += 1;
                if c == b'"' { break; }
                if c == b'\\' {
                    if j >= e { return err(4, self.lpos[q]); }
                    c = match self.line[j] { b'n' => b'\n', b't' => b'\t', b'0' => 0, x => x };
                    j += 1;
                }
                self.tmp[vl] = c;
                vl += 1;
            }
            let r = self.tail(j, e);
            if r != 0 { return r; }
        } else {
            let s = j;
            let mut m = j;
            while j < e {
                if self.line[j] == ${COMMENT} && j > s && is_ws(self.line[j - 1]) { break; }
                if !is_ws(self.line[j]) { m = j + 1; }
                j += 1;
            }
            for k in s..m { self.tmp[vl] = self.line[k]; vl += 1; }
        }
        let at = self.lpos[i];
        self.store(&key[..kl], vl, at)
    }
}

struct Out<'b> { o: &'b mut [u8], w: usize, full: bool }

impl<'b> Out<'b> {
    fn put(&mut self, c: u8) {
        if self.w >= self.o.len() { self.full = true; return; }
        self.o[self.w] = c;
        self.w += 1;
    }
    fn put_val(&mut self, c: u8) {
        match c {
            b'\n' => { self.put(b'\\'); self.put(b'n'); }
            b'\t' => { self.put(b'\\'); self.put(b't'); }
            b'\\' => { self.put(b'\\'); self.put(b'\\'); }
            0..=0x1f => self.put(b'?'),
            _ => self.put(c),
        }
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut st = Ini {
        s: input, p: 0, line: [0; LMAX], lpos: [0; LMAX], llen: 0, lend: 0, sec: [0; 32], seclen: 0,
        name: [[0; 64]; MAXK], nlen: [0; MAXK], voff: [0; MAXK], vlen: [0; MAXK], vp: [0; POOL],
        vused: 0, count: 0, tmp: [0; LMAX],
    };
    while st.p < input.len() {
        let r = st.read_line();
        if r != 0 { return r; }
        let r = st.parse_line();
        if r != 0 { return r; }
    }
    let mut o = Out { o: out, w: 0, full: false };
    for i in 0..st.count {
        for k in 0..st.nlen[i] { o.put(st.name[i][k]); }
        o.put(b'=');
        for k in 0..st.vlen[i] { o.put_val(st.vp[st.voff[i] + k]); }
        o.put(b'\n');
        if o.full { return err(10, i); }
    }
    o.w as i32
}
"""

# Plausible slip: name characters compared as unsigned bytes, so 0x80.. pass as valid key bytes.
RUST_NAIVE = RUST_REFERENCE.replace("let c = b as i8;\n    c >= b'!' as i8", "let c = b;\n    c >= b'!'")
assert RUST_NAIVE != RUST_REFERENCE

_NAMES = ["host", "port", "Name", "user", "path", "mode", "x", "db", "Timeout", "a.b", "HOST", "k_1", "a-b"]


def params(rng):
    return {"COMMENT": rng.choice([59, 35, 33]), "SEP": rng.choice([61, 58]),
            "FOLD": rng.randint(0, 1), "MAXKEYS": rng.choice([4, 8, 16])}


def _name(rng):
    k = rng.random()
    if k < 0.75:
        return rng.choice(_NAMES)
    if k < 0.87:
        return rng.choice(["k\xe9y", "\xff", "caf\xe9", "n\x7f"])
    return "k" * rng.choice([30, 31, 32])


def _value(rng, cm):
    k = rng.random()
    if k < 0.35:
        return rng.choice(["localhost", "8080", "two words", "", "caf\xe9", "a=b", "x\\y", "C:\\dir"])
    if k < 0.55:
        return rng.choice(["v " + cm + " note", "v" + cm + "x", cm + "start", "v\t" + cm, "a  " + cm + cm])
    if k < 0.8:
        body = rng.choice(["a b", "x\\ny", "tab\\there", 'q\\"q', "back\\\\", "semi;#=:", "", "z\\0z", "\\q"])
        return '"' + body + '"' + rng.choice(["", " ", "  " + cm + " c", "junk", cm])
    if k < 0.9:
        return rng.choice(['"abc', '"abc\\', '"end\\"'])
    return "first \\\n  second" + rng.choice(["", " \\\nthird"])


def _line(rng, p):
    cm, sep = chr(p["COMMENT"]), chr(p["SEP"])
    k = rng.random()
    if k < 0.15:
        return rng.choice(["", " "]) + "[" + rng.choice(_NAMES + [""]) + "]" + rng.choice(["", " ", " " + cm + " s", "x"])
    if k < 0.2:
        return rng.choice(["[" + _name(rng), "[a b]", "[" + _name(rng) + "]"])
    if k < 0.3:
        return cm + rng.choice([" comment", " eats next \\", ""])
    if k < 0.35:
        return rng.choice(["", "   ", "\t"])
    if k < 0.4:
        return rng.choice(["novalue", "key with space" + sep + "1", sep + "x", " " + _name(rng) + " " + cm])
    if k < 0.43:
        return "k" + sep + "v" * rng.choice([60, 197, 198, 199, 205])
    return (rng.choice(["", " "]) + _name(rng) + rng.choice(["", " ", "\t"]) + sep + rng.choice(["", " "])
            + _value(rng, cm))


_GOOD = [
    "[srv]", "[DB] {cm} main", "[]", "host{sep}localhost", "Port {sep} 8080", "path{sep}C:\\dir {cm} win",
    "name{sep}\"a b\\tc\" {cm} q", "a.b{sep}global", "[a]", "b{sep}sectioned", "mode{sep}{cm}keep",
    "{cm} eats next \\", "x{sep}first \\\n  second", "v{sep}caf\xe9 au lait", "Timeout{sep}", "user{sep}\"\"",
]


def _good(rng, p):
    return rng.choice(_GOOD).format(cm=chr(p["COMMENT"]), sep=chr(p["SEP"]))


def inputs(rng, p):
    cases = []
    for _ in range(6):
        clean = rng.random() < 0.45  # mostly-valid configs so successful parses are common
        lines = [_good(rng, p) if clean else _line(rng, p) for _ in range(rng.randint(1, 9))]
        if rng.random() < 0.1:  # duplicates: last wins, may overflow the 256-byte pool
            lines += ["dup" + chr(p["SEP"]) + "x" * rng.choice([5, 40]) for _ in range(rng.randint(2, 8))]
        if rng.random() < 0.1:  # many distinct keys to hit the key limit
            lines += ["key%d%s%d" % (i, chr(p["SEP"]), i) for i in range(rng.randint(3, 18))]
        eol = rng.choice(["\n", "\n", "\r\n", "\\\r\n"]) if rng.random() < 0.15 else "\n"
        src = "".join(ln + (eol if rng.random() < 0.9 else rng.choice(["\n", "\r\n"])) for ln in lines)
        if rng.random() < 0.2:
            src = src[:-1] if src.endswith("\n") else src + "\\"
        b = bytearray(src.encode("latin-1"))
        if rng.random() < 0.25 and b:  # one-byte damage to reach error paths
            b[rng.randrange(len(b))] = rng.choice(b'[]="\\ \n;#:!\xe9')
        cases.append((bytes(b[:4096]), rng.choice([3, 16, 64, 4096, 4096])))
    return cases
