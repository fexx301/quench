"""TLV records with a checksum quirk. Traps: `char` is signed on this target (types >= 0x80
are skipped); `~sum == 0` is never true because ~ promotes the byte to int (the C is the
spec, quirk included); a trailing odd byte is ignored."""
NAME = "tlv"

C = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t i = 0, w = 0;
    int32_t total = 0;
    while (i + 2 <= n) {
        char type = (char)in[i];
        uint8_t len = in[i + 1];
        i += 2;
        if (i + len > n) return -1;
        uint8_t sum = 0;
        for (uint32_t k = 0; k < len; k++) sum += in[i + k];
        if (type < 0) { total -= len; i += len; continue; }
        if (~sum == 0) total += ${BONUS};
        else if ((uint8_t)~sum == 0) total += 1;
        if (type % ${MOD} == ${REM}) {
            if (w + len > cap) return -2;
            for (uint32_t k = 0; k < len; k++) out[w++] = in[i + k] ^ (uint8_t)type;
        }
        i += len;
    }
    if (w + 4 > cap) return -3;
    out[w] = (uint8_t)total; out[w + 1] = (uint8_t)(total >> 8);
    out[w + 2] = (uint8_t)(total >> 16); out[w + 3] = (uint8_t)(total >> 24);
    return (int32_t)(w + 4);
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    let (mut i, mut w) = (0usize, 0usize);
    let mut total: i32 = 0;
    while i + 2 <= n {
        let ty = input[i] as i8;
        let len = input[i + 1] as usize;
        i += 2;
        if i + len > n { return -1; }
        let mut sum: u8 = 0;
        for k in 0..len { sum = sum.wrapping_add(input[i + k]); }
        if ty < 0 { total -= len as i32; i += len; continue; }
        // C: `~sum == 0` promotes sum to int first, so it is never true.
        if !sum == 0 { total += 1; }
        if ty as i32 % ${MOD} == ${REM} {
            if w + len > out.len() { return -2; }
            for k in 0..len { out[w] = input[i + k] ^ ty as u8; w += 1; }
        }
        i += len;
    }
    if w + 4 > out.len() { return -3; }
    out[w..w + 4].copy_from_slice(&total.to_le_bytes());
    (w + 4) as i32
}
"""

RUST_NAIVE = RUST_REFERENCE.replace("if !sum == 0 { total += 1; }", "if !sum == 0 { total += ${BONUS}; }")


def params(rng):
    m = rng.randint(2, 5)
    return {"BONUS": rng.randint(2, 99), "MOD": m, "REM": rng.randrange(m)}


def inputs(rng, p):
    cases = []
    for _ in range(6):
        b = bytearray()
        for _ in range(rng.randint(0, 8)):
            ln = rng.randint(0, 9)
            body = bytearray(rng.randrange(256) for _ in range(ln))
            if ln and rng.random() < 0.3:  # make the checksum byte-sum 0xFF
                body[-1] = (0xFF - sum(body[:-1])) & 0xFF
            b += bytes([rng.choice([rng.randrange(0x80), rng.randrange(0x80, 0x100)]), ln]) + body
        if rng.random() < 0.3:
            b.append(rng.randrange(256))
        cases.append((bytes(b), rng.choice([4, 16, 64, 4096])))
    return cases
