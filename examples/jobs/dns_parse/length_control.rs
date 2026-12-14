#![no_std]

// Mirrors __dns_parse + collect_rr. Returns 0 on success, -1 on parse error,
// -2 on output overflow (the C `st.overflow` case).
fn run(input: &[u8], rlen: i32, out: &mut [u8], cap: u32, pos: &mut u32) -> i32 {
    if rlen < 12 {
        return -1;
    }
    if input[3] & 15 != 0 {
        return 0;
    }

    let rl = rlen as i64;
    let mut p: i64 = 12;
    let mut qd: i32 = (input[4] as i32) * 256 + (input[5] as i32);
    let mut an: i32 = (input[6] as i32) * 256 + (input[7] as i32);

    while qd != 0 {
        qd -= 1;
        // *p - 1U < 127  <=>  byte in 1..=127
        while p < rl && {
            let b = input[p as usize];
            b >= 1 && b <= 127
        } {
            p += 1;
        }
        if p > rl - 6 {
            return -1;
        }
        p += 5 + (input[p as usize] != 0) as i64;
    }

    while an != 0 {
        an -= 1;
        while p < rl && {
            let b = input[p as usize];
            b >= 1 && b <= 127
        } {
            p += 1;
        }
        if p > rl - 12 {
            return -1;
        }
        p += 1 + (input[p as usize] != 0) as i64;

        let len: i32 =
            (input[(p + 8) as usize] as i32) * 256 + (input[(p + 9) as usize] as i32);
        if (len as i64) + 10 > rl - p {
            return -1;
        }

        // collect_rr(ctx, p[1], p+10, len, r, rlen)
        let len_u = len as u32;
        let need: u32 = 5u32 + len_u;
        if need > cap - *pos {
            return -2;
        }
        let off: u32 = (p + 10) as u32;
        let rr_byte = input[(p + 1) as usize];

        let mut w = *pos as usize;
        out[w] = rr_byte;
        w += 1;
        out[w] = (off >> 8) as u8;
        w += 1;
        out[w] = off as u8;
        w += 1;
        out[w] = (len_u >> 8) as u8;
        w += 1;
        out[w] = len_u as u8;
        w += 1;
        let src = (p + 10) as usize;
        for i in 0..(len as usize) {
            out[w] = input[src + i];
            w += 1;
        }
        *pos = w as u32;

        p += 10 + len as i64;
    }

    0
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let cap = out.len() as u32;
    let rlen = input.len() as u32 as i32;
    let mut pos: u32 = 0;
    let r = run(input, rlen, out, cap, &mut pos);
    if r == -2 {
        return -2;
    }
    if r < 0 {
        return -1;
    }
    (pos as i32) + 1
}
