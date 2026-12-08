"""LZ77-style decoder. Tags below ${LIT_LIMIT} are literal runs; the rest are back-references
with a 16-bit distance. Trap: the copy is byte-by-byte, so an overlapping reference (dist < len)
repeats bytes. memmove/copy_within semantics are wrong. Each error has its own code."""
NAME = "lz77"

C = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t i = 0, w = 0;
    while (i < n) {
        uint8_t tag = in[i++];
        if (tag < ${LIT_LIMIT}) {
            uint32_t len = (uint32_t)tag + 1;
            if (i + len > n) return -1;
            if (w + len > cap) return -2;
            for (uint32_t k = 0; k < len; k++) out[w++] = in[i++];
        } else {
            if (i + 2 > n) return -3;
            uint32_t len = (uint32_t)(tag - ${LIT_LIMIT}) + ${MIN_MATCH};
            uint32_t dist = (uint32_t)in[i] | ((uint32_t)in[i + 1] << 8);
            i += 2;
            if (dist == 0 || dist > w) return -4;
            if (w + len > cap) return -2;
            for (uint32_t k = 0; k < len; k++) { out[w] = out[w - dist]; w++; }
        }
    }
    return (int32_t)w;
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    let (mut i, mut w) = (0usize, 0usize);
    while i < n {
        let tag = input[i];
        i += 1;
        if tag < ${LIT_LIMIT} {
            let len = tag as usize + 1;
            if i + len > n { return -1; }
            if w + len > out.len() { return -2; }
            out[w..w + len].copy_from_slice(&input[i..i + len]);
            w += len;
            i += len;
        } else {
            if i + 2 > n { return -3; }
            let len = (tag - ${LIT_LIMIT}) as usize + ${MIN_MATCH};
            let dist = input[i] as usize | (input[i + 1] as usize) << 8;
            i += 2;
            if dist == 0 || dist > w { return -4; }
            if w + len > out.len() { return -2; }
            for _ in 0..len { out[w] = out[w - dist]; w += 1; }
        }
    }
    w as i32
}
"""

RUST_NAIVE = RUST_REFERENCE.replace("for _ in 0..len { out[w] = out[w - dist]; w += 1; }",
                                    "out.copy_within(w - dist..w - dist + len.min(dist), w); w += len;")


def params(rng):
    return {"LIT_LIMIT": rng.choice([0x40, 0x80, 0xA0, 0xC0]), "MIN_MATCH": rng.randint(2, 4)}


def inputs(rng, p):
    lit, cases = p["LIT_LIMIT"], []
    for _ in range(6):
        b, w = bytearray(), 0
        for _ in range(rng.randint(1, 10)):
            if w == 0 or rng.random() < 0.45:
                k = rng.randint(1, min(lit, 12))
                b.append(k - 1); b += bytes(rng.randrange(256) for _ in range(k)); w += k
            else:
                ln = rng.randint(0, min(255 - lit, 20))
                dist = rng.choice([1, 2, rng.randint(1, w), w + rng.randint(0, 2), 0])
                b += bytes([lit + ln, dist & 0xFF, dist >> 8]); w += ln + p["MIN_MATCH"]
        if rng.random() < 0.15:
            b = b[:rng.randint(0, len(b))]
        cases.append((bytes(b), rng.choice([8, 32, 64, 4096])))
    return cases
