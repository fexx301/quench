#![no_std]
#![forbid(unsafe_code)]
//! A bounded, offline DNS codec. No socket or resolver access.
//! The parser keeps DNS names and record data as bytes.
extern crate alloc;
use alloc::{vec, vec::Vec};

#[rustfmt::skip]
mod dn_comp;
#[rustfmt::skip]
mod dns_parse;
#[rustfmt::skip]
mod ns_parse;

/// The input and serialized output ceiling used by Quench jobs.
pub const LIMIT: usize = 4096;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    Limit,
    InvalidMessage,
    InvalidRecord(u8),
    InvalidName(usize),
}

#[derive(Debug, PartialEq, Eq)]
pub struct Message {
    pub id: u16,
    pub flags: u16,
    pub counts: [u16; 4],
    pub records: Vec<Record>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Record {
    /// 0 question, 1 answer, 2 authority, 3 additional.
    pub section: u8,
    pub name: Vec<u8>,
    pub kind: u16,
    pub class: u16,
    pub ttl: u32,
    /// Raw data. Compression pointers inside it refer to the original packet.
    pub data: Vec<u8>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Answer<'a> {
    /// musl's compact callback exposes only the low byte of the type.
    pub type_low: u8,
    pub offset: u16,
    pub data: &'a [u8],
}

fn run(input: &[u8], target: fn(&[u8], &mut [u8]) -> i32) -> Result<Vec<u8>, Error> {
    if input.len() > LIMIT {
        return Err(Error::Limit);
    }
    let mut output = vec![0; LIMIT];
    match target(input, &mut output) {
        -1 => Err(Error::InvalidMessage),
        -2 => Err(Error::Limit),
        code @ -6..=-3 => Err(Error::InvalidRecord((-3 - code) as u8)),
        n if n >= 0 && n as usize <= LIMIT => {
            output.truncate(n as usize);
            Ok(output)
        }
        _ => Err(Error::InvalidMessage),
    }
}

fn take<'a>(bytes: &mut &'a [u8], len: usize) -> Result<&'a [u8], Error> {
    let (head, rest) = bytes.split_at_checked(len).ok_or(Error::InvalidMessage)?;
    *bytes = rest;
    Ok(head)
}

fn word(bytes: &mut &[u8]) -> Result<u16, Error> {
    let pair = take(bytes, 2)?;
    Ok(u16::from_be_bytes([pair[0], pair[1]]))
}

/// Parse a single DNS message without a TCP length prefix.
pub fn parse(packet: &[u8]) -> Result<Message, Error> {
    let output = run(packet, ns_parse::target)?;
    let mut bytes = output.as_slice();
    let id = word(&mut bytes)?;
    let flags = word(&mut bytes)?;
    let mut counts = [0; 4];
    let mut records = Vec::new();
    for count in &mut counts {
        *count = word(&mut bytes)?;
    }
    for (section, count) in counts.iter().enumerate() {
        for _ in 0..*count {
            if take(&mut bytes, 1)?[0] != section as u8 {
                return Err(Error::InvalidMessage);
            }
            let name_len = word(&mut bytes)?;
            let name = take(&mut bytes, name_len as usize)?.to_vec();
            let kind = word(&mut bytes)?;
            let class = word(&mut bytes)?;
            let ttl = (u32::from(word(&mut bytes)?) << 16) | u32::from(word(&mut bytes)?);
            let len = word(&mut bytes)?;
            let data = take(&mut bytes, len as usize)?.to_vec();
            records.push(Record {
                section: section as u8,
                name,
                kind,
                class,
                ttl,
                data,
            });
        }
    }
    if !bytes.is_empty() {
        return Err(Error::InvalidMessage);
    }
    Ok(Message {
        id,
        flags,
        counts,
        records,
    })
}

/// Extract answer payloads using the smaller musl callback parser.
/// A nonzero response code produces an empty list. Use parse for full metadata.
pub fn answers(packet: &[u8]) -> Result<Vec<Answer<'_>>, Error> {
    let output = run(packet, dns_parse::target)?;
    let mut bytes = output.as_slice();
    let mut results = Vec::new();
    while !bytes.is_empty() {
        let type_low = take(&mut bytes, 1)?[0];
        let offset = word(&mut bytes)?;
        let len = word(&mut bytes)? as usize;
        let start = usize::from(offset);
        let data = packet
            .get(start..start + len)
            .ok_or(Error::InvalidMessage)?;
        if take(&mut bytes, len)? != data {
            return Err(Error::InvalidMessage);
        }
        results.push(Answer {
            type_low,
            offset,
            data,
        });
    }
    Ok(results)
}

/// Compress up to eight dot-separated names with a shared suffix table.
/// Offsets include the requested zero-filled prefix (0 through 15 bytes).
pub fn compress_names(prefix: u8, names: &[&str]) -> Result<Vec<u8>, Error> {
    if prefix > 15 || names.len() > 8 {
        return Err(Error::Limit);
    }
    let mut input = vec![prefix];
    for (i, name) in names.iter().enumerate() {
        if name.len() > 255 || name.as_bytes().contains(&0) {
            return Err(Error::InvalidName(i));
        }
        input.extend_from_slice(name.as_bytes());
        input.push(0);
    }
    let mut out = vec![0; LIMIT];
    match dn_comp::target(&input, &mut out) {
        n if n >= 0 => {
            out.truncate(n as usize);
            Ok(out)
        }
        code @ -10..=-3 => Err(Error::InvalidName((-3 - code) as usize)),
        _ => Err(Error::Limit),
    }
}

#[cfg(test)]
mod tests;
