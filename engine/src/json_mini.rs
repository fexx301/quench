//! Minimal JSON config parser & hex helpers (zero external crate dependencies).

pub struct Config {
    pub libwasmtime: String,
    pub c_wasm: String,
    pub r_wasm: String,
    pub budget_ms: u64,
    pub seed: u64,
    pub threads: usize,
    pub corpus: Vec<(Vec<u8>, u32)>,
    pub tokens: Vec<Vec<u8>>,
}

pub fn decode_hex(s: &str) -> Vec<u8> {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len() / 2);
    let mut i = 0;
    while i + 1 < bytes.len() {
        let hi = hex_nibble(bytes[i]);
        let lo = hex_nibble(bytes[i + 1]);
        if let (Some(h), Some(l)) = (hi, lo) {
            out.push((h << 4) | l);
        }
        i += 2;
    }
    out
}

pub fn encode_hex(b: &[u8]) -> String {
    const LUT: &[u8; 16] = b"0123456789abcdef";
    let mut s = String::with_capacity(b.len() * 2);
    for &x in b {
        s.push(LUT[(x >> 4) as usize] as char);
        s.push(LUT[(x & 0xF) as usize] as char);
    }
    s
}

fn hex_nibble(c: u8) -> Option<u8> {
    match c {
        b'0'..=b'9' => Some(c - b'0'),
        b'a'..=b'f' => Some(c - b'a' + 10),
        b'A'..=b'F' => Some(c - b'A' + 10),
        _ => None,
    }
}

struct Parser<'a> {
    s: &'a [u8],
    i: usize,
}

impl<'a> Parser<'a> {
    fn skip_ws(&mut self) {
        while self.i < self.s.len() && self.s[self.i].is_ascii_whitespace() {
            self.i += 1;
        }
    }
    fn expect(&mut self, b: u8) -> Result<(), String> {
        self.skip_ws();
        if self.s.get(self.i) == Some(&b) {
            self.i += 1;
            Ok(())
        } else {
            Err(format!("expected '{}' at {}", b as char, self.i))
        }
    }
    fn parse_str(&mut self) -> Result<String, String> {
        self.expect(b'"')?;
        let mut out = String::new();
        while self.i < self.s.len() {
            let c = self.s[self.i];
            self.i += 1;
            if c == b'"' {
                return Ok(out);
            }
            if c == b'\\' && self.i < self.s.len() {
                let esc = self.s[self.i];
                self.i += 1;
                out.push(match esc {
                    b'n' => '\n',
                    b'r' => '\r',
                    b't' => '\t',
                    other => other as char,
                });
            } else {
                out.push(c as char);
            }
        }
        Err("unterminated string".into())
    }
    fn parse_u64(&mut self) -> Result<u64, String> {
        self.skip_ws();
        let start = self.i;
        while self.i < self.s.len() && self.s[self.i].is_ascii_digit() {
            self.i += 1;
        }
        std::str::from_utf8(&self.s[start..self.i])
            .ok()
            .and_then(|t| t.parse::<u64>().ok())
            .ok_or_else(|| format!("expected integer at {start}"))
    }
    fn parse_tokens(&mut self) -> Result<Vec<Vec<u8>>, String> {
        self.expect(b'[')?;
        let mut out = Vec::new();
        self.skip_ws();
        while self.s.get(self.i) != Some(&b']') {
            out.push(decode_hex(&self.parse_str()?));
            self.skip_ws();
            if self.s.get(self.i) == Some(&b',') {
                self.i += 1;
            }
            self.skip_ws();
        }
        self.expect(b']')?;
        Ok(out)
    }
    fn parse_corpus(&mut self) -> Result<Vec<(Vec<u8>, u32)>, String> {
        self.expect(b'[')?;
        let mut out = Vec::new();
        self.skip_ws();
        while self.s.get(self.i) != Some(&b']') {
            self.expect(b'[')?;
            let data = decode_hex(&self.parse_str()?);
            self.expect(b',')?;
            let cap = self.parse_u64()? as u32;
            self.expect(b']')?;
            out.push((data, cap));
            self.skip_ws();
            if self.s.get(self.i) == Some(&b',') {
                self.i += 1;
            }
            self.skip_ws();
        }
        self.expect(b']')?;
        Ok(out)
    }
    fn skip_val(&mut self) -> Result<(), String> {
        self.skip_ws();
        match self.s.get(self.i) {
            Some(b'"') => {
                self.parse_str()?;
            }
            Some(b'[') => {
                self.i += 1;
                self.skip_ws();
                while self.s.get(self.i) != Some(&b']') {
                    self.skip_val()?;
                    self.skip_ws();
                    if self.s.get(self.i) == Some(&b',') {
                        self.i += 1;
                    }
                    self.skip_ws();
                }
                self.expect(b']')?;
            }
            Some(b'{') => {
                self.i += 1;
                self.skip_ws();
                while self.s.get(self.i) != Some(&b'}') {
                    self.parse_str()?;
                    self.expect(b':')?;
                    self.skip_val()?;
                    self.skip_ws();
                    if self.s.get(self.i) == Some(&b',') {
                        self.i += 1;
                    }
                    self.skip_ws();
                }
                self.expect(b'}')?;
            }
            _ => {
                while self.i < self.s.len()
                    && !matches!(self.s[self.i], b',' | b'}' | b']' | b' ' | b'\n' | b'\r' | b'\t')
                {
                    self.i += 1;
                }
            }
        }
        Ok(())
    }
}

pub fn parse_config(src: &str) -> Result<Config, String> {
    let mut p = Parser {
        s: src.as_bytes(),
        i: 0,
    };
    let mut cfg = Config {
        libwasmtime: String::new(),
        c_wasm: String::new(),
        r_wasm: String::new(),
        budget_ms: 5000,
        seed: 0,
        threads: 1,
        corpus: Vec::new(),
        tokens: Vec::new(),
    };
    p.expect(b'{')?;
    p.skip_ws();
    while p.s.get(p.i) != Some(&b'}') {
        let key = p.parse_str()?;
        p.expect(b':')?;
        match key.as_str() {
            "libwasmtime" => cfg.libwasmtime = p.parse_str()?,
            "c_wasm" => cfg.c_wasm = p.parse_str()?,
            "r_wasm" => cfg.r_wasm = p.parse_str()?,
            "budget_ms" => cfg.budget_ms = p.parse_u64()?,
            "seed" => cfg.seed = p.parse_u64()?,
            "threads" => cfg.threads = (p.parse_u64()? as usize).max(1),
            "corpus" => cfg.corpus = p.parse_corpus()?,
            "tokens" => cfg.tokens = p.parse_tokens()?,
            _ => p.skip_val()?,
        }
        p.skip_ws();
        if p.s.get(p.i) == Some(&b',') {
            p.i += 1;
        }
        p.skip_ws();
    }
    Ok(cfg)
}
