#![no_std]

const CHUNKED_IN_CHUNK_SIZE: u8 = 0;
const CHUNKED_IN_CHUNK_EXT: u8 = 1;
const CHUNKED_IN_CHUNK_HEADER_EXPECT_LF: u8 = 2;
const CHUNKED_IN_CHUNK_DATA: u8 = 3;
const CHUNKED_IN_CHUNK_DATA_EXPECT_CR: u8 = 4;
const CHUNKED_IN_CHUNK_DATA_EXPECT_LF: u8 = 5;
const CHUNKED_IN_TRAILERS_LINE_HEAD: u8 = 6;
const CHUNKED_IN_TRAILERS_LINE_MIDDLE: u8 = 7;

const SIZE_HEX_DIGITS: u8 = (core::mem::size_of::<usize>() * 2) as u8;

#[derive(Clone, Copy, PartialEq)]
enum Flow {
    Continue,
    Complete,
    Exit,
}

struct Decoder {
    bytes_left_in_chunk: usize,
    consume_trailer: bool,
    hex_count: u8,
    state: u8,
    total_read: u64,
    total_overhead: u64,
}

fn decode_hex(ch: u8) -> i32 {
    match ch {
        b'0'..=b'9' => (ch - b'0') as i32,
        b'A'..=b'F' => (ch - b'A' + 0xa) as i32,
        b'a'..=b'f' => (ch - b'a' + 0xa) as i32,
        _ => -1,
    }
}

fn phr_decode_chunked(d: &mut Decoder, buf: &mut [u8], bufsz_io: &mut usize) -> isize {
    let bufsz = *bufsz_io;
    let mut dst: usize = 0;
    let mut src: usize = 0;
    let mut ret: isize = -2;

    d.total_read = d.total_read.wrapping_add(bufsz as u64);

    let mut done = false;
    while !done {
        let flow = step(d, buf, bufsz, &mut src, &mut dst, &mut ret);
        match flow {
            Flow::Continue => {}
            Flow::Complete => {
                ret = (bufsz - src) as isize;
                done = true;
            }
            Flow::Exit => {
                done = true;
            }
        }
    }

    if dst != src {
        buf.copy_within(src..bufsz, dst);
    }
    *bufsz_io = dst;

    if ret == -2 {
        d.total_overhead = d.total_overhead.wrapping_add((bufsz - dst) as u64);
        if d.total_overhead >= 102400
            && d.total_read.wrapping_sub(d.total_overhead) < d.total_read / 4
        {
            ret = -1;
        }
    }
    ret
}

fn step(
    d: &mut Decoder,
    buf: &mut [u8],
    bufsz: usize,
    src: &mut usize,
    dst: &mut usize,
    ret: &mut isize,
) -> Flow {
    match d.state {
        CHUNKED_IN_CHUNK_SIZE => {
            loop {
                if *src == bufsz {
                    return Flow::Exit;
                }
                let v = decode_hex(buf[*src]);
                if v == -1 {
                    if d.hex_count == 0 {
                        *ret = -1;
                        return Flow::Exit;
                    }
                    match buf[*src] {
                        b' ' | b'\t' | b';' | b'\n' | b'\r' => {}
                        _ => {
                            *ret = -1;
                            return Flow::Exit;
                        }
                    }
                    break;
                }
                if d.hex_count == SIZE_HEX_DIGITS {
                    *ret = -1;
                    return Flow::Exit;
                }
                d.bytes_left_in_chunk = d
                    .bytes_left_in_chunk
                    .wrapping_mul(16)
                    .wrapping_add(v as usize);
                d.hex_count += 1;
                *src += 1;
            }
            d.hex_count = 0;
            d.state = CHUNKED_IN_CHUNK_EXT;
            Flow::Continue
        }
        CHUNKED_IN_CHUNK_EXT => {
            loop {
                if *src == bufsz {
                    return Flow::Exit;
                }
                if buf[*src] == b'\r' {
                    break;
                } else if buf[*src] == b'\n' {
                    *ret = -1;
                    return Flow::Exit;
                }
                *src += 1;
            }
            *src += 1;
            d.state = CHUNKED_IN_CHUNK_HEADER_EXPECT_LF;
            Flow::Continue
        }
        CHUNKED_IN_CHUNK_HEADER_EXPECT_LF => {
            if *src == bufsz {
                return Flow::Exit;
            }
            if buf[*src] != b'\n' {
                *ret = -1;
                return Flow::Exit;
            }
            *src += 1;
            if d.bytes_left_in_chunk == 0 {
                if d.consume_trailer {
                    d.state = CHUNKED_IN_TRAILERS_LINE_HEAD;
                    return Flow::Continue;
                } else {
                    return Flow::Complete;
                }
            }
            d.state = CHUNKED_IN_CHUNK_DATA;
            Flow::Continue
        }
        CHUNKED_IN_CHUNK_DATA => {
            let avail = bufsz - *src;
            if avail < d.bytes_left_in_chunk {
                if *dst != *src {
                    buf.copy_within(*src..*src + avail, *dst);
                }
                *src += avail;
                *dst += avail;
                d.bytes_left_in_chunk -= avail;
                return Flow::Exit;
            }
            let n = d.bytes_left_in_chunk;
            if *dst != *src {
                buf.copy_within(*src..*src + n, *dst);
            }
            *src += n;
            *dst += n;
            d.bytes_left_in_chunk = 0;
            d.state = CHUNKED_IN_CHUNK_DATA_EXPECT_CR;
            Flow::Continue
        }
        CHUNKED_IN_CHUNK_DATA_EXPECT_CR => {
            if *src == bufsz {
                return Flow::Exit;
            }
            if buf[*src] != b'\r' {
                *ret = -1;
                return Flow::Exit;
            }
            *src += 1;
            d.state = CHUNKED_IN_CHUNK_DATA_EXPECT_LF;
            Flow::Continue
        }
        CHUNKED_IN_CHUNK_DATA_EXPECT_LF => {
            if *src == bufsz {
                return Flow::Exit;
            }
            if buf[*src] != b'\n' {
                *ret = -1;
                return Flow::Exit;
            }
            *src += 1;
            d.state = CHUNKED_IN_CHUNK_SIZE;
            Flow::Continue
        }
        CHUNKED_IN_TRAILERS_LINE_HEAD => {
            loop {
                if *src == bufsz {
                    return Flow::Exit;
                }
                if buf[*src] != b'\r' {
                    break;
                }
                *src += 1;
            }
            let c = buf[*src];
            *src += 1;
            if c == b'\n' {
                return Flow::Complete;
            }
            d.state = CHUNKED_IN_TRAILERS_LINE_MIDDLE;
            Flow::Continue
        }
        CHUNKED_IN_TRAILERS_LINE_MIDDLE => {
            loop {
                if *src == bufsz {
                    return Flow::Exit;
                }
                if buf[*src] == b'\n' {
                    break;
                }
                *src += 1;
            }
            *src += 1;
            d.state = CHUNKED_IN_TRAILERS_LINE_HEAD;
            Flow::Continue
        }
        _ => panic!("decoder is corrupt"),
    }
}

fn is_in_data(d: &Decoder) -> bool {
    d.state == CHUNKED_IN_CHUNK_DATA
}

struct Out<'a> {
    out: &'a mut [u8],
    cap: u32,
    pos: u32,
}

impl<'a> Out<'a> {
    fn put(&mut self, mut v: u32, bytes: u32) {
        let mut b = bytes;
        while b > 0 {
            if self.pos < self.cap {
                self.out[self.pos as usize] = v as u8;
            }
            self.pos = self.pos.wrapping_add(1);
            v >>= 8;
            b -= 1;
        }
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    if n < 4 {
        return -3;
    }
    let cap = out.len() as u32;
    let mut o = Out { out, cap, pos: 0 };

    let opt = input[1] as u32;
    let arg = (input[2] as u32) | ((input[3] as u32) << 8);
    let len = n - 4;
    let data = &input[4..];

    let mut buf = [0u8; 4096];
    let mut d = Decoder {
        bytes_left_in_chunk: 0,
        consume_trailer: (opt & 1) != 0,
        hex_count: 0,
        state: 0,
        total_read: 0,
        total_overhead: 0,
    };
    let mut ready: usize = 0;
    let mut pos: usize = 0;
    let step_sz: usize = (opt >> 2) as usize;
    let mut ret: isize;

    if opt & 2 != 0 {
        d.total_overhead = (arg as u64).wrapping_mul(4);
        d.total_read = (arg as u64)
            .wrapping_mul(4)
            .wrapping_add(((arg & 255) as u64).wrapping_mul(256));
    }

    loop {
        let remaining = len - pos;
        let size = if step_sz != 0 && step_sz < remaining {
            step_sz
        } else {
            remaining
        };
        buf[ready..ready + size].copy_from_slice(&data[pos..pos + size]);
        pos += size;
        let mut sz = size;
        ret = phr_decode_chunked(&mut d, &mut buf[ready..], &mut sz);
        ready += sz;
        if !(ret == -2 && pos < len) {
            break;
        }
    }

    o.put(ret as u32, 4);
    o.put(pos as u32, 2);
    o.put(ready as u32, 2);
    o.put(is_in_data(&d) as u32, 1);
    let total = ready + if ret > 0 { ret as usize } else { 0 };
    for i in 0..total {
        o.put(buf[i] as u32, 1);
    }

    if o.pos > cap {
        -2
    } else {
        o.pos as i32
    }
}