"""Real-world C: musl libc's dn_expand (MIT), DNS name decompression, a classic home of parser CVEs.
The C is musl v1.2.5 src/network/dn_expand.c, vendored verbatim in third_party/musl and derived
mechanically. Input: a 2-byte little-endian offset, then a DNS message. Output: dn_expand's return
value (2 bytes, little-endian), then the expanded name.
Traps for translators: either of the top two bits marks a pointer (not only 0xC0); the iteration
counter that ends pointer loops; the 254-byte cap; the length is fixed at the first pointer."""
from .vendored import derive

NAME = "dn_expand"

C = derive("musl/dn_expand.c", "65f33dceff184f13aa3f9a6d5617d1ef5c33ae144c8b0940c9a4265a51bac463",
           replace=(("int __dn_expand(", "static int __dn_expand("),), drop=("weak_alias(",)) + r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (n < 2 || cap < 2) return -1;
    uint32_t off = in[0] | (uint32_t)in[1] << 8;
    if (off >= n - 2) return -2;
    int r = __dn_expand(in + 2, in + n, in + 2 + off, (char *)out + 2, (int)(cap - 2));
    if (r < 0) return -3;
    uint32_t k = 0;
    while (out[2 + k]) k++;
    out[0] = (uint8_t)r; out[1] = (uint8_t)(r >> 8);
    return (int32_t)(k + 2);
}
"""

RUST_REFERENCE = r"""
#![no_std]
fn dn_expand(msg: &[u8], src: usize, dest: &mut [u8]) -> i32 {
    let end = msg.len();
    let mut p = src;
    if p == end || dest.is_empty() { return -1; }
    let dend = dest.len().min(254);
    let mut d = 0usize;
    let mut len: i32 = -1;
    let mut i = 0usize;
    while i < end {
        let c = msg[p];
        if c & 0xc0 != 0 {
            if p + 1 == end { return -1; }
            let j = (((c & 0x3f) as usize) << 8) | msg[p + 1] as usize;
            if len < 0 { len = (p + 2 - src) as i32; }
            if j >= end { return -1; }
            p = j;
        } else if c != 0 {
            if d != 0 { dest[d] = b'.'; d += 1; }
            let j = c as usize;
            p += 1;
            if j >= end - p || j >= dend - d { return -1; }
            dest[d..d + j].copy_from_slice(&msg[p..p + j]);
            d += j;
            p += j;
        } else {
            dest[d] = 0;
            if len < 0 { len = (p + 1 - src) as i32; }
            return len;
        }
        i += 2;
    }
    -1
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if input.len() < 2 || out.len() < 2 { return -1; }
    let off = input[0] as usize | (input[1] as usize) << 8;
    let msg = &input[2..];
    if off >= msg.len() { return -2; }
    let (head, rest) = out.split_at_mut(2);
    let r = dn_expand(msg, off, rest);
    if r < 0 { return -3; }
    let k = rest.iter().position(|&b| b == 0).unwrap_or(0);
    head[0] = r as u8;
    head[1] = (r >> 8) as u8;
    (k + 2) as i32
}
"""

# The RFC reserves 0x40 and 0x80, so a careful-looking translation treats only 0xC0 as a pointer.
RUST_NAIVE = RUST_REFERENCE.replace("if c & 0xc0 != 0 {", "if c & 0xc0 == 0xc0 {")


def params(rng):
    return {}


ALNUM = b"abcdefghijklmnopqrstuvwxyz0123456789-"


def inputs(rng, p):
    out = []
    for _ in range(8):
        msg, starts = bytearray(), []
        for _ in range(rng.randint(1, 4)):
            starts.append(len(msg))
            for _ in range(rng.choice([0, 1, 2, 3, rng.randint(4, 8)])):
                n = rng.choice([1, 2, 3, rng.randint(4, 20), 63])
                msg += bytes([n]) + bytes(rng.choice(ALNUM) for _ in range(n))
            if rng.random() < 0.5:
                msg.append(0)
            else:  # compression pointer to an earlier name or to itself (a loop), sometimes with reserved bits
                r = rng.random()  # mostly an earlier name; sometimes itself (a loop) or anywhere
                t = rng.choice(starts[:-1] or starts) if r < 0.85 else starts[-1] if r < 0.92 else rng.randrange(len(msg) + 4)
                msg += bytes([rng.choice([0xC0, 0xC0, 0x40, 0x80]) | (t >> 8 & 0x3F), t & 0xFF])
        for _ in range(rng.choice([0, 0, 0, 0, 1, 2])):
            msg[rng.randrange(len(msg))] = rng.randrange(256)
        if rng.random() < 0.08:
            msg = msg[:rng.randrange(len(msg) + 1)]
        off = rng.choice(starts) if rng.random() < 0.85 else rng.randrange(len(msg) + 2)
        out.append((off.to_bytes(2, "little") + bytes(msg), rng.choice([0, 3, 12, 64, 256, 300, 300, 300])))
    return out
