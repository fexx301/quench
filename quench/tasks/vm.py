"""Tiny bytecode VM: top 3 bits pick the op, low 5 bits are a sign-extended argument.
Traps: case 1 falls through into case 2; the argument is sign-extended from 5 bits; C division
truncates; the shift is arithmetic; error codes are distinct."""
NAME = "vm"

C = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    int32_t acc = ${INIT};
    uint32_t w = 0;
    for (uint32_t pc = 0; pc < n; pc++) {
        uint8_t op = in[pc];
        int32_t arg = ((int32_t)(op & 31) ^ 16) - 16;
        switch (op >> 5) {
        case 0: acc = (int32_t)((uint32_t)acc + (uint32_t)arg); break;
        case 1: acc = (int32_t)((uint32_t)acc * ${MUL}u);
        case 2: acc ^= arg; break;
        case 3:
            if (arg == 0) return -1;
            if (acc == INT32_MIN && arg == -1) return -2;
            acc = acc / arg; break;
        case 4:
            if (arg == 0) return -1;
            if (arg == -1) { acc = 0; break; }
            acc = acc % arg; break;
        case 5: acc = acc >> (arg & 31); break;
        case 6:
            if (w >= cap) return -3;
            out[w++] = (uint8_t)acc; break;
        default:
            if (acc < 0) return (int32_t)w;
            acc = (int32_t)(0u - (uint32_t)acc) + ${BIAS};
        }
    }
    if (w + 4 > cap) return -4;
    out[w] = (uint8_t)acc; out[w + 1] = (uint8_t)(acc >> 8);
    out[w + 2] = (uint8_t)(acc >> 16); out[w + 3] = (uint8_t)(acc >> 24);
    return (int32_t)(w + 4);
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let mut acc: i32 = ${INIT};
    let mut w = 0usize;
    for &op in input {
        let arg = ((op & 31) as i32 ^ 16) - 16;
        match op >> 5 {
            0 => acc = acc.wrapping_add(arg),
            1 => { acc = (acc as u32).wrapping_mul(${MUL}) as i32; acc ^= arg; }
            2 => acc ^= arg,
            3 => {
                if arg == 0 { return -1; }
                if acc == i32::MIN && arg == -1 { return -2; }
                acc /= arg;
            }
            4 => {
                if arg == 0 { return -1; }
                acc = if arg == -1 { 0 } else { acc % arg };
            }
            5 => acc >>= arg & 31,
            6 => {
                if w >= out.len() { return -3; }
                out[w] = acc as u8;
                w += 1;
            }
            _ => {
                if acc < 0 { return w as i32; }
                acc = (0u32.wrapping_sub(acc as u32) as i32) + ${BIAS};
            }
        }
    }
    if w + 4 > out.len() { return -4; }
    out[w..w + 4].copy_from_slice(&acc.to_le_bytes());
    (w + 4) as i32
}
"""

RUST_NAIVE = RUST_REFERENCE.replace("acc = (acc as u32).wrapping_mul(${MUL}) as i32; acc ^= arg;",
                                    "acc = (acc as u32).wrapping_mul(${MUL}) as i32;")


def params(rng):
    return {"INIT": rng.randint(-1000, 1000), "MUL": rng.choice([3, 5, 31, 257, 65537]), "BIAS": rng.randint(0, 100)}


def inputs(rng, p):
    return [(bytes(rng.randrange(256) for _ in range(rng.randint(0, 24))), rng.choice([0, 2, 8, 64])) for _ in range(6)]
