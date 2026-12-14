#![no_std]

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if input.len() != 8 || out.len() < 4 {
        return -1;
    }
    let x = u32::from_le_bytes(input[..4].try_into().unwrap());
    let y = u32::from_le_bytes(input[4..].try_into().unwrap());
    out[..4].copy_from_slice(&x.wrapping_add(y).to_le_bytes());
    4
}
