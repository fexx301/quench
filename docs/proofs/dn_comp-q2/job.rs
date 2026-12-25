#![no_std]

fn getoffs(offs: &mut [usize; 128], out: &[u8], dn: usize) -> usize {
    // base is the start of `out`, so offsets are absolute indices into `out`
    let mut s = dn;
    let mut i = 0usize;
    loop {
        while out[s] & 0xc0 != 0 {
            if out[s] & 0xc0 != 0xc0 {
                return 0;
            }
            s = (((out[s] & 0x3f) as usize) << 8) | (out[s + 1] as usize);
        }
        if out[s] == 0 {
            return i;
        }
        if s >= 0x4000 {
            return 0;
        }
        offs[i] = s;
        i += 1;
        s += out[s] as usize + 1;
    }
}

fn getlens(lens: &mut [u8; 127], s: &[u8], l: usize) -> usize {
    let mut i = 0usize;
    let mut j = 0usize;
    let mut k = 0usize;
    loop {
        while j < l && s[j] != b'.' {
            j += 1;
        }
        let len = j - k;
        if len == 0 || len > 63 {
            return 0;
        }
        lens[i] = len as u8;
        i += 1;
        if j == l {
            return i;
        }
        j += 1;
        k = j;
    }
}

fn match_dn(
    out: &[u8],
    dn: usize,
    src: &[u8],
    end0: usize,
    lens: &[u8],
    nlen0: usize,
) -> (i32, i32) {
    let mut offs = [0usize; 128];
    let mut noff = getoffs(&mut offs, out, dn);
    let mut offset: i32 = 0;
    let mut m: i32 = 0;
    if noff == 0 {
        return (0, offset);
    }
    let mut nlen = nlen0;
    let mut end = end0;
    loop {
        nlen -= 1;
        let l = lens[nlen] as usize;
        noff -= 1;
        let o = offs[noff];
        end -= l;
        if l != out[o] as usize || src[end..end + l] != out[o + 1..o + 1 + l] {
            return (m, offset);
        }
        offset = o as i32;
        m += l as i32;
        if nlen != 0 {
            m += 1;
        }
        if nlen == 0 || noff == 0 {
            return (m, offset);
        }
        end -= 1;
    }
}

fn dn_comp(
    src: &[u8],
    out: &mut [u8],
    dst: usize,
    space: i32,
    dnptrs: &mut [Option<usize>; 6],
) -> i32 {
    let mut l = src.len();
    if l > 0 && src[l - 1] == b'.' {
        l -= 1;
    }
    if l > 253 || space <= 0 {
        return -1;
    }
    if l == 0 {
        out[dst] = 0;
        return 1;
    }
    let end = l;
    let mut lens = [0u8; 127];
    let n = getlens(&mut lens, src, l);
    if n == 0 {
        return -1;
    }

    let li = l as i32;
    let mut bestlen: i32 = 0;
    let mut bestoff: i32 = 0;

    if dnptrs[0].is_some() {
        let mut p = 1usize;
        while p < 6 {
            let dn = match dnptrs[p] {
                Some(d) => d,
                None => break,
            };
            let (m, offset) = match_dn(&*out, dn, src, end, &lens[..], n);
            if m > bestlen {
                bestlen = m;
                bestoff = offset;
                if m == li {
                    break;
                }
            }
            p += 1;
        }
    }

    let bl = bestlen as usize;
    let term = if bl >= 1 && bl < l { 1 } else { 0 };
    let need = (l - bl) + 2 + term;
    if (space as usize) < need {
        return -1;
    }

    out[dst + 1..dst + 1 + (l - bl)].copy_from_slice(&src[..l - bl]);

    let mut i = 0usize;
    let mut j = 0usize;
    while i < l - bl {
        out[dst + i] = lens[j];
        i += lens[j] as usize + 1;
        j += 1;
    }

    if bestlen != 0 {
        out[dst + i] = (0xc0 | (bestoff >> 8)) as u8;
        i += 1;
        out[dst + i] = bestoff as u8;
        i += 1;
    } else {
        out[dst + i] = 0;
        i += 1;
    }

    if i > 2 {
        let mut p = 0usize;
        while p < 6 && dnptrs[p].is_some() {
            p += 1;
        }
        if p + 1 < 6 {
            dnptrs[p] = Some(dst);
            dnptrs[p + 1] = None;
        }
    }

    i as i32
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len() as u32;
    let cap = out.len() as u32;
    let mut name = [0u8; 256];
    let mut dnptrs: [Option<usize>; 6] = [None; 6];

    if n < 1 {
        return -1;
    }
    let h = (input[0] & 15) as u32;
    let mut pos = h;
    let mut i: u32 = 1;
    if cap < h {
        return -2;
    }
    for k in 0..h {
        out[k as usize] = 0;
    }
    dnptrs[0] = Some(0);
    dnptrs[1] = None;

    let mut idx: i32 = 0;
    while i < n && idx < 8 {
        let mut k: usize = 0;
        while i < n && input[i as usize] != 0 && k < 255 {
            name[k] = input[i as usize];
            k += 1;
            i += 1;
        }
        name[k] = 0;
        while i < n && input[i as usize] != 0 {
            i += 1;
        }
        i += 1;

        let space = cap.wrapping_sub(pos) as i32;
        let r = dn_comp(&name[..k], out, pos as usize, space, &mut dnptrs);
        if r < 0 {
            return -3 - idx;
        }
        pos = pos.wrapping_add(r as u32);
        idx += 1;
    }
    pos as i32
}