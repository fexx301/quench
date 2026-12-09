"""Real-world C: the SipHash reference implementation (Aumasson and Bernstein; CC0, MIT or Apache-2.0),
the keyed hash behind hash tables in Rust, Python and the Linux kernel. The C is siphash.c at commit
32d0676, vendored verbatim in third_party/siphash and derived mechanically. Each round picks the key,
the round counts (SipHash-2-4, the 1-3 variant Rust uses, or 4-8) and a 64- or 128-bit output.
Traps for translators: little-endian loads; only the low 8 bits of the length reach the last block;
the 0xee / 0xff / 0xdd tweaks differ between 64- and 128-bit output."""
from .vendored import derive

NAME = "siphash"

SHIMS = r"""
typedef __SIZE_TYPE__ size_t;
#define assert(x) ((void)0)
#define cROUNDS ${CROUNDS}
#define dROUNDS ${DROUNDS}
"""

C = SHIMS + derive("siphash/siphash.c", "94b6c1f3a24072a8a5afc4fea7fb9e95c5fc2e99657b6b712d991029ffdaa88c",
                   replace=(("int siphash(", "static int siphash("),)) + r"""
static const uint8_t QUENCH_KEY[16] = {${KEY}};

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (cap < ${OUTLEN}u) return -1;
    siphash(in, n, QUENCH_KEY, out, ${OUTLEN});
    return ${OUTLEN};
}
"""

RUST_REFERENCE = r"""
#![no_std]
const KEY: [u8; 16] = [${KEY}];

fn le(b: &[u8]) -> u64 {
    let mut x = 0u64;
    for i in 0..8 { x |= (b[i] as u64) << (8 * i); }
    x
}

fn round(v: &mut [u64; 4]) {
    v[0] = v[0].wrapping_add(v[1]); v[1] = v[1].rotate_left(13); v[1] ^= v[0]; v[0] = v[0].rotate_left(32);
    v[2] = v[2].wrapping_add(v[3]); v[3] = v[3].rotate_left(16); v[3] ^= v[2];
    v[0] = v[0].wrapping_add(v[3]); v[3] = v[3].rotate_left(21); v[3] ^= v[0];
    v[2] = v[2].wrapping_add(v[1]); v[1] = v[1].rotate_left(17); v[1] ^= v[2]; v[2] = v[2].rotate_left(32);
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let outlen: usize = ${OUTLEN};
    if out.len() < outlen { return -1; }
    let (k0, k1) = (le(&KEY[..8]), le(&KEY[8..]));
    let mut v = [0x736f6d6570736575u64 ^ k0, 0x646f72616e646f6d ^ k1, 0x6c7967656e657261 ^ k0, 0x7465646279746573 ^ k1];
    if outlen == 16 { v[1] ^= 0xee; }
    let mut chunks = input.chunks_exact(8);
    for c in &mut chunks {
        let m = le(c);
        v[3] ^= m;
        for _ in 0..${CROUNDS} { round(&mut v); }
        v[0] ^= m;
    }
    let mut b = (input.len() as u64) << 56;
    for (i, &x) in chunks.remainder().iter().enumerate() { b |= (x as u64) << (8 * i); }
    v[3] ^= b;
    for _ in 0..${CROUNDS} { round(&mut v); }
    v[0] ^= b;
    v[2] ^= if outlen == 16 { 0xee } else { 0xff };
    for _ in 0..${DROUNDS} { round(&mut v); }
    out[..8].copy_from_slice(&(v[0] ^ v[1] ^ v[2] ^ v[3]).to_le_bytes());
    if outlen == 8 { return 8; }
    v[1] ^= 0xdd;
    for _ in 0..${DROUNDS} { round(&mut v); }
    out[8..16].copy_from_slice(&(v[0] ^ v[1] ^ v[2] ^ v[3]).to_le_bytes());
    16
}
"""

# Big-endian message words: the classic slip when porting a hash by reading the spec's byte diagrams.
RUST_NAIVE = RUST_REFERENCE.replace("        let m = le(c);", "        let m = u64::from_be_bytes([c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7]]);")


def params(rng):
    c, d = rng.choice([(2, 4), (2, 4), (1, 3), (4, 8)])
    return {"CROUNDS": c, "DROUNDS": d, "OUTLEN": rng.choice([8, 16]),
            "KEY": ", ".join(f"0x{rng.randrange(256):02x}" for _ in range(16))}


def inputs(rng, p):
    return [(bytes(rng.randrange(256) for _ in range(rng.choice([0, 1, 7, 8, 9, 15, 16, 63, 64, rng.randint(2, 300)]))),
             rng.choice([0, 7, 8, 15, 16, 64])) for _ in range(8)]
