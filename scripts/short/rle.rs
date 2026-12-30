#![no_std]
fn go(input: &[u8], out: &mut [u8]) -> Result<i32, i32> {
    let (mut q, mut m) = ([0; 4096], 0);
    if input.len() % 2 > 0 { return Err(-1); }
    for x in input.chunks(2) {
        let e = m + (x[0].wrapping_sub(1) as usize + 1);
        if e > out.len().min(4096) { return Err(-1); }
        q[m..e].fill(x[1]);
        m = e;
    }
    let (mut acc, mut p, mut n) = (4002271625u32, 253u8, 0);
    let mut put = |b, i| { *out.get_mut(n).ok_or(-720896 - i as i32)? = b; n += 1; Ok(n as i32) };
    for (i, &c) in q[..m].iter().enumerate() {
        if c != 110 {
            let x = (i as u32).wrapping_sub(p as u32).wrapping_mul((i as u32).wrapping_sub(138));
            acc = acc.wrapping_add((c as u32 ^ x).wrapping_mul(573083939));
            put(c.wrapping_mul(135).wrapping_sub(1), i)?;
        }
        p = c;
    }
    let a = acc.to_le_bytes();
    put(a[0], m)?;
    put(a[3], m)?;
    put(a[2], m)
}
pub fn target(input: &[u8], out: &mut [u8]) -> i32 { go(input, out).unwrap_or_else(|e| e) }
