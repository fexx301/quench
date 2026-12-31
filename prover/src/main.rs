//! quench-prove prove C.wasm RUST.wasm --bytes N | --around HEX --cap C --from A --to B
//!                    [--seconds S] [--effort MILLIONS] [--gates N] [--examples FILE] [--out FILE]
//! quench-prove sweep C.wasm RUST.wasm --examples FILE [--width W] [--seconds S] [--each S] [--part I --parts K] [--out FILE]
//! quench-prove check C.wasm RUST.wasm PROOFS
//! quench-prove eval  C.wasm RUST.wasm --bytes N --examples FILE     (what the circuit says, one line per input)
//! quench-prove needed C.wasm RUST.wasm --library LIBRARY.wasm --examples FILE     (the operations that the tests need)
//!
//! `sweep` takes each example and lets every stretch of W bytes in it be anything, one stretch at a time.
//! An example is a line `HEX CAP`, with `-` for no bytes. A file of proofs is each proof after its length (4 bytes,
//! little endian). Every command prints one JSON object per result.

use quench_prove::needed::needed;
use quench_prove::prove::{build, check, evaluate, prove, Domain, Input, Outcome, MAX_GATES};
use quench_prove::wasm::decode;
use std::time::{Duration, Instant};

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn unhex(h: &str) -> Result<Vec<u8>, String> {
    let h = if h == "-" { "" } else { h };
    (0..h.len() / 2).map(|i| u8::from_str_radix(h.get(2 * i..2 * i + 2).unwrap_or("?"), 16).map_err(|_| "bad hex".into())).collect()
}

fn examples(path: &str) -> Result<Vec<Input>, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?;
    text.lines()
        .filter(|l| !l.trim().is_empty() && !l.starts_with('#'))
        .map(|l| {
            let mut f = l.split_whitespace();
            let (h, cap) = (f.next().unwrap_or("-"), f.next().unwrap_or("4096"));
            Ok(Input { bytes: unhex(h)?, cap: cap.parse().map_err(|_| "bad example")? })
        })
        .collect()
}

fn run(args: &[String]) -> Result<bool, String> {
    let usage = "usage: quench-prove prove|sweep|check|eval|needed C.wasm RUST.wasm ...";
    let [command, c, rust, rest @ ..] = args else { return Err(usage.into()) };
    let read = |p: &str| std::fs::read(p).map_err(|e| format!("{p}: {e}"));
    let (c, rust) = (read(c)?, read(rust)?);
    let option = |name: &str| rest.iter().position(|a| a == name).and_then(|i| rest.get(i + 1));
    let number = |name: &str, default: Option<u64>| match option(name) {
        Some(v) => v.parse().map_err(|_| format!("{name} needs a number")),
        None => default.ok_or(format!("{name} is required")),
    };
    let gates = number("--gates", Some(MAX_GATES as u64))? as usize;
    let seeds = option("--examples").map(|p| examples(p)).transpose()?.unwrap_or_default();
    match command.as_str() {
        "prove" => {
            let domain = match option("--around") {
                Some(h) => Domain::Around { base: unhex(h)?, cap: number("--cap", Some(4096))? as u32, from: number("--from", None)? as u32, to: number("--to", None)? as u32 },
                None => Domain::UpTo(number("--bytes", None)? as u32),
            };
            let limit = Duration::from_secs(number("--seconds", Some(60))?);
            let (outcome, s) = prove(&c, &rust, &domain, &seeds, limit, number("--effort", Some(u64::MAX))?.saturating_mul(1_000_000), gates)?;
            let about = format!(
                "{},\"gates\":{},\"build_ms\":{},\"solve_ms\":{},\"conflicts\":{},\"steps\":{}",
                domain.json(), s.gates, s.build_ms, s.solve_ms, s.conflicts, s.steps
            );
            match outcome {
                Outcome::Proved(proof) => {
                    if let Some(p) = option("--out") {
                        std::fs::write(p, &proof).map_err(|e| format!("{p}: {e}"))?;
                    }
                    println!("{{\"result\":\"proved\",\"lemmas\":{},\"size\":{},{about}}}", s.lemmas, proof.len());
                    Ok(true)
                }
                Outcome::Broken(i) => {
                    println!("{{{about},\"result\":\"broken\",\"hex\":\"{}\",\"cap\":{}}}", hex(&i.bytes), i.cap);
                    Ok(false)
                }
                Outcome::Stopped(why) => {
                    println!("{{\"result\":\"stopped\",\"why\":\"{why}\",{about}}}");
                    Ok(false)
                }
            }
        }
        "sweep" => {
            let (width, each) = (number("--width", Some(4))? as usize, Duration::from_secs(number("--each", Some(2))?));
            let end = Instant::now() + Duration::from_secs(number("--seconds", Some(60))?);
            let (mut proved, mut stopped, mut skipped, mut bundle) = (0, 0, 0, vec![]);
            let (part, parts) = (number("--part", Some(0))? as usize, number("--parts", Some(1))?.max(1) as usize);
            let mut done = std::collections::HashSet::new();
            for e in seeds.iter().filter(|e| !e.bytes.is_empty()) {
                for from in (0..e.bytes.len()).step_by(width) {
                    let to = (from + width).min(e.bytes.len());
                    // Examples that differ only inside the stretch ask the same question.
                    let mut rest = e.bytes.clone();
                    rest[from..to].fill(0);
                    if !done.insert((rest, from, e.cap)) {
                        continue;
                    }
                    if done.len() % parts != part {
                        continue; // another process has this one
                    }
                    if Instant::now() > end {
                        skipped += 1;
                        continue;
                    }
                    let domain = Domain::Around { base: e.bytes.clone(), cap: e.cap, from: from as u32, to: to as u32 };
                    match prove(&c, &rust, &domain, &seeds, each, u64::MAX, gates)?.0 {
                        Outcome::Proved(p) => {
                            proved += 1;
                            bundle.extend((p.len() as u32).to_le_bytes());
                            bundle.extend(p);
                        }
                        Outcome::Broken(i) => {
                            println!("{{\"result\":\"broken\",\"hex\":\"{}\",\"cap\":{},\"proved\":{proved}}}", hex(&i.bytes), i.cap);
                            return Ok(false);
                        }
                        Outcome::Stopped(_) => stopped += 1,
                    }
                }
            }
            if let Some(p) = option("--out") {
                std::fs::write(p, &bundle).map_err(|e| format!("{p}: {e}"))?;
            }
            println!("{{\"result\":\"swept\",\"width\":{width},\"proved\":{proved},\"stopped\":{stopped},\"skipped\":{skipped},\"size\":{}}}", bundle.len());
            Ok(true)
        }
        "check" => {
            let file = read(rest.first().ok_or(usage)?)?;
            let mut r = &file[..];
            let single = r.starts_with(b"QUENCHP");
            while !r.is_empty() {
                let n = if single { r.len() } else { u32::from_le_bytes(r.get(..4).ok_or("cut short")?.try_into().unwrap()) as usize };
                r = if single { r } else { &r[4..] };
                let start = Instant::now();
                let v = check(&c, &rust, r.get(..n).ok_or("cut short")?)?;
                println!("{{\"result\":\"valid\",{},\"gates\":{},\"lemmas\":{},\"ms\":{}}}", v.domain.json(), v.gates, v.lemmas, start.elapsed().as_millis());
                r = &r[n..];
            }
            Ok(true)
        }
        "eval" => {
            let domain = Domain::UpTo(number("--bytes", None)? as u32);
            let q = build(&c, &rust, &domain, &[], Duration::from_secs(60))?;
            for e in &seeds {
                let show = |r: &Option<(i32, Vec<u8>)>| match r {
                    None => "null".into(),
                    Some((rc, out)) => format!("[{rc},\"{}\"]", hex(out)),
                };
                let [a, b] = evaluate(&q, &domain, e);
                println!("[{},{}]", show(&a), show(&b));
            }
            Ok(true)
        }
        "needed" => {
            let library = decode(&read(option("--library").ok_or("--library is required")?)?)?;
            let n = needed(&decode(&c)?, &decode(&rust)?, &library, &seeds)?;
            println!("{{\"needed\":{:?},\"origins\":{:?},\"flow\":{:?},\"own\":{:?},\"tests\":{},\"steps\":{}}}", n.ops, n.origins, n.flow, n.own_view, n.tests, n.steps);
            Ok(true)
        }
        _ => Err(usage.into()),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // Programs nest deeply and are walked recursively.
    let worker = std::thread::Builder::new().stack_size(1 << 28).spawn(move || run(&args)).unwrap();
    std::process::exit(match worker.join() {
        Ok(Ok(true)) => 0,
        Ok(Ok(false)) => 1,
        Ok(Err(e)) => {
            println!("{{\"result\":\"error\",\"why\":\"{}\"}}", e.replace('"', "'"));
            2
        }
        Err(_) => 3,
    });
}
