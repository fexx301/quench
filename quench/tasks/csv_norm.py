"""csv_norm: a whole-program family. A legacy-style RFC-4180 CSV normaliser (~150 lines of C, global
state). Input fields are split by byte ${SEP}, records by LF or CRLF; output fields are joined by
byte ${OSEP} and records end in '\\n'. A field is re-quoted (inner quotes doubled) when it contains
the output separator, '"', CR or LF, starts or ends with a space-like byte, or always when bit 1 of
${MODE} is set and it is non-empty; an empty field that was quoted in the input stays `""`. At most ${MAXF}
fields per record, 48 bytes per field, and every record must have as many fields as the first.
When bit 2 of ${MODE} is set, spaces and tabs around fields are dropped (also between a closing quote and the
separator). The output ends with a trailer `#<records>x<fields of the first record>\n`.

Traps for translators:
  * "space-like" is tested through a signed `char` (`c <= ' '`), so a field starting or ending with
    a byte >= 0x80 is quoted;
  * only CRLF ends a record: a lone CR is field data (and forces quoting), and after a closing quote
    a CR not followed by LF is junk;
  * the field limit errors at the separator that would start field ${MAXF}+1 (not at ${MAXF});
  * trim mode never treats the separator as a blank (a tab separator stays a separator), and the
    48-byte limit counts bytes before trailing blanks are trimmed;
  * a trailing separator makes one more empty field; a final newline does not make an empty
    record, but a blank line in the middle is a record with one empty field;
  * errors are -(kind*65536 + input offset): unterminated quote at the opening quote, junk after a
    closing quote at the junk byte, a bare quote in an unquoted field at that quote, an over-long
    field at the first byte that does not fit; output-full (-(7*65536 + record index)) is checked
    once per record before the ragged-record check (-(5*65536 + record start)), and once more
    after the trailer as -(7*65536 + total records)."""
NAME = "csv_norm"

C = r"""
#define FMAX 48

static const uint8_t *S;
static uint32_t N, P;
static uint8_t *O;
static uint32_t W, CAP;
static int FULL;
static uint8_t FB[FMAX];
static uint32_t FL;
static int32_t NF0;

static int32_t err(int32_t kind, uint32_t pos) { return -(kind * 65536 + (int32_t)pos); }

static void put(uint8_t c) {
    if (W >= CAP) { FULL = 1; return; }
    O[W++] = c;
}

/* End of an unquoted field: separator, LF, or CR immediately followed by LF. */
static int at_end(void) {
    if (P >= N) return 1;
    uint8_t c = S[P];
    return c == ${SEP} || c == '\n' || (c == '\r' && P + 1 < N && S[P + 1] == '\n');
}

/* Trim mode skips spaces and tabs around fields, except a tab that is the separator. */
static int is_blank(uint8_t c) { return (c == ' ' || c == '\t') && c != ${SEP}; }

static void put_num(uint32_t v) {
    uint8_t b[10];
    uint32_t k = 0;
    do { b[k++] = (uint8_t)('0' + v % 10); v /= 10; } while (v);
    while (k) put(b[--k]);
}

static int needs_quote(int quoted) {
    uint32_t i;
    if (FL == 0) return quoted;
    if (${MODE} & 1) return 1;
    if ((char)FB[0] <= ' ' || (char)FB[FL - 1] <= ' ') return 1;
    for (i = 0; i < FL; i++) {
        uint8_t c = FB[i];
        if (c == ${OSEP} || c == '"' || c == '\n' || c == '\r') return 1;
    }
    return 0;
}

static void emit_field(int quoted) {
    uint32_t i;
    int q = needs_quote(quoted);
    if (q) put('"');
    for (i = 0; i < FL; i++) {
        if (FB[i] == '"') put('"');
        put(FB[i]);
    }
    if (q) put('"');
}

static int32_t field(int *quoted) {
    FL = 0;
    *quoted = 0;
    if (${MODE} & 2) while (P < N && is_blank(S[P])) P++;
    if (P < N && S[P] == '"') {
        uint32_t q = P++;
        *quoted = 1;
        for (;;) {
            if (P >= N) return err(1, q);
            uint8_t c = S[P++];
            if (c == '"') {
                if (P < N && S[P] == '"') P++;
                else break;
            }
            if (FL >= FMAX) return err(6, P - 1);
            FB[FL++] = c;
        }
        if (${MODE} & 2) while (P < N && is_blank(S[P])) P++;
        if (!at_end()) return err(2, P);
        return 0;
    }
    while (!at_end()) {
        if (S[P] == '"') return err(3, P);
        if (FL >= FMAX) return err(6, P);
        FB[FL++] = S[P++];
    }
    if (${MODE} & 2) while (FL > 0 && is_blank(FB[FL - 1])) FL--;
    return 0;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    S = in; N = n; P = 0; O = out; W = 0; CAP = cap; FULL = 0; FL = 0; NF0 = -1;
    uint32_t rec = 0;
    while (P < N) {
        uint32_t rs = P;
        int32_t nf = 0;
        for (;;) {
            int quoted;
            int32_t r = field(&quoted);
            if (r) return r;
            if (nf > 0) put(${OSEP});
            emit_field(quoted);
            nf++;
            if (P < N && S[P] == ${SEP}) {
                if (nf >= ${MAXF}) return err(4, P);
                P++;
                continue;
            }
            break;
        }
        if (P < N) {
            if (S[P] == '\r') P++;
            P++;
        }
        put('\n');
        if (FULL) return err(7, rec);
        if (NF0 < 0) NF0 = nf;
        else if (nf != NF0) return err(5, rs);
        rec++;
    }
    put('#');
    put_num(rec);
    put('x');
    put_num(NF0 < 0 ? 0u : (uint32_t)NF0);
    put('\n');
    if (FULL) return err(7, rec);
    return (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
const FMAX: usize = 48;

fn err(kind: i32, pos: usize) -> i32 { -(kind * 65536 + pos as i32) }
fn is_blank(c: u8) -> bool { (c == b' ' || c == b'\t') && c != ${SEP} }

struct Csv<'a, 'b> {
    s: &'a [u8],
    p: usize,
    o: &'b mut [u8],
    w: usize,
    full: bool,
    fb: [u8; FMAX],
    fl: usize,
}

impl<'a, 'b> Csv<'a, 'b> {
    fn put(&mut self, c: u8) {
        if self.w >= self.o.len() { self.full = true; return; }
        self.o[self.w] = c;
        self.w += 1;
    }

    fn put_num(&mut self, mut v: u32) {
        let mut b = [0u8; 10];
        let mut k = 0;
        loop { b[k] = b'0' + (v % 10) as u8; k += 1; v /= 10; if v == 0 { break; } }
        while k > 0 { k -= 1; self.put(b[k]); }
    }

    fn skip_blank(&mut self) {
        if (${MODE} & 2) != 0 { while self.p < self.s.len() && is_blank(self.s[self.p]) { self.p += 1; } }
    }

    fn at_end(&self) -> bool {
        if self.p >= self.s.len() { return true; }
        let c = self.s[self.p];
        c == ${SEP} || c == b'\n' || (c == b'\r' && self.s.get(self.p + 1) == Some(&b'\n'))
    }

    fn needs_quote(&self, quoted: bool) -> bool {
        if self.fl == 0 { return quoted; }
        if (${MODE} & 1) != 0 { return true; }
        if (self.fb[0] as i8) <= b' ' as i8 || (self.fb[self.fl - 1] as i8) <= b' ' as i8 { return true; }
        self.fb[..self.fl].iter().any(|&c| c == ${OSEP} || c == b'"' || c == b'\n' || c == b'\r')
    }

    fn emit_field(&mut self, quoted: bool) {
        let q = self.needs_quote(quoted);
        if q { self.put(b'"'); }
        for i in 0..self.fl {
            let c = self.fb[i];
            if c == b'"' { self.put(b'"'); }
            self.put(c);
        }
        if q { self.put(b'"'); }
    }

    // Ok(was_quoted) or Err(code)
    fn field(&mut self) -> Result<bool, i32> {
        self.fl = 0;
        self.skip_blank();
        if self.p < self.s.len() && self.s[self.p] == b'"' {
            let q = self.p;
            self.p += 1;
            loop {
                if self.p >= self.s.len() { return Err(err(1, q)); }
                let c = self.s[self.p];
                self.p += 1;
                if c == b'"' {
                    if self.p < self.s.len() && self.s[self.p] == b'"' { self.p += 1; } else { break; }
                }
                if self.fl >= FMAX { return Err(err(6, self.p - 1)); }
                self.fb[self.fl] = c;
                self.fl += 1;
            }
            self.skip_blank();
            if !self.at_end() { return Err(err(2, self.p)); }
            return Ok(true);
        }
        while !self.at_end() {
            if self.s[self.p] == b'"' { return Err(err(3, self.p)); }
            if self.fl >= FMAX { return Err(err(6, self.p)); }
            self.fb[self.fl] = self.s[self.p];
            self.fl += 1;
            self.p += 1;
        }
        if (${MODE} & 2) != 0 { while self.fl > 0 && is_blank(self.fb[self.fl - 1]) { self.fl -= 1; } }
        Ok(false)
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut c = Csv { s: input, p: 0, o: out, w: 0, full: false, fb: [0; FMAX], fl: 0 };
    let mut nf0: Option<u32> = None;
    let mut rec = 0usize;
    while c.p < input.len() {
        let rs = c.p;
        let mut nf: u32 = 0;
        loop {
            let quoted = match c.field() { Ok(q) => q, Err(e) => return e };
            if nf > 0 { c.put(${OSEP}); }
            c.emit_field(quoted);
            nf += 1;
            if c.p < input.len() && input[c.p] == ${SEP} {
                if nf >= ${MAXF} { return err(4, c.p); }
                c.p += 1;
                continue;
            }
            break;
        }
        if c.p < input.len() {
            if input[c.p] == b'\r' { c.p += 1; }
            c.p += 1;
        }
        c.put(b'\n');
        if c.full { return err(7, rec); }
        match nf0 {
            None => nf0 = Some(nf),
            Some(n0) => if nf != n0 { return err(5, rs); },
        }
        rec += 1;
    }
    c.put(b'#');
    c.put_num(rec as u32);
    c.put(b'x');
    c.put_num(nf0.unwrap_or(0));
    c.put(b'\n');
    if c.full { return err(7, rec); }
    c.w as i32
}
"""

# Plausible slip: the field limit checked one too late, so a record of MAXF+1 fields gets through.
RUST_NAIVE = RUST_REFERENCE.replace("if nf >= ${MAXF} {", "if nf > ${MAXF} {")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    return {"SEP": rng.choice([44, 59, 9, 124]), "OSEP": rng.choice([44, 59, 9, 124]),
            "MAXF": rng.choice([3, 4, 6, 8]), "MODE": rng.randint(0, 3)}


def _field(rng, p):
    sep, osep = chr(p["SEP"]), chr(p["OSEP"])
    k = rng.random()
    if k < 0.4:
        return rng.choice(["abc", "42", "", "John Smith", "x", "caf\xe9", "-1.5", "N/A"])
    if k < 0.65:
        body = rng.choice(["a" + sep + "b", 'say ""hi""', "line1\nline2", "", " pad ", "o" + osep + "s",
                           "cr\r\nlf", "\xe9t\xe9", '""'])
        return '"' + body + '"'
    if k < 0.8:
        return rng.choice([" lead", "trail ", "\xffhigh", "high\x80", "lone\rcr", "tab\tin", "o" + osep + "s"])
    if k < 0.85:
        return rng.choice(['"unterminated', '"closed"junk', '"q"\r', 'bare"quote', '"a" '])
    return rng.choice(["w" * rng.choice([47, 48, 49]), '"' + "q" * rng.choice([47, 48, 49]) + '"'])


def inputs(rng, p):
    cases = []
    sep = chr(p["SEP"])
    for _ in range(6):
        clean = rng.random() < 0.5
        width = rng.choice([1, 2, p["MAXF"] - 1, p["MAXF"], p["MAXF"], p["MAXF"] + 1])
        recs = []
        for _ in range(rng.randint(1, 5)):
            w = width if rng.random() < 0.9 else rng.randint(1, p["MAXF"] + 1)
            fs = [_field(rng, p) if not clean else rng.choice(["abc", "", "7", '"a' + sep + 'b"', '"x""y"', " sp"])
                  for _ in range(max(w, 1))]
            recs.append(sep.join(fs))
        eol = rng.choice(["\n", "\r\n"])
        src = eol.join(recs)
        if rng.random() < 0.15:
            src = src.replace(eol, eol + eol, 1)  # blank line in the middle
        if rng.random() < 0.6:
            src += rng.choice([eol, eol, "\r", sep])
        b = bytearray(src.encode("latin-1"))
        if rng.random() < 0.25 and b:  # one-byte damage to reach error paths
            b[rng.randrange(len(b))] = rng.choice(b'"\r\n,;|\t \xe9' + bytes([p["SEP"]]))
        cases.append((bytes(b[:4096]), rng.choice([3, 24, 256, 4096, 4096, 4096])))
    return cases
