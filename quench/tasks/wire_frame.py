"""Stateful wire-frame accumulator with an FNV-style mixer.
Trap for translators: C promotes uint8_t to int before `-` and `>>` (arithmetic shift of a
negative difference); u8 arithmetic in Rust does not."""
NAME = "wire_frame"

C = r"""
int32_t target(const uint8_t *buf, uint32_t len, uint8_t *out, uint32_t cap) {
    if (len < 5 || cap < 4) return -1;
    int32_t acc = (int32_t)((uint32_t)buf[0] | ((uint32_t)buf[1] << 8) |
                            ((uint32_t)buf[2] << 16) | ((uint32_t)buf[3] << 24));
    uint8_t prev = buf[4];
    uint32_t crc = ${BASIS}u;
    for (uint32_t i = 5; i < len; i++) {
        int32_t step = ((int32_t)buf[i] - (int32_t)prev) >> ${SHIFT};
        acc = acc + step * ${MULT};            /* signed overflow here is UB */
        uint32_t mix = (uint32_t)acc ^ (uint32_t)buf[i];
        crc = (crc ^ (mix & 0xffu)) * ${PRIME}u;
        prev = buf[i];
    }
    uint32_t d = crc ^ (uint32_t)acc;
    out[0] = (uint8_t)d; out[1] = (uint8_t)(d >> 8); out[2] = (uint8_t)(d >> 16); out[3] = (uint8_t)(d >> 24);
    return 4;
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(buf: &[u8], out: &mut [u8]) -> i32 {
    if buf.len() < 5 || out.len() < 4 { return -1; }
    let mut acc = i32::from_le_bytes([buf[0], buf[1], buf[2], buf[3]]);
    let mut prev = buf[4];
    let mut crc: u32 = ${BASIS};
    for &cur in &buf[5..] {
        let step = ((cur as i32) - (prev as i32)) >> ${SHIFT};
        acc = match acc.checked_add(step * ${MULT}) { Some(v) => v, None => panic!() };
        let mix = (acc as u32) ^ (cur as u32);
        crc = (crc ^ (mix & 0xff)).wrapping_mul(${PRIME});
        prev = cur;
    }
    out[..4].copy_from_slice(&(crc ^ acc as u32).to_le_bytes());
    4
}
"""

# Plausible bug: u8 wrapping_sub then logical shift, instead of C's promoted signed arithmetic.
RUST_NAIVE = RUST_REFERENCE.replace(
    "let step = ((cur as i32) - (prev as i32)) >> ${SHIFT};",
    "let step = (cur.wrapping_sub(prev) >> ${SHIFT}) as i32;",
).replace("match acc.checked_add(step * ${MULT}) { Some(v) => v, None => panic!() }",
          "acc.wrapping_add(step * ${MULT})")


def params(rng):
    return {"SHIFT": rng.randint(1, 3), "MULT": rng.randrange(3, 1024, 2),
            "BASIS": rng.getrandbits(32), "PRIME": rng.getrandbits(32) | 1}


def inputs(rng, p):
    cases = []
    for _ in range(8):
        n = rng.choice([0, 4, 5, 6, rng.randint(7, 64)])
        hdr = rng.choice([0, 1000, rng.getrandbits(16), 0x7FFFFF00]).to_bytes(4, "little")
        body = bytes(rng.randrange(256) for _ in range(max(0, n - 4)))
        cases.append(((hdr + body)[:n], rng.choice([0, 3, 4, 64])))
    return cases
