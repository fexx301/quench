//! Pure-Rust WebAssembly binary instrumentor for basic-block edge coverage + Redqueen CMP-log.
//!
//! Expands linear memory by +2 pages (128 KiB):
//! - Page 0 (`cov_base .. cov_base + 65532`): AFL-style 1-byte hit bitmap (zero host calls).
//! - Word (`cov_base + 65532`): u32 CMP-log ring cursor (0..4095).
//! - Page 1 (`cmp_base .. cmp_base + 32768`): 4096 `(u32 lhs, u32 rhs)` comparison operand pairs.
//!
//! If any unrecognized opcode appears in a function, that function is copied verbatim so the
//! output module always stays valid WebAssembly.

pub const COV_MAP_LEN: usize = 65532;
pub const CMP_CURSOR_OFF: usize = 65532;
pub const CMP_RING_CAP: usize = 4096;

pub struct Instrumented {
    pub wasm: Vec<u8>,
    pub cov_base: usize,
    pub cmp_base: usize,
    pub edges: usize,
}

fn read_u32_leb(b: &[u8], i: &mut usize) -> Option<u32> {
    let (mut val, mut shift) = (0u32, 0u32);
    for _ in 0..5 {
        let byte = *b.get(*i)?;
        *i += 1;
        val |= ((byte & 0x7F) as u32) << shift;
        if byte & 0x80 == 0 {
            return Some(val);
        }
        shift += 7;
    }
    None
}

fn skip_leb(b: &[u8], i: &mut usize, max_bytes: usize) -> Option<()> {
    for _ in 0..max_bytes {
        let byte = *b.get(*i)?;
        *i += 1;
        if byte & 0x80 == 0 {
            return Some(());
        }
    }
    None
}

fn write_u32_leb(out: &mut Vec<u8>, mut v: u32) {
    loop {
        let mut byte = (v & 0x7F) as u8;
        v >>= 7;
        if v != 0 {
            byte |= 0x80;
        }
        out.push(byte);
        if v == 0 {
            break;
        }
    }
}

fn write_i32_leb(out: &mut Vec<u8>, mut v: i32) {
    loop {
        let mut byte = (v & 0x7F) as u8;
        v >>= 7;
        let done = (v == 0 && (byte & 0x40) == 0) || (v == -1 && (byte & 0x40) != 0);
        if !done {
            byte |= 0x80;
        }
        out.push(byte);
        if done {
            break;
        }
    }
}

fn emit_cov_hit(out: &mut Vec<u8>, cov_base: usize, edge_id: usize) {
    let addr = (cov_base + (edge_id % COV_MAP_LEN)) as i32;
    out.push(0x41); // i32.const addr
    write_i32_leb(out, addr);
    out.push(0x41); // i32.const 1
    out.push(0x01);
    out.push(0x3A); // i32.store8 align=0 offset=0
    out.push(0x00);
    out.push(0x00);
}

fn emit_cmplog(out: &mut Vec<u8>, cov_base: usize, cmp_base: usize, loc_a: u32, loc_b: u32, loc_pos: u32) {
    let cursor_addr = (cov_base + CMP_CURSOR_OFF) as i32;
    // Stack has [a, b]
    out.push(0x21); write_u32_leb(out, loc_b); // local.set $b
    out.push(0x21); write_u32_leb(out, loc_a); // local.set $a
    // $pos = *(u32*)cursor_addr
    out.push(0x41); write_i32_leb(out, cursor_addr);
    out.push(0x28); out.push(0x02); out.push(0x00); // i32.load align=2 offset=0
    out.push(0x22); write_u32_leb(out, loc_pos); // local.tee $pos
    // addr = cmp_base + ($pos << 3)
    out.push(0x41); out.push(0x03); // i32.const 3
    out.push(0x74); // i32.shl
    out.push(0x41); write_i32_leb(out, cmp_base as i32);
    out.push(0x6A); // i32.add
    out.push(0x22); write_u32_leb(out, loc_pos); // local.tee $pos (now ptr)
    out.push(0x20); write_u32_leb(out, loc_a); // local.get $a
    out.push(0x36); out.push(0x02); out.push(0x00); // i32.store offset=0
    out.push(0x20); write_u32_leb(out, loc_pos); // local.get $pos
    out.push(0x20); write_u32_leb(out, loc_b); // local.get $b
    out.push(0x36); out.push(0x02); out.push(0x04); // i32.store offset=4
    // *(u32*)cursor_addr = (*(u32*)cursor_addr + 1) & 4095
    out.push(0x41); write_i32_leb(out, cursor_addr);
    out.push(0x41); write_i32_leb(out, cursor_addr);
    out.push(0x28); out.push(0x02); out.push(0x00); // i32.load
    out.push(0x41); out.push(0x01); // i32.const 1
    out.push(0x6A); // i32.add
    out.push(0x41); write_i32_leb(out, (CMP_RING_CAP - 1) as i32);
    out.push(0x71); // i32.and
    out.push(0x36); out.push(0x02); out.push(0x00); // i32.store
    // Restore [a, b] on stack
    out.push(0x20); write_u32_leb(out, loc_a);
    out.push(0x20); write_u32_leb(out, loc_b);
}

/// Parse parameter count for every type index in Type section (id = 1).
fn parse_type_param_counts(sec: &[u8]) -> Option<Vec<u32>> {
    let mut i = 0;
    let count = read_u32_leb(sec, &mut i)?;
    let mut out = Vec::with_capacity(count as usize);
    for _ in 0..count {
        if *sec.get(i)? != 0x60 {
            return None;
        }
        i += 1;
        let np = read_u32_leb(sec, &mut i)?;
        i = i.checked_add(np as usize)?;
        let nr = read_u32_leb(sec, &mut i)?;
        i = i.checked_add(nr as usize)?;
        out.push(np);
    }
    Some(out)
}

fn parse_func_types(sec: &[u8]) -> Option<Vec<u32>> {
    let mut i = 0;
    let count = read_u32_leb(sec, &mut i)?;
    let mut out = Vec::with_capacity(count as usize);
    for _ in 0..count {
        out.push(read_u32_leb(sec, &mut i)?);
    }
    Some(out)
}

/// Expand linear memory 0 by +2 pages; returns `(new_sec_bytes, old_min_pages)`.
fn expand_memory_section(sec: &[u8]) -> Option<(Vec<u8>, u32)> {
    let mut i = 0;
    let count = read_u32_leb(sec, &mut i)?;
    if count == 0 {
        return None;
    }
    let flags = *sec.get(i)?;
    i += 1;
    let min_pages = read_u32_leb(sec, &mut i)?;
    let max_pages = if flags & 0x01 != 0 {
        Some(read_u32_leb(sec, &mut i)?)
    } else {
        None
    };
    let mut out = Vec::with_capacity(sec.len() + 8);
    write_u32_leb(&mut out, count);
    out.push(flags);
    write_u32_leb(&mut out, min_pages + 2);
    if let Some(mx) = max_pages {
        write_u32_leb(&mut out, mx.saturating_add(2));
    }
    out.extend_from_slice(&sec[i..]);
    Some((out, min_pages))
}

fn instrument_body(
    body: &[u8],
    param_count: u32,
    cov_base: usize,
    cmp_base: usize,
    next_edge: &mut usize,
) -> Option<Vec<u8>> {
    let mut i = 0;
    let local_groups = read_u32_leb(body, &mut i)?;
    let mut locals: Vec<(u32, u8)> = Vec::with_capacity(local_groups as usize + 1);
    let mut total_locals = param_count;
    for _ in 0..local_groups {
        let cnt = read_u32_leb(body, &mut i)?;
        let ty = *body.get(i)?;
        i += 1;
        total_locals = total_locals.checked_add(cnt)?;
        locals.push((cnt, ty));
    }
    // Append 3 extra i32 locals for branchless CMP-log
    let loc_a = total_locals;
    let loc_b = total_locals + 1;
    let loc_pos = total_locals + 2;
    locals.push((3, 0x7F)); // 3 x i32

    let mut code = Vec::with_capacity(body.len() * 2);
    emit_cov_hit(&mut code, cov_base, *next_edge);
    *next_edge += 1;

    let mut depth: i32 = 1; // function body block
    while i < body.len() {
        let op = body[i];
        let op_start = i;
        i += 1;
        match op {
            // Control flow with blocktype
            0x02 | 0x03 | 0x04 => {
                // block | loop | if
                depth += 1;
                let bt = *body.get(i)?;
                if bt == 0x40 || (0x7B..=0x7F).contains(&bt) || bt == 0x70 || bt == 0x6F {
                    i += 1;
                } else {
                    skip_leb(body, &mut i, 5)?;
                }
                code.extend_from_slice(&body[op_start..i]);
                emit_cov_hit(&mut code, cov_base, *next_edge);
                *next_edge += 1;
            }
            0x05 => {
                // else
                code.push(op);
                emit_cov_hit(&mut code, cov_base, *next_edge);
                *next_edge += 1;
            }
            0x0B => {
                // end
                code.push(op);
                depth -= 1;
                if depth == 0 && i != body.len() {
                    return None;
                }
            }
            0x00 | 0x01 | 0x0F | 0x1A | 0x1B => code.push(op), // unreachable, nop, return, drop, select
            0x1C => {
                // select t*
                let cnt = read_u32_leb(body, &mut i)?;
                i = i.checked_add(cnt as usize)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            0x0C | 0x0D | 0x10 => {
                // br, br_if, call
                skip_leb(body, &mut i, 5)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            0x0E => {
                // br_table
                let cnt = read_u32_leb(body, &mut i)?;
                for _ in 0..=cnt {
                    skip_leb(body, &mut i, 5)?;
                }
                code.extend_from_slice(&body[op_start..i]);
            }
            0x11 => {
                // call_indirect: typeidx, tableidx
                skip_leb(body, &mut i, 5)?;
                skip_leb(body, &mut i, 5)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            // Variable & table ops with 1 u32 immediate
            0x20..=0x26 => {
                skip_leb(body, &mut i, 5)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            // Memory load/store (align, offset)
            0x28..=0x3E => {
                skip_leb(body, &mut i, 5)?;
                skip_leb(body, &mut i, 5)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            // memory.size / memory.grow (1 byte memidx)
            0x3F | 0x40 => {
                i += 1;
                code.extend_from_slice(&body[op_start..i]);
            }
            // Constants
            0x41 => {
                skip_leb(body, &mut i, 5)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            0x42 => {
                skip_leb(body, &mut i, 10)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            0x43 => {
                i = i.checked_add(4)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            0x44 => {
                i = i.checked_add(8)?;
                code.extend_from_slice(&body[op_start..i]);
            }
            // i32 binary comparisons -> inject Redqueen CMP-log!
            0x46..=0x4F => {
                emit_cmplog(&mut code, cov_base, cmp_base, loc_a, loc_b, loc_pos);
                code.push(op);
            }
            // All remaining zero-immediate numeric / sign-ext opcodes
            0x45 | 0x50..=0xC4 => code.push(op),
            // 0xFC prefix: saturating trunc (0..=7), bulk memory (8..=11), table ops (12..=17)
            0xFC => {
                let sub = read_u32_leb(body, &mut i)?;
                match sub {
                    0..=7 => {}
                    8 => {
                        skip_leb(body, &mut i, 5)?;
                        i += 1;
                    }
                    9 => {
                        skip_leb(body, &mut i, 5)?;
                    }
                    10 => {
                        i += 2; // memory.copy dst_mem, src_mem
                    }
                    11 => {
                        i += 1; // memory.fill mem
                    }
                    12 | 14 => {
                        skip_leb(body, &mut i, 5)?;
                        skip_leb(body, &mut i, 5)?;
                    }
                    13 | 15 | 16 | 17 => {
                        skip_leb(body, &mut i, 5)?;
                    }
                    _ => return None,
                }
                code.extend_from_slice(&body[op_start..i]);
            }
            _ => return None, // Unknown/SIMD/GC opcode: bail cleanly and leave function uninstrumented
        }
    }
    if depth != 0 {
        return None;
    }
    let mut out = Vec::with_capacity(code.len() + 32);
    write_u32_leb(&mut out, locals.len() as u32);
    for (cnt, ty) in locals {
        write_u32_leb(&mut out, cnt);
        out.push(ty);
    }
    out.extend_from_slice(&code);
    Some(out)
}

pub fn instrument_wasm(wasm: &[u8]) -> Option<Instrumented> {
    if wasm.len() < 8 || &wasm[0..4] != b"\x00asm" {
        return None;
    }
    let mut sections: Vec<(u8, &[u8])> = Vec::new();
    let mut i = 8;
    while i < wasm.len() {
        let id = *wasm.get(i)?;
        i += 1;
        let sz = read_u32_leb(wasm, &mut i)? as usize;
        let end = i.checked_add(sz)?;
        if end > wasm.len() {
            return None;
        }
        sections.push((id, &wasm[i..end]));
        i = end;
    }
    let type_params = sections
        .iter()
        .find(|(id, _)| *id == 1)
        .and_then(|(_, s)| parse_type_param_counts(s))?;
    let func_types = sections
        .iter()
        .find(|(id, _)| *id == 3)
        .and_then(|(_, s)| parse_func_types(s))?;
    let (_, old_pages) = sections
        .iter()
        .find(|(id, _)| *id == 5)
        .and_then(|(_, s)| expand_memory_section(s))?;

    let cov_base = (old_pages as usize) * 65536;
    let cmp_base = cov_base + 65536;
    let mut next_edge = 0usize;

    let mut out = Vec::with_capacity(wasm.len() * 2);
    out.extend_from_slice(&wasm[0..8]);
    for (id, sec) in sections {
        match id {
            5 => {
                let (new_mem, _) = expand_memory_section(sec)?;
                out.push(5);
                write_u32_leb(&mut out, new_mem.len() as u32);
                out.extend_from_slice(&new_mem);
            }
            10 => {
                // Code section
                let mut p = 0;
                let count = read_u32_leb(sec, &mut p)?;
                let mut new_code = Vec::with_capacity(sec.len() * 2);
                write_u32_leb(&mut new_code, count);
                for fidx in 0..count as usize {
                    let bsz = read_u32_leb(sec, &mut p)? as usize;
                    let bend = p.checked_add(bsz)?;
                    let body = sec.get(p..bend)?;
                    p = bend;
                    let np = func_types
                        .get(fidx)
                        .and_then(|&ti| type_params.get(ti as usize))
                        .copied()
                        .unwrap_or(0);
                    // Skip tiny harness functions (<20 bytes like in_ptr/out_ptr)
                    let rewritten = if body.len() >= 20 {
                        instrument_body(body, np, cov_base, cmp_base, &mut next_edge)
                    } else {
                        None
                    };
                    if let Some(nb) = rewritten {
                        write_u32_leb(&mut new_code, nb.len() as u32);
                        new_code.extend_from_slice(&nb);
                    } else {
                        write_u32_leb(&mut new_code, body.len() as u32);
                        new_code.extend_from_slice(body);
                    }
                }
                out.push(10);
                write_u32_leb(&mut out, new_code.len() as u32);
                out.extend_from_slice(&new_code);
            }
            _ => {
                out.push(id);
                write_u32_leb(&mut out, sec.len() as u32);
                out.extend_from_slice(sec);
            }
        }
    }
    Some(Instrumented {
        wasm: out,
        cov_base,
        cmp_base,
        edges: next_edge,
    })
}
