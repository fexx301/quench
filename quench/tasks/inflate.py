"""inflate: a whole-program family. A legacy-style DEFLATE (RFC 1951) decoder (~125 lines, global
bit cursor) for stored and fixed-Huffman blocks, with an optional zlib header when ${WRAP} is 1.
Dynamic-Huffman blocks are rejected. Output is capped at min(cap, ${MAX_OUT}) and back-references
may reach at most ${MAX_DIST} bytes back.

Traps for translators: header fields and extra bits are read LSB-first but Huffman codes are packed
MSB-first, so the code is built bit by bit with (code << 1) | bit; length symbol 285 is 258 with no
extra bits while 284 + 31 is also 258, and symbols 286/287 and distance codes 30/31 are errors;
back-references copy byte by byte, so dist < len repeats bytes; stored blocks skip to the next byte
boundary and check NLEN only when ${CHECK_NLEN} is 1; distance is checked against both bytes written
and ${MAX_DIST} (dist == ${MAX_DIST} is allowed); a copy that would pass the output limit fails
before writing; the zlib header rejects FDICT and windows above 32K; errors return
-(kind*65536 + bit cursor at the failure), and reading past the input is an error, not zero bits."""
NAME = "inflate"

C = r"""
static const uint8_t *IN;
static uint8_t *OUT;
static uint32_t INN, BP, W, LIMIT;
static int32_t ERR;

static const uint16_t LBASE[29] = {
    3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
    35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
static const uint8_t LEXTRA[29] = {
    0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
    3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
static const uint16_t DBASE[30] = {
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
    257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577};
static const uint8_t DEXTRA[30] = {
    0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
    7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13};

enum { E_EOF = 1, E_NLEN = 2, E_DYNAMIC = 3, E_BTYPE = 4, E_LITLEN = 5,
       E_DCODE = 6, E_FAR = 7, E_FULL = 8, E_HEADER = 9 };

static void fail(int32_t kind) { if (!ERR) ERR = -(kind * 65536 + (int32_t)BP); }

/* one bit, LSB of each byte first */
static uint32_t bit(void) {
    if (ERR) return 0;
    if ((BP >> 3) >= INN) { fail(E_EOF); return 0; }
    uint32_t b = ((uint32_t)IN[BP >> 3] >> (BP & 7)) & 1u;
    BP++;
    return b;
}

/* k-bit field, least significant bit first (headers, extra bits) */
static uint32_t bits(uint32_t k) {
    uint32_t v = 0;
    for (uint32_t i = 0; i < k; i++) v |= bit() << i;
    return v;
}

/* Huffman codes are packed starting with their most significant bit */
static uint32_t huff(uint32_t k, uint32_t code) {
    for (uint32_t i = 0; i < k; i++) code = (code << 1) | bit();
    return code;
}

/* fixed literal/length code: 7, 8 or 9 bits */
static uint32_t lit_symbol(void) {
    uint32_t c = huff(7, 0);
    if (c <= 23) return 256 + c;
    c = huff(1, c);
    if (c >= 48 && c <= 191) return c - 48;
    if (c >= 192 && c <= 199) return 280 + (c - 192);
    c = huff(1, c);
    return 144 + (c - 400);
}

static void stored(void) {
    BP = (BP + 7) & ~7u;
    uint32_t p = BP >> 3;
    if (p + 4 > INN) { fail(E_EOF); return; }
    uint32_t len = (uint32_t)IN[p] | ((uint32_t)IN[p + 1] << 8);
    uint32_t nlen = (uint32_t)IN[p + 2] | ((uint32_t)IN[p + 3] << 8);
    if (${CHECK_NLEN} && (len ^ nlen) != 0xFFFFu) { fail(E_NLEN); return; }
    BP += 32;
    p += 4;
    if (len > INN - p) { fail(E_EOF); return; }
    if (len > LIMIT - W) { fail(E_FULL); return; }
    for (uint32_t i = 0; i < len; i++) OUT[W++] = IN[p + i];
    BP += len * 8;
}

static void fixed(void) {
    for (;;) {
        uint32_t sym = lit_symbol();
        if (ERR) return;
        if (sym < 256) {
            if (W >= LIMIT) { fail(E_FULL); return; }
            OUT[W++] = (uint8_t)sym;
            continue;
        }
        if (sym == 256) return;
        if (sym > 285) { fail(E_LITLEN); return; }
        uint32_t len = LBASE[sym - 257] + bits(LEXTRA[sym - 257]);
        uint32_t dsym = huff(5, 0);
        if (ERR) return;
        if (dsym > 29) { fail(E_DCODE); return; }
        uint32_t dist = DBASE[dsym] + bits(DEXTRA[dsym]);
        if (ERR) return;
        if (dist > W || dist > ${MAX_DIST}) { fail(E_FAR); return; }
        if (len > LIMIT - W) { fail(E_FULL); return; }
        /* byte by byte: an overlapping reference repeats what it just wrote */
        for (uint32_t i = 0; i < len; i++) { OUT[W] = OUT[W - dist]; W++; }
    }
}

static int header_ok(void) {
    if (INN < 2) return 0;
    uint32_t cmf = IN[0], flg = IN[1];
    if ((cmf & 15u) != 8u) return 0;      /* method must be deflate */
    if ((cmf >> 4) > 7u) return 0;        /* window larger than 32K */
    if ((cmf * 256u + flg) % 31u != 0u) return 0;
    if (flg & 32u) return 0;              /* preset dictionary unsupported */
    return 1;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    IN = in; INN = n; OUT = out; BP = 0; W = 0; ERR = 0;
    LIMIT = cap < ${MAX_OUT} ? cap : ${MAX_OUT};
    if (${WRAP}) {
        if (!header_ok()) { fail(E_HEADER); return ERR; }
        BP = 16;
    }
    uint32_t last = 0;
    while (!last) {
        last = bit();
        uint32_t type = bits(2);
        if (ERR) return ERR;
        if (type == 0) stored();
        else if (type == 1) fixed();
        else fail(type == 2 ? E_DYNAMIC : E_BTYPE);
        if (ERR) return ERR;
    }
    return (int32_t)W;
}
"""

RUST_REFERENCE = r"""
#![no_std]
const LBASE: [u32; 29] = [
    3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
    35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258];
const LEXTRA: [u32; 29] = [
    0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
    3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0];
const DBASE: [u32; 30] = [
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
    257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577];
const DEXTRA: [u32; 30] = [
    0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
    7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13];

struct D<'a> { inp: &'a [u8], out: &'a mut [u8], bp: u32, w: usize, limit: usize, err: i32 }

impl<'a> D<'a> {
    fn fail(&mut self, kind: i32) { if self.err == 0 { self.err = -(kind * 65536 + self.bp as i32); } }
    fn bit(&mut self) -> u32 {
        if self.err != 0 { return 0; }
        let i = (self.bp >> 3) as usize;
        if i >= self.inp.len() { self.fail(1); return 0; }
        let b = ((self.inp[i] >> (self.bp & 7)) & 1) as u32;
        self.bp += 1;
        b
    }
    fn bits(&mut self, k: u32) -> u32 {
        let mut v = 0;
        for i in 0..k { v |= self.bit() << i; }
        v
    }
    fn huff(&mut self, k: u32, mut code: u32) -> u32 {
        for _ in 0..k { code = (code << 1) | self.bit(); }
        code
    }
    fn lit_symbol(&mut self) -> u32 {
        let mut c = self.huff(7, 0);
        if c <= 23 { return 256 + c; }
        c = self.huff(1, c);
        if (48..=191).contains(&c) { return c - 48; }
        if (192..=199).contains(&c) { return 280 + (c - 192); }
        c = self.huff(1, c);
        144 + (c - 400)
    }
    fn stored(&mut self) {
        self.bp = (self.bp + 7) & !7;
        let p = (self.bp >> 3) as usize;
        if p + 4 > self.inp.len() { self.fail(1); return; }
        let len = self.inp[p] as u32 | (self.inp[p + 1] as u32) << 8;
        let nlen = self.inp[p + 2] as u32 | (self.inp[p + 3] as u32) << 8;
        if ${CHECK_NLEN} != 0 && (len ^ nlen) != 0xFFFF { self.fail(2); return; }
        self.bp += 32;
        let p = p + 4;
        let len = len as usize;
        if len > self.inp.len() - p { self.fail(1); return; }
        if len > self.limit - self.w { self.fail(8); return; }
        self.out[self.w..self.w + len].copy_from_slice(&self.inp[p..p + len]);
        self.w += len;
        self.bp += len as u32 * 8;
    }
    fn fixed(&mut self) {
        loop {
            let sym = self.lit_symbol();
            if self.err != 0 { return; }
            if sym < 256 {
                if self.w >= self.limit { self.fail(8); return; }
                self.out[self.w] = sym as u8;
                self.w += 1;
                continue;
            }
            if sym == 256 { return; }
            if sym > 285 { self.fail(5); return; }
            let s = (sym - 257) as usize;
            let len = LBASE[s] + self.bits(LEXTRA[s]);
            let dsym = self.huff(5, 0);
            if self.err != 0 { return; }
            if dsym > 29 { self.fail(6); return; }
            let dist = DBASE[dsym as usize] + self.bits(DEXTRA[dsym as usize]);
            if self.err != 0 { return; }
            let (len, dist) = (len as usize, dist as usize);
            if dist > self.w || dist > ${MAX_DIST} { self.fail(7); return; }
            if len > self.limit - self.w { self.fail(8); return; }
            for _ in 0..len { self.out[self.w] = self.out[self.w - dist]; self.w += 1; }
        }
    }
}

fn header_ok(inp: &[u8]) -> bool {
    if inp.len() < 2 { return false; }
    let (cmf, flg) = (inp[0] as u32, inp[1] as u32);
    cmf & 15 == 8 && cmf >> 4 <= 7 && (cmf * 256 + flg) % 31 == 0 && flg & 32 == 0
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let limit = if out.len() < ${MAX_OUT} { out.len() } else { ${MAX_OUT} };
    let mut d = D { inp: input, out, bp: 0, w: 0, limit, err: 0 };
    if ${WRAP} != 0 {
        if !header_ok(input) { d.fail(9); return d.err; }
        d.bp = 16;
    }
    let mut last = 0;
    while last == 0 {
        last = d.bit();
        let t = d.bits(2);
        if d.err != 0 { return d.err; }
        match t {
            0 => d.stored(),
            1 => d.fixed(),
            2 => d.fail(3),
            _ => d.fail(4),
        }
        if d.err != 0 { return d.err; }
    }
    d.w as i32
}
"""

# Plausible slip: the window limit treated as exclusive, so a reference exactly MAX_DIST back fails.
RUST_NAIVE = RUST_REFERENCE.replace("dist > ${MAX_DIST}", "dist >= ${MAX_DIST}")
assert RUST_NAIVE != RUST_REFERENCE

_LBASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
          35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
_LEXTRA = [0] * 8 + [1] * 4 + [2] * 4 + [3] * 4 + [4] * 4 + [5] * 4 + [0]
_DBASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
          257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577]
_DEXTRA = [max(0, i // 2 - 1) for i in range(30)]


def params(rng):
    max_out = rng.choice([300, 700, 2000])
    return {"MAX_OUT": max_out, "MAX_DIST": rng.choice([32, 100, 255] + [1000] * (max_out > 1000)),
            "CHECK_NLEN": rng.randint(0, 1), "WRAP": rng.randint(0, 1)}


class _Bits:
    def __init__(self):
        self.out, self.acc, self.n = bytearray(), 0, 0

    def _bit(self, b):
        self.acc |= b << self.n
        self.n += 1
        if self.n == 8:
            self.out.append(self.acc)
            self.acc = self.n = 0

    def put(self, v, k):  # LSB first
        for i in range(k):
            self._bit((v >> i) & 1)

    def huff(self, code, k):  # MSB first
        for i in range(k - 1, -1, -1):
            self._bit((code >> i) & 1)

    def align(self):
        if self.n:
            self.out.append(self.acc)
            self.acc = self.n = 0


def _lit(b, sym):
    if sym < 144:
        b.huff(0x30 + sym, 8)
    elif sym < 256:
        b.huff(0x190 + sym - 144, 9)
    elif sym < 280:
        b.huff(sym - 256, 7)
    else:
        b.huff(0xC0 + sym - 280, 8)


def _ref(b, rng, length, dist):
    if length == 258 and rng.random() < 0.5:
        _lit(b, 285)
    else:
        i = max(i for i in range(28) if _LBASE[i] <= length)
        _lit(b, 257 + i)
        b.put(length - _LBASE[i], _LEXTRA[i])
    i = max(i for i in range(30) if _DBASE[i] <= dist)
    b.huff(i, 5)
    b.put(dist - _DBASE[i], _DEXTRA[i])


def _byte(rng):
    return rng.choice(b"abcde \n") if rng.random() < 0.7 else rng.randrange(256)


def _stream(rng, p, bad):
    """A stream of 1-3 blocks; with bad=False every reference is in range and every symbol valid."""
    b = _Bits()
    if p["WRAP"]:
        hdr = rng.choice([b"\x78\x01", b"\x78\x9c", b"\x78\xda", b"\x08\x1d", b"\x58\x85"])
        if bad and rng.random() < 0.2:
            hdr = rng.choice([b"\x78\x9d", b"\x88\x98", b"\x78\xbb", b"\x79\x9c"])
        b.out += hdr
    hist = 0
    nblocks = rng.choice([1, 1, 2, 3])
    for k in range(nblocks):
        last = int(k == nblocks - 1)
        kind = rng.random()
        if kind < 0.25 or (k == 0 and rng.random() < 0.15):
            data = bytes(_byte(rng) for _ in range(rng.choice([0, 1, 4, 20, 90, p["MAX_DIST"] + 2])))
            b.put(last, 1)
            b.put(0, 2)
            b.align()
            nlen = len(data) ^ 0xFFFF
            if bad and rng.random() < 0.3:
                nlen ^= 1 << rng.randrange(16)
            b.out += bytes([len(data) & 255, len(data) >> 8, nlen & 255, nlen >> 8]) + data
            hist += len(data)
        elif kind < 0.97 or not bad:
            b.put(last, 1)
            b.put(1, 2)
            for _ in range(rng.randint(1, 15)):
                r = rng.random()
                if hist == 0 or r < 0.45:
                    _lit(b, _byte(rng))
                    hist += 1
                elif bad and r < 0.5:
                    _lit(b, rng.choice([286, 287]))
                elif bad and r < 0.55:
                    _lit(b, 257)
                    b.huff(rng.choice([30, 31]), 5)
                else:
                    length = rng.choice([3, 4, 5, rng.randint(3, 30), rng.randint(3, 30), rng.randint(3, 258), 258])
                    top = min(hist, p["MAX_DIST"])
                    q = rng.random()
                    if q < 0.3:
                        dist = rng.randint(1, min(3, top))  # overlapping copy
                    elif q < 0.45 and hist >= p["MAX_DIST"]:
                        dist = p["MAX_DIST"]
                    elif bad and q < 0.6:
                        dist = min(hist + 1, 32768)  # too far
                    elif bad and q < 0.7:
                        dist = min(p["MAX_DIST"] + 1, 32768)
                    else:
                        dist = rng.randint(1, top)
                    _ref(b, rng, length, dist)
                    hist += length
            _lit(b, 256)
        else:
            b.put(last, 1)
            b.put(rng.choice([2, 3]), 2)
            b.put(rng.getrandbits(16), 16)
    b.align()
    return bytearray(b.out)


def inputs(rng, p):
    cases = []
    for _ in range(6):
        bad = rng.random() < 0.4
        d = _stream(rng, p, bad)
        r = rng.random() if bad else 1.0
        if r < 0.3 and d:  # one-byte damage
            i = rng.randrange(len(d))
            d[i] = d[i] ^ (1 << rng.randrange(8)) if rng.random() < 0.6 else rng.randrange(256)
        elif r < 0.5 and d:
            del d[rng.randrange(len(d)):]
        elif r < 0.6:
            d += bytes(rng.randrange(256) for _ in range(rng.randint(1, 4)))
        cases.append((bytes(d[:4096]), rng.choice([0, 3, 16, 200] + [4096] * 6)))
    return cases
