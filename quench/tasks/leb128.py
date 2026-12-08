"""Unsigned LEB128 stream decoder: up to ${MAX_VALUES} u32 values, written little-endian.
Trap for translators: the 5th byte may only carry 4 bits; anything above must be rejected."""
NAME = "leb128"

C = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t i = 0, w = 0, count = 0;
    while (i < n) {
        uint32_t v = 0, shift = 0;
        for (;;) {
            if (i >= n) return -1;
            uint8_t b = in[i++];
            if (shift == 28 && (b & 0xF0)) return -1;
            v |= (uint32_t)(b & 0x7F) << shift;
            if (!(b & 0x80)) break;
            shift += 7;
        }
        if (++count > ${MAX_VALUES}) return -1;
        if (w + 4 > cap) return -1;
        out[w] = (uint8_t)v; out[w + 1] = (uint8_t)(v >> 8); out[w + 2] = (uint8_t)(v >> 16); out[w + 3] = (uint8_t)(v >> 24);
        w += 4;
    }
    return (int32_t)w;
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let (mut i, mut w, mut count) = (0usize, 0usize, 0u32);
    while i < input.len() {
        let (mut v, mut shift) = (0u32, 0u32);
        loop {
            if i >= input.len() { return -1; }
            let b = input[i];
            i += 1;
            if shift == 28 && b & 0xF0 != 0 { return -1; }
            v |= ((b & 0x7F) as u32) << shift;
            if b & 0x80 == 0 { break; }
            shift += 7;
        }
        count += 1;
        if count > ${MAX_VALUES} { return -1; }
        if w + 4 > out.len() { return -1; }
        out[w..w + 4].copy_from_slice(&v.to_le_bytes());
        w += 4;
    }
    w as i32
}
"""

# Plausible bug: no overflow check on the 5th byte (high bits silently dropped).
RUST_NAIVE = RUST_REFERENCE.replace("if shift == 28 && b & 0xF0 != 0 { return -1; }",
                                    "if shift > 28 { return -1; }").replace(
    "v |= ((b & 0x7F) as u32) << shift;", "v |= ((b & 0x7F) as u32).wrapping_shl(shift);")


def _enc(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


def params(rng):
    return {"MAX_VALUES": rng.randint(8, 64)}


def inputs(rng, p):
    cases = []
    for _ in range(8):
        parts = []
        for _ in range(rng.randint(0, 12)):
            kind = rng.random()
            if kind < 0.6:
                parts.append(_enc(rng.choice([0, 1, 127, 128, 16383, rng.getrandbits(32)])))
            elif kind < 0.8:  # 5-byte value with an over-wide last byte
                parts.append(bytes([0xFF, 0xFF, 0xFF, 0xFF, rng.randrange(0x10, 0x80)]))
            else:
                parts.append(bytes(rng.randrange(256) for _ in range(rng.randint(1, 3))))
        cases.append((b"".join(parts)[:4096], rng.choice([0, 4, 16, 64, 4096])))
    for n in (p["MAX_VALUES"], p["MAX_VALUES"] + 1):  # the per-round limit itself, so last round's answer fails
        cases.append((b"".join(_enc(rng.choice([0, 1, 300])) for _ in range(n)), 4096))
    return cases
