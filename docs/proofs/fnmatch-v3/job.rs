#![no_std]

const END: i32 = 0;
const UNMATCHABLE: i32 = -2;
const BRACKET: i32 = -3;
const QUESTION: i32 = -4;
const STAR: i32 = -5;
const FNM_PATHNAME: i32 = 0x1;
const FNM_NOESCAPE: i32 = 0x2;
const FNM_PERIOD: i32 = 0x4;
const FNM_LEADING_DIR: i32 = 0x8;
const FNM_CASEFOLD: i32 = 0x10;
const FNM_NOMATCH: i32 = 1;

const NAMES: &[u8] = b"alnum\0alpha\0blank\0cntrl\0digit\0graph\0lower\0print\0punct\0space\0upper\0xdigit\0";

#[inline]
fn at(buf: &[u8], i: isize) -> i32 {
    if i >= 0 && (i as usize) < buf.len() {
        buf[i as usize] as i32
    } else {
        0
    }
}

#[inline]
fn at_s(buf: &[u8], i: isize) -> i32 {
    (at(buf, i) as u8) as i8 as i32
}

#[inline]
fn ch(x: u8) -> i32 {
    x as i32
}

fn strnlen(buf: &[u8], start: isize, n: usize) -> usize {
    let mut i: usize = 0;
    while i < n && at(buf, start + i as isize) != 0 {
        i += 1;
    }
    i
}

fn wctype(s: &[u8]) -> usize {
    let mut i: usize = 1;
    let mut p: isize = 0;
    while at(NAMES, p) != 0 {
        let len = strnlen(NAMES, p, 8);
        let mut k: isize = 0;
        while at(NAMES, p + k) != 0 && at(NAMES, p + k) == at(s, k) {
            k += 1;
        }
        if at(NAMES, p + k) == 0 && at(s, k) == 0 {
            return i;
        }
        p += len as isize + 1;
        i += 1;
    }
    0
}

fn iswctype(c: i32, t: usize) -> bool {
    if c < 0 || c > 127 {
        return false;
    }
    let up = c >= 65 && c <= 90;
    let lo = c >= 97 && c <= 122;
    let dg = c >= 48 && c <= 57;
    match t {
        1 => up || lo || dg,
        2 => up || lo,
        3 => c == 32 || c == 9,
        4 => c < 32 || c == 127,
        5 => dg,
        6 => c > 32 && c < 127,
        7 => lo,
        8 => c >= 32 && c < 127,
        9 => c > 32 && c < 127 && !(up || lo || dg),
        10 => c == 32 || (c >= 9 && c <= 13),
        11 => up,
        12 => dg || (c >= 97 && c <= 102) || (c >= 65 && c <= 70),
        _ => false,
    }
}

fn towupper(c: i32) -> i32 {
    if c >= 97 && c <= 122 {
        c - 32
    } else {
        c
    }
}

fn towlower(c: i32) -> i32 {
    if c >= 65 && c <= 90 {
        c + 32
    } else {
        c
    }
}

fn casefold(k: i32) -> i32 {
    let c = towupper(k);
    if c == k {
        towlower(k)
    } else {
        c
    }
}

// returns (wc, ret)
fn mbtowc(buf: &[u8], i: isize, n: usize) -> (i32, i32) {
    if n == 0 {
        return (0, -1);
    }
    let c = at(buf, i);
    let wc = if c < 0x80 { c } else { 0xdf80 + (c - 0x80) };
    (wc, if c != 0 { 1 } else { 0 })
}

// returns (k, step)
fn str_next(buf: &[u8], s: isize, n: usize) -> (i32, usize) {
    if n == 0 {
        return (0, 0);
    }
    if at(buf, s) >= 128 {
        let (wc, k) = mbtowc(buf, s, n);
        if k < 0 {
            return (-1, 1);
        }
        return (wc, k as usize);
    }
    (at(buf, s), 1)
}

// returns (token, step)
fn pat_next(pat: &[u8], p0: isize, m: usize, flags: i32) -> (i32, usize) {
    let mut p = p0;
    let mut esc: usize = 0;
    if m == 0 || at(pat, p) == 0 {
        return (END, 0);
    }
    let mut step: usize = 1;
    let mut escaped = false;
    if at(pat, p) == ch(b'\\')
        && at(pat, p + 1) != 0
        && (flags & FNM_NOESCAPE) == 0
    {
        step = 2;
        p += 1;
        esc = 1;
        escaped = true;
    }
    if !escaped {
        if at(pat, p) == ch(b'[') {
            let mut k: usize = 1;
            if k < m {
                let c = at(pat, p + k as isize);
                if c == ch(b'^') || c == ch(b'!') {
                    k += 1;
                }
            }
            if k < m {
                if at(pat, p + k as isize) == ch(b']') {
                    k += 1;
                }
            }
            while k < m && at(pat, p + k as isize) != 0 && at(pat, p + k as isize) != ch(b']') {
                if k + 1 < m
                    && at(pat, p + k as isize + 1) != 0
                    && at(pat, p + k as isize) == ch(b'[')
                    && (at(pat, p + k as isize + 1) == ch(b':')
                        || at(pat, p + k as isize + 1) == ch(b'.')
                        || at(pat, p + k as isize + 1) == ch(b'='))
                {
                    let z = at(pat, p + k as isize + 1);
                    k += 2;
                    if k < m && at(pat, p + k as isize) != 0 {
                        k += 1;
                    }
                    while k < m
                        && at(pat, p + k as isize) != 0
                        && (at(pat, p + k as isize - 1) != z
                            || at(pat, p + k as isize) != ch(b']'))
                    {
                        k += 1;
                    }
                    if k == m || at(pat, p + k as isize) == 0 {
                        break;
                    }
                }
                k += 1;
            }
            if k == m || at(pat, p + k as isize) == 0 {
                return (ch(b'['), 1);
            }
            return (BRACKET, k + 1);
        }
        if at(pat, p) == ch(b'*') {
            return (STAR, step);
        }
        if at(pat, p) == ch(b'?') {
            return (QUESTION, step);
        }
    }
    // escaped:
    if at(pat, p) >= 128 {
        let (wc, k) = mbtowc(pat, p, m);
        if k < 0 {
            return (UNMATCHABLE, 0);
        }
        return (wc, k as usize + esc);
    }
    (at(pat, p), step)
}

fn match_bracket(pat: &[u8], start: isize, k: i32, kfold: i32) -> bool {
    let mut p = start + 1;
    let mut inv = false;
    if at(pat, p) == ch(b'^') || at(pat, p) == ch(b'!') {
        inv = true;
        p += 1;
    }
    if at(pat, p) == ch(b']') {
        if k == ch(b']') {
            return !inv;
        }
        p += 1;
    } else if at(pat, p) == ch(b'-') {
        if k == ch(b'-') {
            return !inv;
        }
        p += 1;
    }
    let mut wc: i32 = at_s(pat, p - 1);
    while at(pat, p) != ch(b']') {
        if at(pat, p) == ch(b'-') && at(pat, p + 1) != ch(b']') {
            let (wc2, l) = mbtowc(pat, p + 1, 4);
            if l < 0 {
                return false;
            }
            if wc <= wc2 {
                let d = wc2.wrapping_sub(wc) as u32;
                if (k as u32).wrapping_sub(wc as u32) <= d
                    || (kfold as u32).wrapping_sub(wc as u32) <= d
                {
                    return !inv;
                }
            }
            p += (l - 1) as isize;
            p += 1;
            continue;
        }
        if at(pat, p) == ch(b'[')
            && (at(pat, p + 1) == ch(b':')
                || at(pat, p + 1) == ch(b'.')
                || at(pat, p + 1) == ch(b'='))
        {
            let p0 = p + 2;
            let z = at(pat, p + 1);
            p += 3;
            while at(pat, p - 1) != z || at(pat, p) != ch(b']') {
                p += 1;
            }
            let len_s = p - 1 - p0;
            if z == ch(b':') && len_s >= 0 && len_s < 16 {
                let len = len_s as usize;
                let mut buf = [0u8; 16];
                for j in 0..len {
                    buf[j] = at(pat, p0 + j as isize) as u8;
                }
                buf[len] = 0;
                let t = wctype(&buf);
                if iswctype(k, t) || iswctype(kfold, t) {
                    return !inv;
                }
            }
            p += 1;
            continue;
        }
        if at(pat, p) < 128 {
            wc = at(pat, p);
        } else {
            let (w, l) = mbtowc(pat, p, 4);
            if l < 0 {
                return false;
            }
            wc = w;
            p += (l - 1) as isize;
        }
        if wc == k || wc == kfold {
            return !inv;
        }
        p += 1;
    }
    inv
}

fn fnmatch_internal(
    pb: &[u8],
    sb: &[u8],
    pat0: isize,
    m0: usize,
    str0: isize,
    n0: usize,
    flags: i32,
) -> i32 {
    let mut pat = pat0;
    let mut m = m0;
    let mut sp = str0;
    let mut n = n0;

    if (flags & FNM_PERIOD) != 0 {
        if at(sb, sp) == ch(b'.') && at(pb, pat) != ch(b'.') {
            return FNM_NOMATCH;
        }
    }
    loop {
        let (c, pinc) = pat_next(pb, pat, m, flags);
        if c == UNMATCHABLE {
            return FNM_NOMATCH;
        }
        if c == STAR {
            pat += 1;
            m = m.wrapping_sub(1);
            break;
        }
        let (k, sinc) = str_next(sb, sp, n);
        if k <= 0 {
            return if c == END { 0 } else { FNM_NOMATCH };
        }
        sp += sinc as isize;
        n = n.wrapping_sub(sinc);
        let kfold = if (flags & FNM_CASEFOLD) != 0 { casefold(k) } else { k };
        if c == BRACKET {
            if !match_bracket(pb, pat, k, kfold) {
                return FNM_NOMATCH;
            }
        } else if c != QUESTION && k != c && kfold != c {
            return FNM_NOMATCH;
        }
        pat += pinc as isize;
        m = m.wrapping_sub(pinc);
    }

    m = strnlen(pb, pat, m);
    let endpat0 = pat + m as isize;

    let mut tailcnt: usize = 0;
    let mut p = pat;
    let mut ptail = pat;
    while p < endpat0 {
        let (c, pinc) = pat_next(pb, p, (endpat0 - p) as usize, flags);
        if c == UNMATCHABLE {
            return FNM_NOMATCH;
        }
        if c == STAR {
            tailcnt = 0;
            ptail = p + 1;
        } else {
            tailcnt += 1;
        }
        p += pinc as isize;
    }

    n = strnlen(sb, sp, n);
    let endstr0 = sp + n as isize;
    if n < tailcnt {
        return FNM_NOMATCH;
    }

    let mut s = endstr0;
    while s > sp && tailcnt != 0 {
        // MB_CUR_MAX == 1 always
        s -= 1;
        tailcnt -= 1;
    }
    if tailcnt != 0 {
        return FNM_NOMATCH;
    }
    let stail = s;

    p = ptail;
    loop {
        let (c, pinc) = pat_next(pb, p, (endpat0 - p) as usize, flags);
        p += pinc as isize;
        let (k, sinc) = str_next(sb, s, (endstr0 - s) as usize);
        if k <= 0 {
            if c != END {
                return FNM_NOMATCH;
            }
            break;
        }
        s += sinc as isize;
        let kfold = if (flags & FNM_CASEFOLD) != 0 { casefold(k) } else { k };
        if c == BRACKET {
            if !match_bracket(pb, p - pinc as isize, k, kfold) {
                return FNM_NOMATCH;
            }
        } else if c != QUESTION && k != c && kfold != c {
            return FNM_NOMATCH;
        }
    }

    let endstr = stail;
    let endpat = ptail;

    while pat < endpat {
        p = pat;
        s = sp;
        let mut c: i32;
        loop {
            let (cc, pinc) = pat_next(pb, p, (endpat - p) as usize, flags);
            c = cc;
            p += pinc as isize;

            if c == STAR {
                pat = p;
                sp = s;
                break;
            }
            let (k, sinc) = str_next(sb, s, (endstr - s) as usize);
            if k == 0 {
                return FNM_NOMATCH;
            }
            let kfold = if (flags & FNM_CASEFOLD) != 0 { casefold(k) } else { k };
            if c == BRACKET {
                if !match_bracket(pb, p - pinc as isize, k, kfold) {
                    break;
                }
            } else if c != QUESTION && k != c && kfold != c {
                break;
            }
            s += sinc as isize;
        }
        if c == STAR {
            continue;
        }

        let (k, sinc) = str_next(sb, sp, (endstr - sp) as usize);
        if k > 0 {
            sp += sinc as isize;
        } else {
            sp += 1;
            while str_next(sb, sp, (endstr - sp) as usize).0 < 0 {
                sp += 1;
            }
        }
    }

    0
}

fn fnmatch(pb: &[u8], sb: &[u8], flags: i32) -> i32 {
    let mut pp: isize = 0;
    let mut sp: isize = 0;
    if (flags & FNM_PATHNAME) != 0 {
        loop {
            let mut s = sp;
            while at(sb, s) != 0 && at(sb, s) != ch(b'/') {
                s += 1;
            }
            let mut p = pp;
            let mut c: i32;
            let mut inc: usize;
            loop {
                let (cc, ii) = pat_next(pb, p, usize::MAX, flags);
                c = cc;
                inc = ii;
                if c == END || c == ch(b'/') {
                    break;
                }
                p += inc as isize;
            }
            let sc = at(sb, s);
            if c != sc && (sc == 0 || (flags & FNM_LEADING_DIR) == 0) {
                return FNM_NOMATCH;
            }
            if fnmatch_internal(pb, sb, pp, (p - pp) as usize, sp, (s - sp) as usize, flags) != 0 {
                return FNM_NOMATCH;
            }
            if c == END {
                return 0;
            }
            sp = s + 1;
            pp = p + inc as isize;
        }
    } else if (flags & FNM_LEADING_DIR) != 0 {
        let mut s = sp;
        while at(sb, s) != 0 {
            if at(sb, s) == ch(b'/') {
                if fnmatch_internal(pb, sb, pp, usize::MAX, sp, (s - sp) as usize, flags) == 0 {
                    return 0;
                }
            }
            s += 1;
        }
    }
    fnmatch_internal(pb, sb, pp, usize::MAX, sp, usize::MAX, flags)
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    let cap = out.len();
    if n < 1 || cap < 1 {
        return -1;
    }
    let mut pat = [0u8; 4097];
    let mut st = [0u8; 4097];
    let mut i: usize = 1;
    let mut k: usize = 0;
    while i < n && input[i] != 0 {
        pat[k] = input[i];
        k += 1;
        i += 1;
    }
    pat[k] = 0;
    if i == n {
        return -2;
    }
    i += 1;
    k = 0;
    while i < n {
        st[k] = input[i];
        k += 1;
        i += 1;
    }
    st[k] = 0;
    out[0] = fnmatch(&pat[..], &st[..], (input[0] & 0x1f) as i32) as u8;
    1
}