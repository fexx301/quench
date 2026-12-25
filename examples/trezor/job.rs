//! Trezor's decoder for SegWit addresses (BIP 173 and BIP 350), in safe Rust.
#![no_std]

const CHARACTERS: &[u8; 32] = b"qpzry9x8gf2tvdw0s3jn54khce6mua7l";
const GENERATOR: [u32; 5] = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3];

#[derive(Clone, Copy, PartialEq)]
enum Encoding {
    Bech32,
    Bech32m,
}

fn checksum_step(sum: u32) -> u32 {
    let mut next = (sum & 0x1ff_ffff) << 5;
    for (bit, g) in GENERATOR.iter().enumerate() {
        if sum >> (25 + bit) & 1 == 1 {
            next ^= g;
        }
    }
    next
}

/// Splits `text` into its prefix and the 5-bit values behind the last `1`, which go into `data`.
/// Returns the prefix as it is written, how many values there are without the checksum, and the encoding.
fn bech32_decode<'a>(text: &'a [u8], data: &mut [u8; 84]) -> Option<(&'a [u8], usize, Encoding)> {
    if text.len() < 8 {
        return None;
    }
    let one = text.iter().rposition(|&c| c == b'1')?;
    let (prefix, values) = (&text[..one], &text[one + 1..]);
    if prefix.is_empty() || prefix.len() > 83 || values.len() < 6 {
        return None;
    }
    let mut sum = 1;
    for c in prefix {
        if !(33..=126).contains(c) {
            return None;
        }
        sum = checksum_step(sum) ^ u32::from(c.to_ascii_lowercase() >> 5);
    }
    sum = checksum_step(sum);
    for c in prefix {
        sum = checksum_step(sum) ^ u32::from(c & 31);
    }
    let count = values.len() - 6;
    for (i, c) in values.iter().enumerate() {
        let v = CHARACTERS.iter().position(|x| *x == c.to_ascii_lowercase())? as u8;
        sum = checksum_step(sum) ^ u32::from(v);
        if i < count {
            data[i] = v;
        }
    }
    if text.iter().any(u8::is_ascii_lowercase) && text.iter().any(u8::is_ascii_uppercase) {
        return None;
    }
    match sum {
        1 => Some((prefix, count, Encoding::Bech32)),
        0x2bc830a3 => Some((prefix, count, Encoding::Bech32m)),
        _ => None,
    }
}

/// The witness version of `address` if it is valid and starts with `hrp`. The program goes into `program`, and its length into `len`.
/// As in the C, both may have changed when the answer is `None`.
fn segwit_addr_decode(hrp: &[u8], address: &[u8], program: &mut [u8], len: &mut usize) -> Option<u8> {
    let mut data = [0u8; 84];
    if address.len() > 90 {
        return None;
    }
    let (prefix, count, encoding) = bech32_decode(address, &mut data)?;
    if count == 0 || count > 65 || prefix.len() != hrp.len() {
        return None;
    }
    if prefix.iter().zip(hrp).any(|(p, h)| p.to_ascii_lowercase() != *h) {
        return None;
    }
    let version = data[0];
    let expected = if version == 0 { Encoding::Bech32 } else { Encoding::Bech32m };
    if version > 16 || encoding != expected {
        return None;
    }
    let (mut pending, mut bits) = (0u32, 0);
    *len = 0;
    for v in &data[1..count] {
        pending = pending << 5 | u32::from(*v);
        bits += 5;
        if bits >= 8 {
            bits -= 8;
            program[*len] = (pending >> bits) as u8;
            *len += 1;
        }
    }
    if bits >= 5 || (pending << (8 - bits)) as u8 != 0 {
        return None;
    }
    if !(2..=40).contains(len) || version == 0 && *len != 20 && *len != 32 {
        return None;
    }
    Some(version)
}

// The job's input holds the arguments one after the other, and its output is what a caller of the C function sees afterwards.

struct Input<'a>(&'a [u8]);

impl<'a> Input<'a> {
    fn take(&mut self, n: usize) -> &'a [u8] {
        let (head, rest) = self.0.split_at(n.min(self.0.len()));
        self.0 = rest;
        head
    }
    fn number(&mut self, bytes: usize) -> u32 {
        self.take(bytes).iter().rev().fold(0, |n, b| n << 8 | u32::from(*b))
    }
    fn bytes(&mut self) -> &'a [u8] {
        let n = self.number(1) % 129;
        self.take(n as usize)
    }
    fn text(&mut self) -> &'a [u8] {
        let all = self.bytes();
        &all[..all.iter().position(|b| *b == 0).unwrap_or(all.len())]
    }
}

struct Output<'a>(&'a mut [u8], usize);

impl Output<'_> {
    fn write(&mut self, bytes: &[u8]) {
        self.0[self.1..self.1 + bytes.len()].copy_from_slice(bytes);
        self.1 += bytes.len();
    }
    /// An object without the zeros at its end, after its length
    fn object(&mut self, bytes: &[u8]) {
        let n = bytes.iter().rposition(|b| *b != 0).map_or(0, |last| last + 1);
        self.write(&(n as u16).to_le_bytes());
        self.write(&bytes[..n]);
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    if out.len() < 4096 {
        return -1;
    }
    let mut input = Input(input);
    let mut witver = [0u8; 128];
    for i in 0..input.number(1) as usize % 17 {
        witver[4 * i..4 * i + 4].copy_from_slice(&input.number(4).to_le_bytes());
    }
    let mut program = [0u8; 512];
    let before = input.bytes();
    program[..before.len()].copy_from_slice(before);
    let mut len = input.number(1) as usize;
    let (hrp, address) = (input.text(), input.text());

    let version = segwit_addr_decode(hrp, address, &mut program, &mut len);
    if let Some(v) = version {
        witver[..4].copy_from_slice(&u32::from(v).to_le_bytes());
    }
    let mut out = Output(out, 0);
    out.write(&u32::from(version.is_some()).to_le_bytes());
    out.object(&witver);
    out.object(&program);
    out.object(&(len as u32).to_le_bytes());
    out.1 as i32
}
