#![no_std]
fn mix(v: &mut [u64; 4], n: i32) -> [u8; 8] {
    for _ in 0..n {
        for (a, b, r, t) in [(0, 1, 13, 32), (2, 3, 16, 0), (0, 3, 21, 0), (2, 1, 17, 32)] {
            v[a] = v[a].wrapping_add(v[b]);
            v[b] = v[b].rotate_left(r) ^ v[a];
            v[a] = v[a].rotate_left(t);
        }
    }
    (v[0] ^ v[1] ^ v[2] ^ v[3]).to_le_bytes()
}
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if out.len() < 16 { return -1; }
    if out.len() < 19 { return -720912; }
    let (k, l) = (0xb492d01a02e85114u64, 0x3e7c5d6347e029fau64);
    let mut v = [0x736f6d6570736575 ^ k, 0x646f72616e646f83 ^ l, 0x6c7967656e657261 ^ k, 0x7465646279746573 ^ l];
    for i in 0..=input.len() / 8 {
        let x = &input[i * 8..input.len().min(i * 8 + 8)];
        let mut b = [0; 8];
        b[..x.len()].copy_from_slice(x);
        if x.len() < 8 { b[7] = input.len() as u8; }
        let m = u64::from_le_bytes(b);
        v[3] ^= m;
        mix(&mut v, 4);
        v[0] ^= m;
    }
    v[2] ^= 0xee;
    let a = mix(&mut v, 8);
    v[1] ^= 0xdd;
    let (mut acc, mut p) = (4073182093u32, 92u8);
    for (o, c) in out.iter_mut().zip(a.into_iter().chain(mix(&mut v, 8))) {
        acc = acc.wrapping_mul(841929127).wrapping_add(c as u32 ^ (p as u32 + 14 & (7 ^ p as i8 as u32)));
        *o = c.wrapping_mul(7).wrapping_sub(58);
        p = c;
    }
    out[16..19].fill((acc >> 24) as u8);
    19
}
