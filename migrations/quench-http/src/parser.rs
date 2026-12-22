// Every function in picohttpparser.c. Quench checks this file byte for byte against the C.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    /// More input is needed (-2 in C).
    Partial,
    /// The input can never become valid (-1 in C).
    Invalid,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Header<'b> {
    /// `None` marks a continuation line of the previous header.
    pub name: Option<&'b [u8]>,
    /// Trailing spaces and tabs are removed.
    pub value: &'b [u8],
}

impl Header<'_> {
    pub const EMPTY: Self = Header { name: None, value: b"" };
}

/// Fields keep whatever was parsed before an error, as the C out-parameters do.
/// `H` lets another layout (the C ABI) receive headers without a copy.
#[derive(Debug)]
pub struct Request<'h, 'b, H = Header<'b>> {
    pub method: Option<&'b [u8]>,
    pub path: Option<&'b [u8]>,
    pub minor_version: Option<u8>,
    slots: &'h mut [H],
    count: usize,
}

impl<'h, 'b, H: From<Header<'b>>> Request<'h, 'b, H> {
    /// `slots` bounds how many headers are accepted.
    pub fn new(slots: &'h mut [H]) -> Self {
        Request { method: None, path: None, minor_version: None, slots, count: 0 }
    }

    pub fn headers(&self) -> &[H] {
        &self.slots[..self.count]
    }

    /// Returns the bytes consumed. When retrying after `Partial`, pass the previous length as
    /// `last_len` so a slow sender cannot force a full parse for every byte. Otherwise pass 0.
    pub fn parse(&mut self, buf: &'b [u8], last_len: usize) -> Result<usize, Error> {
        (self.method, self.path, self.minor_version, self.count) = (None, None, None, 0);
        let mut c = Cursor::new(buf, last_len)?;
        c.newline()?; // some clients add CRLF after POST content
        let method = c.token(b' ')?;
        self.method = Some(method);
        c.spaces()?;
        let path = c.target()?;
        self.path = Some(path);
        c.spaces()?;
        if method.is_empty() || path.is_empty() {
            return Err(Error::Invalid);
        }
        self.minor_version = Some(c.version()?);
        if !c.newline()? {
            return Err(Error::Invalid);
        }
        c.headers(self.slots, &mut self.count)
    }
}

/// Fields keep whatever was parsed before an error, as the C out-parameters do.
#[derive(Debug)]
pub struct Response<'h, 'b, H = Header<'b>> {
    pub minor_version: Option<u8>,
    pub status: Option<u16>,
    pub reason: Option<&'b [u8]>,
    slots: &'h mut [H],
    count: usize,
}

impl<'h, 'b, H: From<Header<'b>>> Response<'h, 'b, H> {
    /// `slots` bounds how many headers are accepted.
    pub fn new(slots: &'h mut [H]) -> Self {
        Response { minor_version: None, status: None, reason: None, slots, count: 0 }
    }

    pub fn headers(&self) -> &[H] {
        &self.slots[..self.count]
    }

    /// See [`Request::parse`] for `last_len`.
    pub fn parse(&mut self, buf: &'b [u8], last_len: usize) -> Result<usize, Error> {
        (self.minor_version, self.status, self.reason, self.count) = (None, None, None, 0);
        let mut c = Cursor::new(buf, last_len)?;
        self.minor_version = Some(c.version()?);
        if c.peek()? != b' ' {
            return Err(Error::Invalid);
        }
        c.spaces()?;
        if c.rest().len() < 4 {
            return Err(Error::Partial);
        }
        let mut status = 0;
        for (scale, digits) in [(100, b'1'..=b'5'), (10, b'0'..=b'9'), (1, b'0'..=b'9')] {
            let b = c.peek()?;
            if !digits.contains(&b) {
                return Err(Error::Invalid);
            }
            status += scale * u16::from(b - b'0');
            self.status = Some(status);
            c.pos += 1;
        }
        let line = c.line()?;
        self.reason = Some(line);
        let spaces = line.iter().position(|&b| b != b' ').unwrap_or(line.len());
        if spaces == 0 && !line.is_empty() {
            return Err(Error::Invalid); // garbage after the status code
        }
        self.reason = Some(&line[spaces..]);
        c.headers(self.slots, &mut self.count)
    }
}

/// Parses a header block on its own, such as chunked trailers. Returns the bytes consumed and sets
/// `count` even on error. See [`Request::parse`] for `last_len`.
pub fn parse_headers<'b, H: From<Header<'b>>>(
    buf: &'b [u8],
    slots: &mut [H],
    count: &mut usize,
    last_len: usize,
) -> Result<usize, Error> {
    *count = 0;
    Cursor::new(buf, last_len)?.headers(slots, count)
}

struct Cursor<'b> {
    buf: &'b [u8],
    pos: usize,
}

impl<'b> Cursor<'b> {
    /// With `last_len`, first require a blank line near the new data (a cheap slowloris defence).
    fn new(buf: &'b [u8], last_len: usize) -> Result<Self, Error> {
        if last_len != 0 {
            let mut c = Cursor { buf, pos: last_len.saturating_sub(3) };
            let mut newlines = 0;
            while newlines < 2 {
                if c.newline()? {
                    newlines += 1;
                } else {
                    c.pos += 1;
                    newlines = 0;
                }
            }
        }
        Ok(Cursor { buf, pos: 0 })
    }

    fn peek(&self) -> Result<u8, Error> {
        self.buf.get(self.pos).copied().ok_or(Error::Partial)
    }

    fn rest(&self) -> &'b [u8] {
        &self.buf[self.pos..]
    }

    /// Consumes LF or CRLF if present. CR followed by anything else is an error.
    fn newline(&mut self) -> Result<bool, Error> {
        let b = self.peek()?;
        if b == b'\r' {
            self.pos += 1;
            if self.peek()? != b'\n' {
                return Err(Error::Invalid);
            }
        } else if b != b'\n' {
            return Ok(false);
        }
        self.pos += 1;
        Ok(true)
    }

    /// Steps over the current byte and any spaces after it.
    fn spaces(&mut self) -> Result<(), Error> {
        self.pos += 1;
        while self.peek()? == b' ' {
            self.pos += 1;
        }
        Ok(())
    }

    /// Reads up to `end`, which must not be a token character.
    fn token(&mut self, end: u8) -> Result<&'b [u8], Error> {
        self.until(end, |b| !TOKEN[usize::from(b)])
    }

    fn target(&mut self) -> Result<&'b [u8], Error> {
        self.until(b' ', |b| b <= b' ' || b == 0x7f)
    }

    fn until(&mut self, end: u8, stop: impl Fn(u8) -> bool) -> Result<&'b [u8], Error> {
        let rest = self.rest();
        let n = rest.iter().position(|&b| stop(b)).ok_or(Error::Partial)?;
        if rest[n] != end {
            return Err(Error::Invalid);
        }
        self.pos += n;
        Ok(&rest[..n])
    }

    fn version(&mut self) -> Result<u8, Error> {
        let rest = self.rest();
        if rest.len() < 9 {
            return Err(Error::Partial);
        }
        if !rest.starts_with(b"HTTP/1.") || !rest[7].is_ascii_digit() {
            return Err(Error::Invalid);
        }
        self.pos += 8;
        Ok(rest[7] - b'0')
    }

    /// Reads to the end of the line. Tabs and bytes above 0x7f are allowed, other controls are not.
    fn line(&mut self) -> Result<&'b [u8], Error> {
        let rest = self.rest();
        let stop = |b: u8| (b < b' ' && b != b'\t') || b == 0x7f;
        // Values dominate real requests. Testing 16 bytes without an early exit lets this vectorise.
        let mut skip = 0;
        for block in rest.chunks_exact(16) {
            if block.iter().fold(false, |hit, &b| hit | stop(b)) {
                break;
            }
            skip += 16;
        }
        let n = skip + rest[skip..].iter().position(|&b| stop(b)).ok_or(Error::Partial)?;
        self.pos += n;
        if !self.newline()? {
            return Err(Error::Invalid);
        }
        Ok(&rest[..n])
    }

    fn headers<H: From<Header<'b>>>(&mut self, slots: &mut [H], count: &mut usize) -> Result<usize, Error> {
        while !self.newline()? {
            let slot = slots.get_mut(*count).ok_or(Error::Invalid)?;
            let name = if *count != 0 && matches!(self.peek()?, b' ' | b'\t') {
                None
            } else {
                // A space before the colon is an error, see mfsa2006-33.
                let name = self.token(b':')?;
                if name.is_empty() {
                    return Err(Error::Invalid);
                }
                self.pos += 1;
                while matches!(self.peek()?, b' ' | b'\t') {
                    self.pos += 1;
                }
                Some(name)
            };
            let line = self.line()?;
            let len = line.iter().rposition(|b| !matches!(b, b' ' | b'\t')).map_or(0, |i| i + 1);
            *slot = Header { name, value: &line[..len] }.into();
            *count += 1;
        }
        Ok(self.pos)
    }
}

static TOKEN: [bool; 256] = {
    let mut map = [false; 256];
    let mut b = 0;
    while b < 256 {
        map[b] = matches!(b as u8, b'!' | b'#'..=b'\'' | b'*' | b'+' | b'-' | b'.' | b'0'..=b'9'
            | b'A'..=b'Z' | b'^'..=b'z' | b'|' | b'~');
        b += 1;
    }
    map
};

/// Streaming decoder for chunked transfer encoding. The layout matches `struct phr_chunked_decoder`.
#[repr(C)]
#[derive(Clone, Debug, Default)]
pub struct ChunkedDecoder {
    left: usize,
    consume_trailer: u8,
    hex_count: u8,
    state: u8,
    total_read: u64,
    total_overhead: u64,
}

const SIZE: u8 = 0;
const EXTENSION: u8 = 1;
const HEADER_LF: u8 = 2;
const DATA: u8 = 3;
const DATA_CR: u8 = 4;
const DATA_LF: u8 = 5;
const TRAILER_START: u8 = 6;
const TRAILER_LINE: u8 = 7;

impl ChunkedDecoder {
    /// With `consume_trailer`, trailing headers are discarded. Otherwise they are left in the buffer.
    pub fn new(consume_trailer: bool) -> Self {
        ChunkedDecoder { consume_trailer: consume_trailer.into(), ..Self::default() }
    }

    /// Whether the decoder stopped in the middle of chunk data.
    pub fn is_in_data(&self) -> bool {
        self.state == DATA
    }

    /// Decodes newly received bytes in place. Returns the decoded length at the front of `buf`, with
    /// `Ok(n)` once the body ends, where the `n` bytes after the decoded data were not part of it.
    /// On `Partial`, call again with only the next bytes.
    pub fn decode(&mut self, buf: &mut [u8]) -> (usize, Result<usize, Error>) {
        self.total_read += buf.len() as u64;
        let (mut src, mut dst) = (0, 0);
        let mut end = self.run(buf, &mut src, &mut dst);
        buf.copy_within(src.., dst);
        // Reject a sender whose framing is at least 100 KB and over 75% of the traffic.
        if end == Err(Error::Partial) {
            self.total_overhead += (buf.len() - dst) as u64;
            if self.total_overhead >= 102_400 && self.total_read - self.total_overhead < self.total_read / 4 {
                end = Err(Error::Invalid);
            }
        }
        (dst, end.map(|()| buf.len() - src))
    }

    fn run(&mut self, buf: &mut [u8], src: &mut usize, dst: &mut usize) -> Result<(), Error> {
        loop {
            if self.state == DATA {
                let n = self.left.min(buf.len() - *src);
                if src != dst {
                    buf.copy_within(*src..*src + n, *dst);
                }
                *src += n;
                *dst += n;
                self.left -= n;
                if self.left != 0 {
                    return Err(Error::Partial);
                }
                self.state = DATA_CR;
            }
            let b = *buf.get(*src).ok_or(Error::Partial)?;
            match self.state {
                SIZE => {
                    if let Some(digit) = (b as char).to_digit(16) {
                        if usize::from(self.hex_count) == size_of::<usize>() * 2 {
                            return Err(Error::Invalid);
                        }
                        self.left = self.left << 4 | digit as usize;
                        self.hex_count += 1;
                    } else if self.hex_count != 0 && matches!(b, b' ' | b'\t' | b';' | b'\n' | b'\r') {
                        self.hex_count = 0;
                        self.state = EXTENSION;
                        continue; // the extension state examines this byte
                    } else {
                        return Err(Error::Invalid);
                    }
                }
                EXTENSION => match b {
                    b'\r' => self.state = HEADER_LF,
                    b'\n' => return Err(Error::Invalid),
                    _ => {}
                },
                HEADER_LF | DATA_LF if b != b'\n' => return Err(Error::Invalid),
                HEADER_LF if self.left != 0 => self.state = DATA,
                HEADER_LF if self.consume_trailer != 0 => self.state = TRAILER_START,
                HEADER_LF => {
                    *src += 1;
                    return Ok(());
                }
                DATA_CR if b != b'\r' => return Err(Error::Invalid),
                DATA_CR => self.state = DATA_LF,
                DATA_LF => self.state = SIZE,
                TRAILER_START if b == b'\n' => {
                    *src += 1;
                    return Ok(());
                }
                TRAILER_START if b != b'\r' => self.state = TRAILER_LINE,
                TRAILER_LINE if b == b'\n' => self.state = TRAILER_START,
                TRAILER_START | TRAILER_LINE => {}
                _ => panic!("decoder is corrupt"),
            }
            *src += 1;
        }
    }
}
