//! Inspect a local DNS message from a binary file, or run the bundled example.
use quench_dns::{answers, compress_names, parse, LIMIT};
use std::{env, fs::File, io::Read, process::ExitCode};

fn inspect() -> Result<(), String> {
    let packet = match env::args_os().nth(1) {
        Some(path) => {
            let mut buf = Vec::new();
            File::open(path)
                .and_then(|f| f.take((LIMIT + 1) as u64).read_to_end(&mut buf))
                .map_err(|e| e.to_string())?;
            buf
        }
        None => {
            let mut wire = compress_names(12, &["example.com"]).map_err(|e| format!("{e:?}"))?;
            wire[..12].copy_from_slice(&[0x12, 0x34, 0x81, 0x80, 0, 1, 0, 1, 0, 0, 0, 0]);
            wire.extend_from_slice(&[0, 1, 0, 1]);
            wire.extend_from_slice(&[0xc0, 12, 0, 1, 0, 1, 0, 0, 14, 16, 0, 4, 93, 184, 216, 34]);
            wire
        }
    };
    let message = parse(&packet).map_err(|e| format!("Cannot parse packet ({e:?})"))?;
    println!(
        "DNS id {:#06x} · {} questions · {} answers",
        message.id, message.counts[0], message.counts[1]
    );
    for rr in message.records.iter().filter(|r| r.section == 1) {
        let data = match (rr.kind, rr.data.as_slice()) {
            (1, [a, b, c, d]) => format!("{a}.{b}.{c}.{d}"),
            _ => format!("{:02x?}", rr.data),
        };
        println!(
            "{:?} · type {} · TTL {} s · {}",
            String::from_utf8_lossy(&rr.name),
            rr.kind,
            rr.ttl,
            data
        );
    }
    if let Ok(items) = answers(&packet) {
        for item in items {
            println!(
                "Answer payload · {} bytes at offset {}",
                item.data.len(),
                item.offset
            );
        }
    }
    Ok(())
}

fn main() -> ExitCode {
    match inspect() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}
