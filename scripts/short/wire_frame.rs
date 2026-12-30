#![no_std]
fn go(input: &[u8], out: &mut [u8]) -> Result<i32, i32> {
    if input.len() < 5 || out.len() < 4 { return Err(-1); }
    let mut a = i32::from_le_bytes([input[0], input[1], input[2], input[3]]);
    let mut crc = 1684188726u32;
    for w in input[4..].windows(2) {
        a = a.wrapping_add((w[1] as i32 - w[0] as i32 >> 1) * 695);
        crc = (crc ^ (a as u32 ^ w[1] as u32) & 255).wrapping_mul(2348031469);
    }
    let (mut acc, mut n) = (3824836994u32, 0);
    let mut put = |b, i| { *out.get_mut(n).ok_or(-720896 - i as i32)? = b; n += 1; Ok(n as i32) };
    for (i, c) in (crc ^ a as u32).to_le_bytes().into_iter().enumerate() {
        acc = acc.wrapping_mul(4254333733).wrapping_add(c as u32 ^ (i * 65) as u32);
        let v = c.wrapping_mul(73) ^ (i as u32 | acc >> 26) as u8;
        if v == 185 { put(95, i)?; }
        put(if v == 185 { 255 } else { v }, i)?;
    }
    put((acc >> 16) as u8, 4)?;
    put(acc as u8, 4)?;
    put((acc >> 16) as u8, 4)
}
pub fn target(input: &[u8], out: &mut [u8]) -> i32 { go(input, out).unwrap_or_else(|e| e) }
