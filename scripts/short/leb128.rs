#![no_std]
fn go(input: &[u8], out: &mut [u8]) -> Result<i32, i32> {
    let (mut q, mut m, mut it) = ([0; 108], 0, input.iter());
    while let Some(&b) = it.next() {
        let (mut b, mut s) = (b as u32, 0);
        let mut v = b & 127;
        while b > 127 {
            b = *it.next().ok_or(-1)? as u32;
            s += 7;
            if s == 28 && b > 15 { return Err(-1); }
            v |= (b & 127) << s;
        }
        if m + 4 > out.len().min(108) { return Err(-1); }
        q[m..m + 4].copy_from_slice(&v.to_le_bytes());
        m += 4;
    }
    let mut acc = 3427967761u32;
    for i in 0..=m {
        *out.get_mut(i).ok_or(-720896 - i as i32)? = if i == m { (acc >> 24) as u8 } else {
            acc = acc.wrapping_mul(2184617917).wrapping_add(q[i] as u32 ^ 188);
            q[i].rotate_left(4) ^ (i / 6) as u8
        };
    }
    Ok(m as i32 + 1)
}
pub fn target(input: &[u8], out: &mut [u8]) -> i32 { go(input, out).unwrap_or_else(|e| e) }
