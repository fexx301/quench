"""hexdump: a whole-program family. An xxd-style dumper in one C file with global state.
Each line covers ${COLS} input bytes: an 8-digit offset (input position + ${START}) and ": ", then the
bytes as hex in groups of ${GROUP} separated by one space, then (when ${ASCII} is 1) two spaces and
the bytes as text ('.' for anything outside 0x20..0x7e), then '\\n'. Hex digits are upper case when
${UPPER} is 1, in offsets too. When ${LE} is 1 each group is printed last byte first. When ${SQUEEZE}
is 1 a full line equal to the line before it is replaced by "*\\n" (once per run) and the dump ends
with a line holding only the final offset.

Traps for translators:
  * the last line is padded with spaces (two per missing byte, plus missing group separators) only
    when the text column is shown; otherwise it stops after its last byte;
  * in little-endian groups a partial group is padded on the left: the missing high bytes print as
    spaces before the bytes that exist;
  * squeezing compares with the previous line's bytes even when that line was itself squeezed, never
    squeezes the last partial line, and the final-offset line is printed even for empty input;
  * output-full is checked after every line: -(7*65536 + offset of that line's first byte), and after
    the final-offset line as -(7*65536 + input length)."""
NAME = "hexdump"

C = r"""
static uint8_t *O;
static uint32_t W, CAP;
static int FULL;

static int32_t err(int32_t kind, uint32_t pos) { return -(kind * 65536 + (int32_t)pos); }

static void put(uint8_t c) {
    if (W >= CAP) { FULL = 1; return; }
    O[W++] = c;
}

static void hex2(uint8_t b) {
    const char *d = ${UPPER} ? "0123456789ABCDEF" : "0123456789abcdef";
    put((uint8_t)d[b >> 4]);
    put((uint8_t)d[b & 15]);
}

static void offset(uint32_t v) {
    int s;
    for (s = 24; s >= 0; s -= 8) hex2((uint8_t)(v >> s));
}

static void line(const uint8_t *p, uint32_t len, uint32_t pos) {
    uint32_t i, g, k;
    offset(pos + ${START});
    put(':');
    put(' ');
    for (g = 0; g < ${COLS}; g += ${GROUP}) {
        if (g >= len && !${ASCII}) break;
        if (g) put(' ');
        for (k = 0; k < ${GROUP}; k++) {
            i = ${LE} ? g + ${GROUP} - 1 - k : g + k;
            if (i < len) hex2(p[i]);
            else if (${ASCII} || ${LE}) { put(' '); put(' '); }
        }
    }
    if (${ASCII}) {
        put(' ');
        put(' ');
        for (i = 0; i < len; i++) put(p[i] >= 0x20 && p[i] < 0x7f ? p[i] : '.');
    }
    put('\n');
}

static int same(const uint8_t *a, const uint8_t *b) {
    uint32_t i;
    for (i = 0; i < ${COLS}; i++) if (a[i] != b[i]) return 0;
    return 1;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t pos = 0;
    int starred = 0;
    O = out; W = 0; CAP = cap; FULL = 0;
    while (pos < n) {
        uint32_t len = n - pos < ${COLS} ? n - pos : ${COLS};
        if (${SQUEEZE} && pos && len == ${COLS} && same(in + pos, in + pos - ${COLS})) {
            if (!starred) { put('*'); put('\n'); starred = 1; }
        } else {
            starred = 0;
            line(in + pos, len, pos);
        }
        if (FULL) return err(7, pos);
        pos += len;
    }
    if (${SQUEEZE}) {
        offset(n + ${START});
        put('\n');
        if (FULL) return err(7, n);
    }
    return (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
const COLS: usize = ${COLS};
const GROUP: usize = ${GROUP};

fn err(kind: i32, pos: usize) -> i32 { -(kind * 65536 + pos as i32) }

struct Out<'a> { o: &'a mut [u8], w: usize, full: bool }

impl<'a> Out<'a> {
    fn put(&mut self, c: u8) {
        if self.w >= self.o.len() { self.full = true; return; }
        self.o[self.w] = c;
        self.w += 1;
    }
    fn hex2(&mut self, b: u8) {
        let d: &[u8; 16] = if ${UPPER} != 0 { b"0123456789ABCDEF" } else { b"0123456789abcdef" };
        self.put(d[(b >> 4) as usize]);
        self.put(d[(b & 15) as usize]);
    }
    fn offset(&mut self, v: u32) {
        for s in [24, 16, 8, 0] { self.hex2((v >> s) as u8); }
    }
    fn line(&mut self, p: &[u8], pos: usize) {
        let len = p.len();
        self.offset((pos as u32).wrapping_add(${START}));
        self.put(b':');
        self.put(b' ');
        let mut g = 0;
        while g < COLS {
            if g >= len && ${ASCII} == 0 { break; }
            if g > 0 { self.put(b' '); }
            for k in 0..GROUP {
                let i = if ${LE} != 0 { g + GROUP - 1 - k } else { g + k };
                if i < len { self.hex2(p[i]); } else if ${ASCII} != 0 || ${LE} != 0 { self.put(b' '); self.put(b' '); }
            }
            g += GROUP;
        }
        if ${ASCII} != 0 {
            self.put(b' ');
            self.put(b' ');
            for &b in p { self.put(if (0x20..0x7f).contains(&b) { b } else { b'.' }); }
        }
        self.put(b'\n');
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut o = Out { o: out, w: 0, full: false };
    let n = input.len();
    let mut pos = 0;
    let mut starred = false;
    while pos < n {
        let len = core::cmp::min(n - pos, COLS);
        if ${SQUEEZE} != 0 && pos > 0 && len == COLS && input[pos..pos + COLS] == input[pos - COLS..pos] {
            if !starred { o.put(b'*'); o.put(b'\n'); starred = true; }
        } else {
            starred = false;
            o.line(&input[pos..pos + len], pos);
        }
        if o.full { return err(7, pos); }
        pos += len;
    }
    if ${SQUEEZE} != 0 {
        o.offset((n as u32).wrapping_add(${START}));
        o.put(b'\n');
        if o.full { return err(7, n); }
    }
    o.w as i32
}
"""

# Plausible slip: output-full reported at the next line's offset (checked after advancing).
RUST_NAIVE = RUST_REFERENCE.replace("if o.full { return err(7, pos); }\n        pos += len;",
                                    "pos += len;\n        if o.full { return err(7, pos); }")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    return {"COLS": rng.choice([8, 12, 16]), "GROUP": rng.choice([1, 2, 4]), "UPPER": rng.randint(0, 1),
            "ASCII": rng.randint(0, 1), "LE": rng.randint(0, 1), "SQUEEZE": rng.randint(0, 1),
            "START": rng.choice([0, 0, 256, 4096, 0xfffff000])}


def inputs(rng, p):
    cols = p["COLS"]
    cases = []
    for _ in range(6):
        k = rng.random()
        if k < 0.35:
            data = bytes(rng.randrange(256) for _ in range(rng.choice([0, 1, cols - 1, cols, cols + 3, 3 * cols, 100])))
        elif k < 0.6:  # repeated lines to reach squeezing
            row = bytes(rng.randrange(256) for _ in range(cols))
            other = bytes(rng.randrange(256) for _ in range(cols))
            parts = [rng.choice([row, row, row, other]) for _ in range(rng.randint(2, 7))]
            data = b"".join(parts) + row[:rng.choice([0, 0, 1, cols - 1])]
        else:  # text-like, with DEL and high bytes
            data = bytes(rng.choice(b"abc XYZ09~\x7f\x1f\x80\xff\n\t") for _ in range(rng.choice([5, cols, 2 * cols + 1, 40])))
        cases.append((data[:4096], rng.choice([5, 40, 4096, 4096, 4096])))
    return cases
