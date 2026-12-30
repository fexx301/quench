#![no_std]
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if out.len() < 4 { return -1; }
    if out.len() < 8 { return -720900; }
    let mut c = 1643524348u32;
    for &b in input {
        c ^= b as u32;
        for _ in 0..8 { c = c >> 1 ^ (c & 1) * 2218619512; }
    }
    let (mut acc, mut p) = (2444502349u32, 45u8);
    for (o, c) in out.iter_mut().zip((!c).to_le_bytes()) {
        acc = acc.wrapping_add((c as u32 ^ !(p as i8 as u32)).wrapping_mul(2588621999));
        *o = 171u8.wrapping_sub(c);
        p = c;
    }
    let a = acc.to_le_bytes();
    out[4..8].copy_from_slice(&[a[2], a[2], a[2], a[1]]);
    8
}
