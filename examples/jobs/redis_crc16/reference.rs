#![no_std]

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if out.len() < 2 {
        return -1;
    }
    let mut crc = 0u16;
    for &byte in input {
        crc ^= u16::from(byte) << 8;
        for _ in 0..8 {
            crc = if crc & 0x8000 != 0 { (crc << 1) ^ 0x1021 } else { crc << 1 };
        }
    }
    out[..2].copy_from_slice(&crc.to_be_bytes());
    2
}
