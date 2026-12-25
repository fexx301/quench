#![no_std]

struct Handle {
    id: u16,
    flags: u16,
    counts: [u16; 4],
    sections: [usize; 4],
    sect: i32,
    rrnum: i32,
    msg_ptr: usize,
}

struct Rr {
    name: [u8; 1025],
    rr_type: u16,
    rr_class: u16,
    ttl: u32,
    rdlength: u16,
    rdata: usize,
}

impl Rr {
    fn new() -> Rr {
        Rr {
            name: [0u8; 1025],
            rr_type: 0,
            rr_class: 0,
            ttl: 0,
            rdlength: 0,
            rdata: 0,
        }
    }
}

fn get16(m: &[u8], p: usize) -> u16 {
    ((m[p] as u16) << 8) | (m[p + 1] as u16)
}

fn get32(m: &[u8], p: usize) -> u32 {
    ((m[p] as u32) << 24)
        | ((m[p + 1] as u32) << 16)
        | ((m[p + 2] as u32) << 8)
        | (m[p + 3] as u32)
}

fn put16(v: u16, out: &mut [u8], pos: usize) {
    out[pos] = (v >> 8) as u8;
    out[pos + 1] = v as u8;
}

fn put32(v: u32, out: &mut [u8], pos: usize) {
    out[pos] = (v >> 24) as u8;
    out[pos + 1] = (v >> 16) as u8;
    out[pos + 2] = (v >> 8) as u8;
    out[pos + 3] = v as u8;
}

fn dn_skipname(m: &[u8], s: usize) -> i64 {
    let end = m.len();
    let mut p = s;
    while p < end {
        let b = m[p];
        if b == 0 {
            return (p - s + 1) as i64;
        } else if b >= 192 {
            if p + 1 < end {
                return (p - s + 2) as i64;
            } else {
                break;
            }
        } else {
            let bl = b as usize;
            if end - p < bl + 1 {
                break;
            } else {
                p += bl + 1;
            }
        }
    }
    -1
}

fn skiprr(m: &[u8], ptr: usize, section: i32, count: i32) -> i64 {
    let eom = m.len();
    let mut p = ptr;
    for _ in 0..count {
        let r = dn_skipname(m, p);
        if r < 0 {
            return -1;
        }
        if r + 4 > (eom as i64 - p as i64) {
            return -1;
        }
        p += r as usize + 4;
        if section != 0 {
            if 6 > (eom as i64 - p as i64) {
                return -1;
            }
            p += 4;
            let r2 = get16(m, p) as usize;
            p += 2;
            if r2 as i64 > (eom as i64 - p as i64) {
                return -1;
            }
            p += r2;
        }
    }
    (p as i64) - (ptr as i64)
}

fn init_parse(m: &[u8]) -> Option<Handle> {
    if m.len() < 12 {
        return None;
    }
    let mut p: usize = 0;
    let id = get16(m, p);
    p += 2;
    let flags = get16(m, p);
    p += 2;
    let mut counts = [0u16; 4];
    for i in 0..4 {
        counts[i] = get16(m, p);
        p += 2;
    }
    let mut sections = [0usize; 4];
    for i in 0..4 {
        if counts[i] != 0 {
            sections[i] = p;
            let r = skiprr(m, p, i as i32, counts[i] as i32);
            if r < 0 {
                return None;
            }
            p += r as usize;
        } else {
            sections[i] = 0;
        }
    }
    if p != m.len() {
        return None;
    }
    Some(Handle {
        id,
        flags,
        counts,
        sections,
        sect: 4,
        rrnum: -1,
        msg_ptr: 0,
    })
}

fn dn_expand(m: &[u8], src: usize, dest: &mut [u8], space: i32) -> i64 {
    let end = m.len();
    let mut p = src;
    let mut dp: usize = 0;
    let dbegin: usize = 0;
    let mut len: i64 = -1;
    if p == end || space <= 0 {
        return -1;
    }
    let dend: usize = if space > 254 { 254 } else { space as usize };

    let mut i: usize = 0;
    while i < end {
        if (m[p] & 0xc0) != 0 {
            if p + 1 == end {
                return -1;
            }
            let j = (((m[p] & 0x3f) as usize) << 8) | (m[p + 1] as usize);
            if len < 0 {
                len = (p + 2 - src) as i64;
            }
            if j >= end {
                return -1;
            }
            p = j;
        } else if m[p] != 0 {
            if dp != dbegin {
                dest[dp] = b'.';
                dp += 1;
            }
            let j = m[p] as usize;
            p += 1;
            if (j as i64) >= (end as i64 - p as i64)
                || (j as i64) >= (dend as i64 - dp as i64)
            {
                return -1;
            }
            for _ in 0..j {
                dest[dp] = m[p];
                dp += 1;
                p += 1;
            }
        } else {
            dest[dp] = 0;
            if len < 0 {
                len = (p + 1 - src) as i64;
            }
            return len;
        }
        i += 2;
    }
    -1
}

fn ns_parserr(m: &[u8], h: &mut Handle, section: i32, mut rrnum: i32, rr: &mut Rr) -> i32 {
    if section < 0 || section >= 4 {
        return -1;
    }
    let su = section as usize;
    if section != h.sect {
        h.sect = section;
        h.rrnum = 0;
        h.msg_ptr = h.sections[su];
    }
    if rrnum == -1 {
        rrnum = h.rrnum;
    }
    if rrnum < 0 || rrnum >= h.counts[su] as i32 {
        return -1;
    }
    if rrnum < h.rrnum {
        h.rrnum = 0;
        h.msg_ptr = h.sections[su];
    }
    if rrnum > h.rrnum {
        let r = skiprr(m, h.msg_ptr, section, rrnum - h.rrnum);
        if r < 0 {
            return -1;
        }
        h.msg_ptr += r as usize;
        h.rrnum = rrnum;
    }
    let r = dn_expand(m, h.msg_ptr, &mut rr.name, 1025);
    if r < 0 {
        return -1;
    }
    h.msg_ptr += r as usize;

    let eom = m.len() as i64;
    if 4 > eom - h.msg_ptr as i64 {
        return -1;
    }
    rr.rr_type = get16(m, h.msg_ptr);
    h.msg_ptr += 2;
    rr.rr_class = get16(m, h.msg_ptr);
    h.msg_ptr += 2;
    if section != 0 {
        if 6 > eom - h.msg_ptr as i64 {
            return -1;
        }
        rr.ttl = get32(m, h.msg_ptr);
        h.msg_ptr += 4;
        rr.rdlength = get16(m, h.msg_ptr);
        h.msg_ptr += 2;
        if rr.rdlength as i64 > eom - h.msg_ptr as i64 {
            return -1;
        }
        rr.rdata = h.msg_ptr;
        h.msg_ptr += rr.rdlength as usize;
    } else {
        rr.ttl = 0;
        rr.rdlength = 0;
        rr.rdata = 0;
    }
    h.rrnum += 1;
    if h.rrnum > h.counts[su] as i32 {
        h.sect = section + 1;
        if h.sect == 4 {
            h.rrnum = -1;
            h.msg_ptr = 0;
        } else {
            h.rrnum = 0;
        }
    }
    0
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let cap = out.len();
    let mut h = match init_parse(input) {
        Some(h) => h,
        None => return -1,
    };
    if cap < 12 {
        return -2;
    }
    let mut pos: usize = 0;
    put16(h.id, out, pos);
    pos += 2;
    put16(h.flags, out, pos);
    pos += 2;
    for s in 0..4 {
        put16(h.counts[s], out, pos);
        pos += 2;
    }
    let mut rr = Rr::new();
    for s in 0..4usize {
        let cnt = h.counts[s] as i32;
        for i in 0..cnt {
            if ns_parserr(input, &mut h, s as i32, i, &mut rr) < 0 {
                return -3 - (s as i32);
            }
            let nlen = rr
                .name
                .iter()
                .position(|&b| b == 0)
                .unwrap_or(rr.name.len());
            let need = 1 + 2 + nlen + 2 + 2 + 4 + 2 + (rr.rdlength as usize);
            if need > cap - pos {
                return -2;
            }
            out[pos] = s as u8;
            pos += 1;
            put16(nlen as u16, out, pos);
            pos += 2;
            for k in 0..nlen {
                out[pos] = rr.name[k];
                pos += 1;
            }
            put16(rr.rr_type, out, pos);
            pos += 2;
            put16(rr.rr_class, out, pos);
            pos += 2;
            put32(rr.ttl, out, pos);
            pos += 4;
            put16(rr.rdlength, out, pos);
            pos += 2;
            for k in 0..(rr.rdlength as usize) {
                out[pos] = input[rr.rdata + k];
                pos += 1;
            }
        }
    }
    pos as i32
}