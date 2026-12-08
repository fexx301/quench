"""Run-length decoder writing into a caller buffer.
Trap for translators: a count byte of 0 means a run of ${ZERO_RUN}, not an empty run."""
NAME = "rle"

C = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (n & 1) return -1;
    uint32_t w = 0;
    for (uint32_t i = 0; i < n; i += 2) {
        uint32_t c = in[i] ? in[i] : ${ZERO_RUN};
        if (w + c > cap) return -1;
        for (uint32_t k = 0; k < c; k++) out[w++] = in[i + 1];
    }
    return (int32_t)w;
}
"""

RUST_REFERENCE = r"""
#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if input.len() % 2 == 1 { return -1; }
    let mut w = 0usize;
    for pair in input.chunks_exact(2) {
        let c = if pair[0] == 0 { ${ZERO_RUN} } else { pair[0] as usize };
        if w + c > out.len() { return -1; }
        out[w..w + c].fill(pair[1]);
        w += c;
    }
    w as i32
}
"""

RUST_NAIVE = RUST_REFERENCE.replace("if pair[0] == 0 { ${ZERO_RUN} } else { pair[0] as usize }", "pair[0] as usize")


def params(rng):
    return {"ZERO_RUN": rng.choice([64, 128, 256, 300])}


def inputs(rng, p):
    cases = []
    for _ in range(8):
        n = rng.randrange(0, 40)
        data = bytes(rng.choice([0, 1, 2, 3, 200, 255]) if i % 2 == 0 else rng.randrange(256) for i in range(n))
        cases.append((data, rng.choice([0, 1, 64, 300, 4096])))
    return cases
