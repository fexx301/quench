//! One step of BLAKE2b, as Trezor's firmware computes it, in safe Rust.
#![no_std]

const START: [u64; 8] = [
    0x6a09e667f3bcc908, 0xbb67ae8584caa73b, 0x3c6ef372fe94f82b, 0xa54ff53a5f1d36f1,
    0x510e527fade682d1, 0x9b05688c2b3e6c1f, 0x1f83d9abfb41bd6b, 0x5be0cd19137e2179,
];
const ORDER: [[usize; 16]; 12] = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    [14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3],
    [11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4],
    [7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8],
    [9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13],
    [2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9],
    [12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11],
    [13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10],
    [6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5],
    [10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    [14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3],
];

fn mix(v: &mut [u64; 16], [a, b, c, d]: [usize; 4], x: u64, y: u64) {
    v[a] = v[a].wrapping_add(v[b]).wrapping_add(x);
    v[d] = (v[d] ^ v[a]).rotate_right(32);
    v[c] = v[c].wrapping_add(v[d]);
    v[b] = (v[b] ^ v[c]).rotate_right(24);
    v[a] = v[a].wrapping_add(v[b]).wrapping_add(y);
    v[d] = (v[d] ^ v[a]).rotate_right(16);
    v[c] = v[c].wrapping_add(v[d]);
    v[b] = (v[b] ^ v[c]).rotate_right(63);
}

/// `state` is the hash so far, then the byte count and the two flags for the last block.
fn compress(state: [u64; 12], block: [u64; 16]) -> [u64; 8] {
    let mut v = [0; 16];
    v[..8].copy_from_slice(&state[..8]);
    v[8..].copy_from_slice(&START);
    for i in 0..4 {
        v[12 + i] ^= state[8 + i];
    }
    for m in ORDER {
        for i in 0..4 {
            mix(&mut v, [i, i + 4, i + 8, i + 12], block[m[2 * i]], block[m[2 * i + 1]]);
        }
        for i in 0..4 {
            mix(&mut v, [i, (i + 1) % 4 + 4, (i + 2) % 4 + 8, (i + 3) % 4 + 12], block[m[2 * i + 8]], block[m[2 * i + 9]]);
        }
    }
    let mut next = [0; 8];
    for i in 0..8 {
        next[i] = state[i] ^ v[i] ^ v[i + 8];
    }
    next
}

fn words<const N: usize>(bytes: &[u8]) -> [u64; N] {
    let mut words = [0; N];
    for (word, b) in words.iter_mut().zip(bytes.chunks_exact(8)) {
        *word = u64::from_le_bytes([b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7]]);
    }
    words
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if input.len() != 224 || out.len() < 64 {
        return -1;
    }
    let next = compress(words(&input[..96]), words(&input[96..]));
    for (o, word) in out.chunks_exact_mut(8).zip(next) {
        o.copy_from_slice(&word.to_le_bytes());
    }
    64
}
