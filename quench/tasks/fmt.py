"""printf-style formatter. Each 6-byte record is spec, precision, then a u32 argument (LE).
spec: bits 0-1 conv (d,u,x,c), bit 2 '-', bit 3 '0', bit 4 '+', bits 5-7 width/${WSCALE}.
Traps: precision 0 with value 0 prints no digits; precision or '-' disables '0' padding;
INT_MIN negation; the sign goes before zero padding; '+' applies only to d; trailing bytes are an error."""
NAME = "fmt"

C = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t i = 0, w = 0;
    while (i + 6 <= n) {
        uint8_t spec = in[i], pb = in[i + 1];
        uint32_t raw = (uint32_t)in[i + 2] | ((uint32_t)in[i + 3] << 8)
                     | ((uint32_t)in[i + 4] << 16) | ((uint32_t)in[i + 5] << 24);
        i += 6;
        int conv = spec & 3, left = (spec >> 2) & 1, zero = (spec >> 3) & 1, plus = (spec >> 4) & 1;
        uint32_t width = (uint32_t)(spec >> 5) * ${WSCALE};
        int has_prec = pb & 0x80;
        uint32_t prec = pb & ${PMASK};
        char digits[16];
        uint32_t nd = 0;
        char sign = 0;
        if (conv == 3) {
            digits[0] = (char)raw; nd = 1; has_prec = 0; zero = 0;
        } else {
            uint32_t u = raw, base = (conv == 2) ? 16 : 10;
            if (conv == 0) {
                int32_t v = (int32_t)raw;
                if (v < 0) { sign = '-'; u = 0u - raw; }
                else if (plus) sign = '+';
            }
            while (u) {
                uint32_t d = u % base;
                digits[nd++] = (char)(d < 10 ? '0' + d : 'a' + d - 10);
                u /= base;
            }
            if (has_prec) zero = 0;
            else if (nd == 0) digits[nd++] = '0';
        }
        uint32_t pad0 = (has_prec && prec > nd) ? prec - nd : 0;
        uint32_t body = (sign ? 1u : 0u) + pad0 + nd;
        if (zero && !left && width > body) { pad0 += width - body; body = width; }
        uint32_t padsp = width > body ? width - body : 0;
        if (w + padsp + body > cap) return -1;
        if (!left) while (padsp) { out[w++] = ' '; padsp--; }
        if (sign) out[w++] = (uint8_t)sign;
        while (pad0) { out[w++] = '0'; pad0--; }
        if (conv == 3) out[w++] = (uint8_t)digits[0];
        else while (nd) out[w++] = (uint8_t)digits[--nd];
        while (padsp) { out[w++] = ' '; padsp--; }
    }
    if (i != n) return -2;
    return (int32_t)w;
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    let (mut i, mut w) = (0usize, 0usize);
    while i + 6 <= n {
        let spec = input[i];
        let pb = input[i + 1];
        let raw = u32::from_le_bytes([input[i + 2], input[i + 3], input[i + 4], input[i + 5]]);
        i += 6;
        let conv = spec & 3;
        let left = spec & 4 != 0;
        let mut zero = spec & 8 != 0;
        let plus = spec & 16 != 0;
        let width = (spec >> 5) as usize * ${WSCALE};
        let mut has_prec = pb & 0x80 != 0;
        let prec = (pb & ${PMASK}) as usize;
        let mut digits = [0u8; 16];
        let mut nd = 0usize;
        let mut sign = 0u8;
        if conv == 3 {
            digits[0] = raw as u8; nd = 1; has_prec = false; zero = false;
        } else {
            let mut u = raw;
            let base = if conv == 2 { 16 } else { 10 };
            if conv == 0 {
                if (raw as i32) < 0 { sign = b'-'; u = 0u32.wrapping_sub(raw); }
                else if plus { sign = b'+'; }
            }
            while u != 0 {
                let d = (u % base) as u8;
                digits[nd] = if d < 10 { b'0' + d } else { b'a' + d - 10 };
                nd += 1;
                u /= base;
            }
            if has_prec { zero = false; } else if nd == 0 { digits[0] = b'0'; nd = 1; }
        }
        let mut pad0 = if has_prec && prec > nd { prec - nd } else { 0 };
        let mut body = (sign != 0) as usize + pad0 + nd;
        if zero && !left && width > body { pad0 += width - body; body = width; }
        let mut padsp = if width > body { width - body } else { 0 };
        if w + padsp + body > out.len() { return -1; }
        if !left { while padsp > 0 { out[w] = b' '; w += 1; padsp -= 1; } }
        if sign != 0 { out[w] = sign; w += 1; }
        while pad0 > 0 { out[w] = b'0'; w += 1; pad0 -= 1; }
        if conv == 3 { out[w] = digits[0]; w += 1; }
        else { while nd > 0 { nd -= 1; out[w] = digits[nd]; w += 1; } }
        while padsp > 0 { out[w] = b' '; w += 1; padsp -= 1; }
    }
    if i != n { return -2; }
    w as i32
}
"""

# The classic slip: printing "0" for a zero value even when precision is given.
RUST_NAIVE = RUST_REFERENCE.replace("if has_prec { zero = false; } else if nd == 0 { digits[0] = b'0'; nd = 1; }",
                                    "if has_prec { zero = false; } if nd == 0 { digits[0] = b'0'; nd = 1; }")


def params(rng):
    return {"WSCALE": rng.randint(1, 3), "PMASK": rng.choice([7, 15, 31])}


def inputs(rng, p):
    vals = [0, 1, 9, 10, 255, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xFFFFFFF6]
    cases = []
    for _ in range(6):
        b = bytearray()
        for _ in range(rng.randint(0, 6)):
            v = rng.choice(vals + [rng.getrandbits(32), rng.getrandbits(8)])
            b += bytes([rng.randrange(256), rng.choice([0, 0x80, 0x81, rng.randrange(256)])]) + v.to_bytes(4, "little")
        if rng.random() < 0.15:
            b.append(rng.randrange(256))
        cases.append((bytes(b), rng.choice([4, 16, 64, 4096])))
    return cases
