
// Quench entry point, see harness.c for the format.
struct Out<'a> {
    buf: &'a mut [u8],
    pos: usize,
}

impl Out<'_> {
    fn put(&mut self, v: u32, bytes: usize) {
        for b in &v.to_le_bytes()[..bytes] {
            if let Some(slot) = self.buf.get_mut(self.pos) {
                *slot = *b;
            }
            self.pos += 1;
        }
    }

    fn span(&mut self, base: &[u8], s: Option<&[u8]>) {
        let start = s.map_or(0, |s| s.as_ptr() as usize - base.as_ptr() as usize + 1);
        self.put(start as u32, 2);
        self.put(s.map_or(0, <[u8]>::len) as u32, 2);
    }
}

fn code(r: Result<usize, Error>) -> i32 {
    match r {
        Ok(n) => n as i32,
        Err(Error::Invalid) => -1,
        Err(Error::Partial) => -2,
    }
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let [mode, opt, lo, hi, data @ ..] = input else { return -3 };
    let cap = out.len();
    let mut out = Out { buf: out, pos: 0 };
    let arg = u32::from(*lo) | u32::from(*hi) << 8;
    if mode & 3 == 3 {
        let mut d = ChunkedDecoder::new(opt & 1 != 0);
        if opt & 2 != 0 {
            d.total_overhead = u64::from(arg * 4);
            d.total_read = u64::from(arg * 4 + (arg & 255) * 256);
        }
        let mut buf = [0u8; 4096];
        let (mut ready, mut pos) = (0, 0);
        let step = usize::from(opt >> 2);
        let ret = loop {
            let left = data.len() - pos;
            let size = if step != 0 { step.min(left) } else { left };
            let chunk = &mut buf[ready..ready + size];
            chunk.copy_from_slice(&data[pos..pos + size]);
            pos += size;
            let (len, ret) = d.decode(chunk);
            ready += len;
            if ret != Err(Error::Partial) || pos == data.len() {
                break ret;
            }
        };
        out.put(code(ret) as u32, 4);
        out.put(pos as u32, 2);
        out.put(ready as u32, 2);
        out.put(d.is_in_data().into(), 1);
        for b in &buf[..ready + ret.unwrap_or(0)] {
            out.put(u32::from(*b), 1);
        }
    } else {
        let mut slots = [Header::EMPTY; 16];
        let slots = &mut slots[..usize::from(opt % 17)];
        let last = arg as usize % (data.len() + 1);
        let mut count = 0;
        let (ret, minor, status, a, b) = match mode & 3 {
            0 => {
                let mut r = Request::new(&mut *slots);
                let ret = r.parse(data, last);
                count = r.headers().len();
                (ret, r.minor_version, None, r.method, r.path)
            }
            1 => {
                let mut r = Response::new(&mut *slots);
                let ret = r.parse(data, last);
                count = r.headers().len();
                (ret, r.minor_version, r.status, r.reason, None)
            }
            _ => (parse_headers(data, slots, &mut count, last), None, None, None, None),
        };
        out.put(code(ret) as u32, 4);
        out.put(minor.map_or(u32::MAX, u32::from), 1);
        out.put(status.map_or(0, u32::from), 2);
        out.span(data, a);
        out.span(data, b);
        out.put(count as u32, 1);
        for h in &slots[..count] {
            out.span(data, h.name);
            out.span(data, Some(h.value));
        }
    }
    if out.pos > cap { -2 } else { out.pos as i32 }
}
