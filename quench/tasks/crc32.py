"""Reflected CRC-32 with a per-round polynomial, init and final xor.
Trap for translators: empty input is valid and returns init ^ xorout."""
NAME = "crc32"

C = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (cap < 4) return -1;
    uint32_t c = ${INIT}u;
    for (uint32_t i = 0; i < n; i++) {
        c ^= in[i];
        for (int k = 0; k < 8; k++) c = (c >> 1) ^ (${POLY}u & (0u - (c & 1u)));
    }
    c ^= ${XOROUT}u;
    out[0] = (uint8_t)c; out[1] = (uint8_t)(c >> 8); out[2] = (uint8_t)(c >> 16); out[3] = (uint8_t)(c >> 24);
    return 4;
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if out.len() < 4 { return -1; }
    let mut c: u32 = ${INIT};
    for &b in input {
        c ^= b as u32;
        for _ in 0..8 { c = if c & 1 != 0 { (c >> 1) ^ ${POLY} } else { c >> 1 }; }
    }
    out[..4].copy_from_slice(&(c ^ ${XOROUT}).to_le_bytes());
    4
}
"""

RUST_NAIVE = RUST_REFERENCE.replace("if out.len() < 4 { return -1; }", "if out.len() < 4 || input.is_empty() { return -1; }")


def params(rng):
    return {"POLY": rng.getrandbits(32) | 0x80000000, "INIT": rng.choice([0, 0xFFFFFFFF, rng.getrandbits(32)]),
            "XOROUT": rng.choice([0, 0xFFFFFFFF, rng.getrandbits(32)])}


def inputs(rng, p):
    return [(bytes(rng.randrange(256) for _ in range(rng.choice([0, 1, 2, rng.randint(3, 64)]))),
             rng.choice([0, 3, 4, 64])) for _ in range(8)]
