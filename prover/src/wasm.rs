//! Decodes the WebAssembly subset that Quench's two compilers emit. Anything else is an error, never a guess.

use std::collections::{BTreeMap, HashMap};

#[derive(Debug, Clone, PartialEq)]
pub enum Op {
    Block { arity_in: u32, arity_out: u32, body: Vec<Op> },
    Loop { arity_in: u32, arity_out: u32, body: Vec<Op> },
    If { arity_in: u32, arity_out: u32, then: Vec<Op>, other: Vec<Op> },
    Br(u32),
    BrIf(u32),
    BrTable(Vec<u32>),
    Return,
    Call(u32),
    CallIndirect(u32),
    Unreachable,
    Drop,
    Select,
    LocalGet(u32),
    LocalSet(u32),
    LocalTee(u32),
    GlobalGet(u32),
    GlobalSet(u32),
    Load { bytes: u32, width: u8, signed: bool, offset: u32 },
    Store { bytes: u32, offset: u32 },
    MemorySize,
    MemoryCopy,
    MemoryFill,
    Const(u64, u8),
    /// Any arithmetic without an immediate, by opcode. The eight behind 0xfc that turn a float into an integer are 0xe0 to 0xe7.
    Num(u8),
}

/// Whether a `Num` takes one operand and not two.
pub fn unary(code: u8) -> bool {
    matches!(code, 0x45 | 0x50 | 0x67..=0x69 | 0x79..=0x7b | 0x8b..=0x91 | 0x99..=0x9f | 0xa7..=0xc4 | 0xe0..=0xe7)
}

pub struct Module {
    pub types: Vec<(Vec<u8>, Vec<u8>)>, // parameter and result widths
    pub funcs: Vec<u32>,
    pub code: Vec<(Vec<u8>, Vec<Op>)>, // extra local widths, body
    pub globals: Vec<(u64, u8)>,
    pub exports: HashMap<String, u32>,
    pub table: BTreeMap<u32, u32>,
    /// Linear memory as it is before any call.
    pub memory: Vec<u8>,
}

pub type Res<T> = Result<T, String>;

struct Reader<'a> {
    b: &'a [u8],
    i: usize,
}

impl<'a> Reader<'a> {
    fn u8(&mut self) -> Res<u8> {
        let v = *self.b.get(self.i).ok_or("truncated module")?;
        self.i += 1;
        Ok(v)
    }
    fn u32(&mut self) -> Res<u32> {
        let (mut r, mut s) = (0u64, 0);
        loop {
            let c = self.u8()?;
            if s > 28 && c > 15 {
                return Err("bad integer".into());
            }
            r |= ((c & 127) as u64) << s;
            if c & 128 == 0 {
                return Ok(r as u32);
            }
            s += 7;
        }
    }
    fn signed(&mut self, max: u32) -> Res<i64> {
        let (mut r, mut s) = (0i64, 0u32);
        loop {
            let c = self.u8()?;
            r |= ((c & 127) as i64) << s;
            s += 7;
            if c & 128 == 0 {
                if s < 64 && c & 64 != 0 {
                    r |= -1i64 << s;
                }
                return Ok(r);
            }
            if s >= max + 6 {
                return Err("bad integer".into());
            }
        }
    }
    fn take(&mut self, n: usize) -> Res<&'a [u8]> {
        let end = self.i.checked_add(n).filter(|&e| e <= self.b.len()).ok_or("truncated module")?;
        let v = &self.b[self.i..end];
        self.i = end;
        Ok(v)
    }
    fn const_expr(&mut self) -> Res<i64> {
        let v = match self.u8()? {
            0x41 => self.signed(32)?,
            0x42 => self.signed(64)?,
            op => return Err(format!("unsupported constant expression {op:#x}")),
        };
        if self.u8()? != 0x0b {
            return Err("unsupported constant expression".into());
        }
        Ok(v)
    }
}

fn width(t: u8) -> Res<u8> {
    match t {
        0x7f | 0x7d => Ok(32), // a float is kept as its bits
        0x7e | 0x7c => Ok(64),
        _ => Err(format!("unsupported value type {t:#x}")),
    }
}

/// The module without its custom sections, which hold names, debug data and tool versions and never affect a run. Two
/// machines that compile one source agree on this part, while debug data can name a temporary folder.
pub fn essence(b: &[u8]) -> Res<Vec<u8>> {
    let mut out = b.get(..8).ok_or("not a WebAssembly module")?.to_vec();
    let mut r = Reader { b, i: 8 };
    while r.i < b.len() {
        let from = r.i;
        let id = r.u8()?;
        let len = r.u32()? as usize;
        r.take(len)?;
        if id != 0 {
            out.extend(&b[from..r.i]);
        }
    }
    Ok(out)
}

pub fn decode(b: &[u8]) -> Res<Module> {
    if b.len() < 8 || &b[..8] != b"\0asm\x01\0\0\0" {
        return Err("not a WebAssembly module".into());
    }
    let mut m = Module {
        types: vec![],
        funcs: vec![],
        code: vec![],
        globals: vec![],
        exports: HashMap::new(),
        table: BTreeMap::new(),
        memory: vec![],
    };
    let mut r = Reader { b, i: 8 };
    while r.i < b.len() {
        let id = r.u8()?;
        let len = r.u32()? as usize;
        let body = r.take(len)?;
        let mut s = Reader { b: body, i: 0 };
        match id {
            0 | 4 | 12 => {} // names, table size, data count: nothing the program can observe
            1 => {
                for _ in 0..s.u32()? {
                    if s.u8()? != 0x60 {
                        return Err("unsupported type".into());
                    }
                    let mut lists = [vec![], vec![]];
                    for l in lists.iter_mut() {
                        for _ in 0..s.u32()? {
                            l.push(width(s.u8()?)?);
                        }
                    }
                    let [p, q] = lists;
                    m.types.push((p, q));
                }
            }
            3 => {
                for _ in 0..s.u32()? {
                    m.funcs.push(s.u32()?);
                }
            }
            5 => {
                if s.u32()? != 1 {
                    return Err("expected one memory".into());
                }
                s.u8()?;
                let pages = s.u32()? as usize;
                if pages > 64 {
                    return Err("memory over 4 MiB".into());
                }
                m.memory = vec![0; pages * 65536];
            }
            6 => {
                for _ in 0..s.u32()? {
                    let w = width(s.u8()?)?;
                    s.u8()?;
                    let v = s.const_expr()? as u64;
                    m.globals.push((if w == 32 { v & 0xffff_ffff } else { v }, w));
                }
            }
            7 => {
                for _ in 0..s.u32()? {
                    let n = s.u32()? as usize;
                    let name = String::from_utf8_lossy(s.take(n)?).into_owned();
                    let kind = s.u8()?;
                    let index = s.u32()?;
                    if kind == 0 {
                        m.exports.insert(name, index);
                    }
                }
            }
            9 => {
                for _ in 0..s.u32()? {
                    if s.u32()? != 0 {
                        return Err("unsupported table segment".into());
                    }
                    let at = s.const_expr()? as u32;
                    for k in 0..s.u32()? {
                        let f = s.u32()?;
                        m.table.insert(at.wrapping_add(k), f);
                    }
                }
            }
            10 => {
                for _ in 0..s.u32()? {
                    let n = s.u32()? as usize;
                    let mut f = Reader { b: s.take(n)?, i: 0 };
                    let mut locals = vec![];
                    for _ in 0..f.u32()? {
                        let count = f.u32()? as usize;
                        let w = width(f.u8()?)?;
                        if locals.len() + count > 50_000 {
                            return Err("too many locals".into());
                        }
                        locals.extend(std::iter::repeat_n(w, count));
                    }
                    let (body, _) = ops(&mut f, &m.types, 0)?;
                    m.code.push((locals, body));
                }
            }
            11 => {
                for _ in 0..s.u32()? {
                    if s.u32()? != 0 {
                        return Err("unsupported data segment".into());
                    }
                    let at = s.const_expr()? as u32 as usize;
                    let n = s.u32()? as usize;
                    let d = s.take(n)?;
                    let end = at.checked_add(n).filter(|&e| e <= m.memory.len()).ok_or("data outside memory")?;
                    m.memory[at..end].copy_from_slice(d);
                }
            }
            2 => return Err("imports are not allowed".into()),
            _ => return Err(format!("unsupported section {id}")),
        }
    }
    if m.code.len() != m.funcs.len() || m.funcs.iter().any(|&t| t as usize >= m.types.len()) {
        return Err("function table does not match code".into());
    }
    Ok(m)
}

fn block_type(r: &mut Reader, types: &[(Vec<u8>, Vec<u8>)]) -> Res<(u32, u32)> {
    match r.b.get(r.i) {
        Some(0x40) => {
            r.i += 1;
            Ok((0, 0))
        }
        Some(0x7c..=0x7f) => {
            r.i += 1;
            Ok((0, 1))
        }
        _ => {
            let t = r.signed(33)?;
            let (p, q) = types.get(t as usize).ok_or("bad block type")?;
            Ok((p.len() as u32, q.len() as u32))
        }
    }
}

/// Instructions up to the matching `end` or `else`; the flag says it stopped at `else`.
fn ops(r: &mut Reader, types: &[(Vec<u8>, Vec<u8>)], depth: u32) -> Res<(Vec<Op>, bool)> {
    if depth > 400 {
        return Err("blocks nested too deeply".into());
    }
    let mut out = vec![];
    loop {
        let op = r.u8()?;
        out.push(match op {
            0x0b => return Ok((out, false)),
            0x05 => return Ok((out, true)),
            0x00 => Op::Unreachable,
            0x01 => continue,
            0x02 | 0x03 => {
                let (arity_in, arity_out) = block_type(r, types)?;
                let (body, _) = ops(r, types, depth + 1)?;
                if op == 2 { Op::Block { arity_in, arity_out, body } } else { Op::Loop { arity_in, arity_out, body } }
            }
            0x04 => {
                let (arity_in, arity_out) = block_type(r, types)?;
                let (then, has_else) = ops(r, types, depth + 1)?;
                let other = if has_else { ops(r, types, depth + 1)?.0 } else { vec![] };
                Op::If { arity_in, arity_out, then, other }
            }
            0x0c => Op::Br(r.u32()?),
            0x0d => Op::BrIf(r.u32()?),
            0x0e => {
                let n = r.u32()?;
                if n > 10_000 {
                    return Err("branch table too large".into());
                }
                Op::BrTable((0..=n).map(|_| r.u32()).collect::<Res<_>>()?)
            }
            0x0f => Op::Return,
            0x10 => Op::Call(r.u32()?),
            0x11 => {
                let t = r.u32()?;
                r.u32()?;
                Op::CallIndirect(t)
            }
            0x1a => Op::Drop,
            0x1b => Op::Select,
            0x1c => {
                for _ in 0..r.u32()? {
                    r.u8()?;
                }
                Op::Select
            }
            0x20 => Op::LocalGet(r.u32()?),
            0x21 => Op::LocalSet(r.u32()?),
            0x22 => Op::LocalTee(r.u32()?),
            0x23 => Op::GlobalGet(r.u32()?),
            0x24 => Op::GlobalSet(r.u32()?),
            0x28..=0x3e => {
                r.u32()?;
                let offset = r.u32()?;
                let load = |bytes, width, signed| Op::Load { bytes, width, signed, offset };
                match op {
                    0x28 | 0x2a => load(4, 32, false),
                    0x29 | 0x2b => load(8, 64, false),
                    0x2c => load(1, 32, true),
                    0x2d => load(1, 32, false),
                    0x2e => load(2, 32, true),
                    0x2f => load(2, 32, false),
                    0x30 => load(1, 64, true),
                    0x31 => load(1, 64, false),
                    0x32 => load(2, 64, true),
                    0x33 => load(2, 64, false),
                    0x34 => load(4, 64, true),
                    0x35 => load(4, 64, false),
                    0x36 | 0x38 | 0x3e => Op::Store { bytes: 4, offset },
                    0x37 | 0x39 => Op::Store { bytes: 8, offset },
                    0x3a | 0x3c => Op::Store { bytes: 1, offset },
                    0x3b | 0x3d => Op::Store { bytes: 2, offset },
                    _ => return Err(format!("unsupported memory instruction {op:#x}")),
                }
            }
            0x3f => {
                r.u8()?;
                Op::MemorySize
            }
            0x41 => Op::Const(r.signed(32)? as u32 as u64, 32),
            0x42 => Op::Const(r.signed(64)? as u64, 64),
            0x43 => Op::Const(u32::from_le_bytes(r.take(4)?.try_into().unwrap()) as u64, 32),
            0x44 => Op::Const(u64::from_le_bytes(r.take(8)?.try_into().unwrap()), 64),
            0x45..=0xc4 => Op::Num(op),
            0xfc => match r.u32()? {
                n @ 0..=7 => Op::Num(0xe0 + n as u8),
                10 => {
                    r.take(2)?;
                    Op::MemoryCopy
                }
                11 => {
                    r.take(1)?;
                    Op::MemoryFill
                }
                n => return Err(format!("unsupported instruction 0xfc {n}")),
            },
            _ => return Err(format!("unsupported instruction {op:#x}")),
        });
    }
}
