"""b64tool: a whole-program family. A legacy base64 tool (RFC 4648) in one C file with global state.
The first input byte picks the operation: 'e' encodes the rest, 'd' decodes it. The alphabet's last two
symbols are ${C62} and ${C63} (standard '+' '/' or URL-safe '-' '_'). Encoding emits '=' padding when
${PAD} is 1 and breaks lines with '\\n' every ${WRAP} symbols (0 = never; no newline at the end).
Decoding skips "blank" bytes when ${WS} is 1, rejects nonzero leftover bits when ${STRICT} is 1, and
requires full padding when ${PAD} is 1 (padding is optional but must be well formed when 0).

Traps for translators:
  * "blank" is tested through a signed `char` (`c <= ' '`), so every byte >= 0x80 is skipped too;
  * '=' may only follow 2 or 3 symbols of a group, at most up to 4, and nothing but '=' and blanks may
    follow it; a lone leftover symbol is an error at the end offset, not at the symbol;
  * wrapping counts symbols including '=', and the newline comes before the symbol that would
    exceed the width, so a full last line has no trailing newline;
  * errors are -(kind*65536 + offset in the whole input, op byte included): 1 bad symbol, 2 bad
    padding, 3 nonzero leftover bits (at the last symbol), 4 one leftover symbol (at the end),
    7 output full (at the end), 9 bad or missing op byte (at 0)."""
NAME = "b64tool"

C = r"""
static uint8_t *O;
static uint32_t W, CAP;
static int FULL;

static int32_t err(int32_t kind, uint32_t pos) { return -(kind * 65536 + (int32_t)pos); }

static void put(uint8_t c) {
    if (W >= CAP) { FULL = 1; return; }
    O[W++] = c;
}

static uint8_t sym(uint32_t v) {
    if (v < 26) return (uint8_t)('A' + v);
    if (v < 52) return (uint8_t)('a' + v - 26);
    if (v < 62) return (uint8_t)('0' + v - 52);
    return v == 62 ? ${C62} : ${C63};
}

static int val(uint8_t c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == ${C62}) return 62;
    if (c == ${C63}) return 63;
    return -1;
}

static int32_t enc(const uint8_t *s, uint32_t n) {
    uint32_t i = 0, col = 0, k;
    uint8_t q[4];
    while (i < n) {
        uint32_t b = (uint32_t)s[i] << 16, m = 1;
        if (i + 1 < n) { b |= (uint32_t)s[i + 1] << 8; m++; }
        if (i + 2 < n) { b |= s[i + 2]; m++; }
        i += m;
        q[0] = sym(b >> 18 & 63); q[1] = sym(b >> 12 & 63); q[2] = sym(b >> 6 & 63); q[3] = sym(b & 63);
        for (k = 0; k < 4; k++) {
            if (k > m) {
                if (!${PAD}) break;
                q[k] = '=';
            }
            if (${WRAP} && col == ${WRAP}) { put('\n'); col = 0; }
            put(q[k]);
            col++;
        }
    }
    if (FULL) return err(7, n + 1);
    return (int32_t)W;
}

static int32_t dec(const uint8_t *s, uint32_t n) {
    uint32_t acc = 0, k = 0, pad = 0, last = 0, i;
    for (i = 0; i < n; i++) {
        uint8_t c = s[i];
        if (${WS} && (char)c <= ' ') continue;
        if (c == '=') {
            if (k < 2 || k + pad >= 4) return err(2, i + 1);
            pad++;
            continue;
        }
        if (pad) return err(2, i + 1);
        int v = val(c);
        if (v < 0) return err(1, i + 1);
        acc = acc << 6 | (uint32_t)v;
        k++;
        last = i;
        if (k == 4) {
            put((uint8_t)(acc >> 16)); put((uint8_t)(acc >> 8)); put((uint8_t)acc);
            acc = 0;
            k = 0;
        }
    }
    if (k == 1) return err(4, n + 1);
    if (k) {
        if (${PAD} && k + pad != 4) return err(2, n + 1);
        if (${STRICT} && (acc & (k == 2 ? 15u : 3u))) return err(3, last + 1);
        if (k == 2) put((uint8_t)(acc >> 4));
        else { put((uint8_t)(acc >> 10)); put((uint8_t)(acc >> 2)); }
    }
    if (FULL) return err(7, n + 1);
    return (int32_t)W;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    O = out; W = 0; CAP = cap; FULL = 0;
    if (n == 0) return err(9, 0);
    if (in[0] == 'e') return enc(in + 1, n - 1);
    if (in[0] == 'd') return dec(in + 1, n - 1);
    return err(9, 0);
}
"""

RUST_REFERENCE = r"""
#![no_std]
fn err(kind: i32, pos: usize) -> i32 { -(kind * 65536 + pos as i32) }

fn sym(v: u32) -> u8 {
    match v {
        0..=25 => b'A' + v as u8,
        26..=51 => b'a' + (v - 26) as u8,
        52..=61 => b'0' + (v - 52) as u8,
        62 => ${C62},
        _ => ${C63},
    }
}

fn val(c: u8) -> Option<u32> {
    match c {
        b'A'..=b'Z' => Some((c - b'A') as u32),
        b'a'..=b'z' => Some((c - b'a') as u32 + 26),
        b'0'..=b'9' => Some((c - b'0') as u32 + 52),
        _ if c == ${C62} => Some(62),
        _ if c == ${C63} => Some(63),
        _ => None,
    }
}

struct Out<'a> { o: &'a mut [u8], w: usize, full: bool }

impl<'a> Out<'a> {
    fn put(&mut self, c: u8) {
        if self.w >= self.o.len() { self.full = true; return; }
        self.o[self.w] = c;
        self.w += 1;
    }
}

fn enc(s: &[u8], o: &mut Out) -> i32 {
    let mut col = 0u32;
    for chunk in s.chunks(3) {
        let m = chunk.len();
        let mut b = (chunk[0] as u32) << 16;
        if m > 1 { b |= (chunk[1] as u32) << 8; }
        if m > 2 { b |= chunk[2] as u32; }
        let mut q = [sym(b >> 18 & 63), sym(b >> 12 & 63), sym(b >> 6 & 63), sym(b & 63)];
        for k in 0..4 {
            if k > m {
                if ${PAD} == 0 { break; }
                q[k] = b'=';
            }
            if ${WRAP} != 0 && col == ${WRAP} { o.put(b'\n'); col = 0; }
            o.put(q[k]);
            col += 1;
        }
    }
    if o.full { return err(7, s.len() + 1); }
    o.w as i32
}

fn dec(s: &[u8], o: &mut Out) -> i32 {
    let (mut acc, mut k, mut pad, mut last) = (0u32, 0u32, 0u32, 0usize);
    for (i, &c) in s.iter().enumerate() {
        if ${WS} != 0 && (c as i8) <= b' ' as i8 { continue; }
        if c == b'=' {
            if k < 2 || k + pad >= 4 { return err(2, 1 + i); }
            pad += 1;
            continue;
        }
        if pad > 0 { return err(2, 1 + i); }
        let v = match val(c) { Some(v) => v, None => return err(1, 1 + i) };
        acc = acc << 6 | v;
        k += 1;
        last = i;
        if k == 4 {
            o.put((acc >> 16) as u8); o.put((acc >> 8) as u8); o.put(acc as u8);
            acc = 0;
            k = 0;
        }
    }
    if k == 1 { return err(4, s.len() + 1); }
    if k > 0 {
        if ${PAD} != 0 && k + pad != 4 { return err(2, s.len() + 1); }
        if ${STRICT} != 0 && acc & (if k == 2 { 15 } else { 3 }) != 0 { return err(3, last + 1); }
        if k == 2 { o.put((acc >> 4) as u8); } else { o.put((acc >> 10) as u8); o.put((acc >> 2) as u8); }
    }
    if o.full { return err(7, s.len() + 1); }
    o.w as i32
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut o = Out { o: out, w: 0, full: false };
    match input.first() {
        Some(b'e') => enc(&input[1..], &mut o),
        Some(b'd') => dec(&input[1..], &mut o),
        _ => err(9, 0),
    }
}
"""

# Plausible slip: decode error offsets counted within the data, forgetting the op byte.
RUST_NAIVE = RUST_REFERENCE.replace("err(1, 1 + i)", "err(1, i)").replace("err(2, 1 + i)", "err(2, i)")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    url = rng.random() < 0.5
    return {"C62": 45 if url else 43, "C63": 95 if url else 47, "PAD": rng.randint(0, 1),
            "WRAP": rng.choice([0, 0, 4, 16, 76]), "WS": rng.randint(0, 1), "STRICT": rng.randint(0, 1)}


def _b64(data, p):
    import base64
    s = base64.b64encode(data).decode()
    return s.replace("+", chr(p["C62"])).replace("/", chr(p["C63"]))


def inputs(rng, p):
    cases = []
    for _ in range(6):
        data = bytes(rng.randrange(256) for _ in range(rng.choice([0, 1, 2, 3, 4, 5, 17, 48, 61])))
        k = rng.random()
        if k < 0.3:
            src = b"e" + data
        else:
            s = _b64(data, p)
            r = rng.random()
            if r < 0.2:
                s = s.rstrip("=")
            elif r < 0.3 and s:
                i = rng.randrange(len(s))
                s = s[:i] + rng.choice(["\n", " ", "\r\n", "\t"]) + s[i:]
            elif r < 0.4 and s:
                i = rng.randrange(len(s))
                s = s[:i] + rng.choice(["+", "/", "-", "_", "*", "=", "\x00"]) + s[i + 1:]
            elif r < 0.5 and s.rstrip("="):
                t = s.rstrip("=")
                last = t[-1]
                alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789" + chr(p["C62"]) + chr(p["C63"])
                s = t[:-1] + alpha[(alpha.index(last) + rng.randint(1, 3)) % 64] + s[len(t):]
            elif r < 0.58:
                s = s + rng.choice(["A", "=", "==", "AB=", "A==="])
            elif r < 0.65 and s:
                s = s[:rng.randrange(len(s))]
            b = bytearray(s.encode("latin-1"))
            if rng.random() < 0.12 and b:
                b.insert(rng.randrange(len(b) + 1), rng.choice([0x80, 0xa0, 0xff]))
            src = b"d" + bytes(b)
        if rng.random() < 0.04:
            src = rng.choice([b"", b"x" + src[1:], b"E" + src[1:]])
        cases.append((src[:4096], rng.choice([0, 2, 8, 4096, 4096, 4096])))
    return cases
