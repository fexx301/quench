"""tar_list: a whole-program family. A `tar -t`-style lister for ustar/v7 archives in one C file.
The input is a sequence of 512-byte headers, each followed by its data rounded up to 512 bytes. For each
entry it prints [mode as 4 octal digits and a space, when ${VERBOSE} is 1], a type letter, the size in
decimal, the name (prefix + '/' + name when the header has ustar magic and a prefix), and " -> " plus
the link target for hard and symbolic links, then '\\n'. It ends with "=<entries>\\n". At most ${MAXE}
entries. When ${STRICT} is 1 the magic must be "ustar" followed by NUL or space.

Traps for translators:
  * the checksum is accepted if it equals the unsigned byte sum OR the signed-`char` sum (old tars
    summed signed bytes), with the checksum field itself counted as eight spaces;
  * octal fields skip leading spaces and stop at NUL or space; any other non-octal byte is an error;
  * link, device, directory and FIFO entries (types '1'..'6') own no data blocks whatever their size
    field says; every other type, including unknown ones, does;
  * a 100-byte name has no terminating NUL; a prefix only counts with ustar magic;
  * the first all-zero block ends the archive and anything after it is ignored, but running out of
    input in the middle of a block is an error;
  * errors are -(kind*65536 + offset): 1 truncated (at the header), 2 bad checksum (at the checksum
    field), 3 bad octal digit (at that byte), 4 bad magic, 5 too many entries (at the header),
    7 output full (at the header, or at the input length after the trailer)."""
NAME = "tar_list"

C = r"""
static uint8_t *O;
static uint32_t W, CAP, BAD;
static int FULL;
static const uint8_t *S;

static int32_t err(int32_t kind, uint32_t pos) { return -(kind * 65536 + (int32_t)pos); }

static void put(uint8_t c) {
    if (W >= CAP) { FULL = 1; return; }
    O[W++] = c;
}

static void put_dec(uint64_t v) {
    uint8_t b[20];
    uint32_t k = 0;
    do { b[k++] = (uint8_t)('0' + v % 10); v /= 10; } while (v);
    while (k) put(b[--k]);
}

static void put_str(const uint8_t *p, uint32_t max) {
    uint32_t i;
    for (i = 0; i < max && p[i]; i++) put(p[i]);
}

static int oct(uint32_t at, uint32_t w, uint64_t *v) {
    uint32_t i = 0;
    *v = 0;
    while (i < w && S[at + i] == ' ') i++;
    for (; i < w; i++) {
        uint8_t c = S[at + i];
        if (c == 0 || c == ' ') break;
        if (c < '0' || c > '7') { BAD = at + i; return -1; }
        *v = *v * 8 + (uint64_t)(c - '0');
    }
    return 0;
}

static uint8_t tch(uint8_t t) {
    switch (t) {
    case '1': return 'h';
    case '2': return 'l';
    case '3': return 'c';
    case '4': return 'b';
    case '5': return 'd';
    case '6': return 'p';
    case '0': case 0: case '7': return '-';
    default: return '?';
    }
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t off = 0, cnt = 0, i;
    int ended = 0;
    O = out; W = 0; CAP = cap; FULL = 0; S = in;
    while (n - off >= 512) {
        const uint8_t *h = in + off;
        uint64_t chk, size, mode = 0, need;
        uint32_t u = 0;
        int32_t s = 0;
        for (i = 0; i < 512; i++) if (h[i]) break;
        if (i == 512) { ended = 1; break; }
        if (oct(off + 148, 8, &chk)) return err(3, BAD);
        for (i = 0; i < 512; i++) {
            uint8_t c = (i >= 148 && i < 156) ? ' ' : h[i];
            u += c;
            s += (signed char)c;
        }
        if (chk != u && (int64_t)chk != s) return err(2, off + 148);
        int ustar = h[257] == 'u' && h[258] == 's' && h[259] == 't' && h[260] == 'a' && h[261] == 'r';
        if (${STRICT} && !(ustar && (h[262] == 0 || h[262] == ' '))) return err(4, off + 257);
        if (oct(off + 124, 12, &size)) return err(3, BAD);
        if (${VERBOSE} && oct(off + 100, 8, &mode)) return err(3, BAD);
        if (cnt >= ${MAXE}) return err(5, off);
        uint8_t t = h[156];
        need = (t >= '1' && t <= '6') ? 0 : (size + 511) / 512 * 512;
        if (need > n - off - 512) return err(1, off);
        if (${VERBOSE}) {
            put((uint8_t)('0' + (mode >> 9 & 7))); put((uint8_t)('0' + (mode >> 6 & 7)));
            put((uint8_t)('0' + (mode >> 3 & 7))); put((uint8_t)('0' + (mode & 7)));
            put(' ');
        }
        put(tch(t));
        put(' ');
        put_dec(size);
        put(' ');
        if (ustar && h[345]) { put_str(h + 345, 155); put('/'); }
        put_str(h, 100);
        if (t == '1' || t == '2') { put(' '); put('-'); put('>'); put(' '); put_str(h + 157, 100); }
        put('\n');
        if (FULL) return err(7, off);
        cnt++;
        off += 512 + (uint32_t)need;
    }
    if (!ended && off < n) return err(1, off);
    put('=');
    put_dec(cnt);
    put('\n');
    if (FULL) return err(7, n);
    return (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
fn err(kind: i32, pos: usize) -> i32 { -(kind * 65536 + pos as i32) }

struct Out<'a> { o: &'a mut [u8], w: usize, full: bool }

impl<'a> Out<'a> {
    fn put(&mut self, c: u8) {
        if self.w >= self.o.len() { self.full = true; return; }
        self.o[self.w] = c;
        self.w += 1;
    }
    fn put_dec(&mut self, mut v: u64) {
        let mut b = [0u8; 20];
        let mut k = 0;
        loop { b[k] = b'0' + (v % 10) as u8; k += 1; v /= 10; if v == 0 { break; } }
        while k > 0 { k -= 1; self.put(b[k]); }
    }
    fn put_str(&mut self, p: &[u8]) {
        for &c in p { if c == 0 { break; } self.put(c); }
    }
}

// Ok(value) or Err(offset of the bad byte)
fn oct(s: &[u8], at: usize, w: usize) -> Result<u64, usize> {
    let f = &s[at..at + w];
    let mut i = 0;
    while i < w && f[i] == b' ' { i += 1; }
    let mut v = 0u64;
    while i < w {
        let c = f[i];
        if c == 0 || c == b' ' { break; }
        if !(b'0'..=b'7').contains(&c) { return Err(at + i); }
        v = v * 8 + (c - b'0') as u64;
        i += 1;
    }
    Ok(v)
}

fn tch(t: u8) -> u8 {
    match t {
        b'1' => b'h', b'2' => b'l', b'3' => b'c', b'4' => b'b', b'5' => b'd', b'6' => b'p',
        b'0' | 0 | b'7' => b'-',
        _ => b'?',
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    let mut o = Out { o: out, w: 0, full: false };
    let (mut off, mut cnt, mut ended) = (0usize, 0u32, false);
    while n - off >= 512 {
        let h = &input[off..off + 512];
        if h.iter().all(|&b| b == 0) { ended = true; break; }
        let chk = match oct(input, off + 148, 8) { Ok(v) => v, Err(p) => return err(3, p) };
        let (mut u, mut s) = (0u32, 0i32);
        for (i, &b) in h.iter().enumerate() {
            let c = if (148..156).contains(&i) { b' ' } else { b };
            u += c as u32;
            s += c as i8 as i32;
        }
        if chk != u as u64 && chk as i64 != s as i64 { return err(2, off + 148); }
        let ustar = &h[257..262] == b"ustar";
        if ${STRICT} != 0 && !(ustar && (h[262] == 0 || h[262] == b' ')) { return err(4, off + 257); }
        let size = match oct(input, off + 124, 12) { Ok(v) => v, Err(p) => return err(3, p) };
        let mut mode = 0u64;
        if ${VERBOSE} != 0 {
            mode = match oct(input, off + 100, 8) { Ok(v) => v, Err(p) => return err(3, p) };
        }
        if cnt >= ${MAXE} { return err(5, off); }
        let t = h[156];
        let need = if (b'1'..=b'6').contains(&t) { 0 } else { (size + 511) / 512 * 512 };
        if need > (n - off - 512) as u64 { return err(1, off); }
        if ${VERBOSE} != 0 {
            for sh in [9, 6, 3, 0] { o.put(b'0' + (mode >> sh & 7) as u8); }
            o.put(b' ');
        }
        o.put(tch(t));
        o.put(b' ');
        o.put_dec(size);
        o.put(b' ');
        if ustar && h[345] != 0 { o.put_str(&h[345..500]); o.put(b'/'); }
        o.put_str(&h[..100]);
        if t == b'1' || t == b'2' {
            for &c in b" -> " { o.put(c); }
            o.put_str(&h[157..257]);
        }
        o.put(b'\n');
        if o.full { return err(7, off); }
        cnt += 1;
        off += 512 + need as usize;
    }
    if !ended && off < n { return err(1, off); }
    o.put(b'=');
    o.put_dec(cnt as u64);
    o.put(b'\n');
    if o.full { return err(7, n); }
    o.w as i32
}
"""

# Plausible slip: every entry's size is skipped as data, links and directories included.
RUST_NAIVE = RUST_REFERENCE.replace("if (b'1'..=b'6').contains(&t) { 0 } else { (size + 511) / 512 * 512 }",
                                    "(size + 511) / 512 * 512")
assert RUST_NAIVE != RUST_REFERENCE


def params(rng):
    return {"VERBOSE": rng.randint(0, 1), "STRICT": rng.randint(0, 1), "MAXE": rng.choice([2, 3, 4, 8])}


MAGICS = [b"ustar\x0000", b"ustar  \x00", b"\x00" * 8, b"ustaR\x0000"]


def _hdr(rng, name, size, typ, prefix=b"", link=b"", magic=MAGICS[0], size_field=None, chk="u"):
    h = bytearray(512)
    h[0:len(name)] = name
    h[100:108] = b"%07o\x00" % rng.choice([0o644, 0o755, 0o4755, 0o777])
    h[108:116] = b"0001750\x00"
    h[116:124] = b"  1750 \x00"
    h[124:136] = size_field if size_field is not None else b"%011o\x00" % size
    h[136:148] = b"%011o\x00" % 1700000000
    h[156] = typ
    h[157:157 + len(link)] = link
    h[257:265] = magic
    h[345:345 + len(prefix)] = prefix
    h[148:156] = b" " * 8
    u = sum(h)
    s = sum(b - 256 if b > 127 else b for b in h)
    val = {"u": u, "s": s if s >= 0 else u, "bad": u + 1}[chk]
    h[148:156] = rng.choice([b"%06o\x00 " % val, b"  %05o\x00" % val if val < 0o100000 else b"%07o\x00" % val])
    return bytes(h)


def inputs(rng, p):
    cases = []
    for _ in range(4):
        out = bytearray()
        for _ in range(rng.randint(0, 4)):
            typ = rng.choice(b"00007125\x00\x00346X")
            size = rng.choice([0, 0, 1, 100, 511, 512, 513, 900])
            name = rng.choice([b"a.txt", b"dir/sub/file.c", b"n" * 100, b"n" * 99, b"caf\xe9.txt", b"\xff\xfe\x80"])
            prefix = rng.choice([b"", b"", b"usr/local/share"])
            link = rng.choice([b"target", b"../x"]) if typ in b"12" else b""
            magic = rng.choice(MAGICS[:3]) if rng.random() < 0.9 else MAGICS[3]
            k = rng.random()
            size_field = None
            if k < 0.06:
                size_field = rng.choice([b"0000000008\x00\x00", b"   12      ", b"00000000017 ", b"0000000x123\x00"])
            chk = "s" if rng.random() < 0.2 else ("bad" if rng.random() < 0.05 else "u")
            out += _hdr(rng, name, size, typ, prefix, link, magic, size_field, chk)
            out += bytes(rng.randrange(256) for _ in range(min(size, 600)))
            if (size + 511) // 512 * 512 > min(size, 600) and rng.random() < 0.9:
                out += bytes((size + 511) // 512 * 512 - min(size, 600))
        out += bytes(512 * rng.choice([0, 1, 1, 2]))
        if rng.random() < 0.2 and out:
            out = out[:rng.randrange(len(out))]
        if rng.random() < 0.1:
            out += b"junk"
        cases.append((bytes(out[:4096]), rng.choice([6, 30, 4096, 4096, 4096])))
    return cases
