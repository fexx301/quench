//! Trezor's encoder for ECDSA signatures, from 64 bytes to the DER form that Bitcoin transactions carry, in safe Rust.
#![no_std]

/// Writes a 32-byte number as a DER integer: no needless zeros in front, and one if it would look negative. Returns where it ends.
fn put_integer(number: &[u8], out: &mut [u8], start: usize) -> usize {
    let mut i = 0;
    while i < 31 && number[i] == 0 {
        i += 1;
    }
    let mut end = start + 2;
    if number[i] >= 0x80 {
        out[end] = 0;
        end += 1;
    }
    while i < 32 {
        out[end] = number[i];
        end += 1;
        i += 1;
    }
    out[start] = 2;
    out[start + 1] = (end - start - 2) as u8;
    end
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if input.len() != 64 || out.len() < 72 {
        return -1;
    }
    let (r, s) = input.split_at(32);
    let middle = put_integer(r, out, 2);
    let end = put_integer(s, out, middle);
    out[0] = 0x30;
    out[1] = (end - 2) as u8;
    end as i32
}
