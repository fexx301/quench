//! The permutation inside SHA-3 and Ethereum's Keccak-256, as Trezor's firmware computes it, in safe Rust.
#![no_std]

const CONSTANTS: [u64; 24] = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808a, 0x8000000080008000,
    0x000000000000808b, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008a, 0x0000000000000088, 0x0000000080008009, 0x000000008000000a,
    0x000000008000808b, 0x800000000000008b, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800a, 0x800000008000000a,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
];
const ROTATIONS: [u32; 25] = [0, 1, 62, 28, 27, 36, 44, 6, 55, 20, 3, 10, 43, 25, 39, 41, 45, 15, 21, 8, 18, 2, 61, 56, 14];

fn permute(a: &mut [u64; 25]) {
    for constant in CONSTANTS {
        let mut parity = [0; 5];
        for x in 0..5 {
            parity[x] = a[x] ^ a[x + 5] ^ a[x + 10] ^ a[x + 15] ^ a[x + 20];
        }
        for i in 0..25 {
            a[i] ^= parity[(i + 1) % 5].rotate_left(1) ^ parity[(i + 4) % 5];
        }
        let mut b = [0; 25];
        for y in 0..5 {
            for x in 0..5 {
                b[y + 5 * ((2 * x + 3 * y) % 5)] = a[x + 5 * y].rotate_left(ROTATIONS[x + 5 * y]);
            }
        }
        for row in (0..25).step_by(5) {
            for x in 0..5 {
                a[row + x] = b[row + x] ^ (!b[row + (x + 1) % 5] & b[row + (x + 2) % 5]);
            }
        }
        a[0] ^= constant;
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if input.len() != 200 || out.len() < 200 {
        return -1;
    }
    let mut state = [0; 25];
    for (lane, bytes) in state.iter_mut().zip(input.chunks_exact(8)) {
        for (i, b) in bytes.iter().enumerate() {
            *lane |= u64::from(*b) << (8 * i);
        }
    }
    permute(&mut state);
    for (bytes, lane) in out.chunks_exact_mut(8).zip(state) {
        bytes.copy_from_slice(&lane.to_le_bytes());
    }
    200
}
