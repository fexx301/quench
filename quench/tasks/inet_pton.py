"""Real-world C: musl libc's inet_pton (MIT), IPv4 and IPv6 text to bytes.
The C is musl v1.2.5 src/network/inet_pton.c, vendored verbatim in third_party/musl and derived
mechanically; the shims stand in for the libc headers. Input: a flag byte (bit 0 set = IPv6), then
the address text. Output: the 4 or 16 address bytes.
Traps for translators: no leading zeros in IPv4 octets; '::' expansion via memmove; an embedded IPv4
tail is only allowed in the last 32 bits; a lone leading ':' is refused."""
from .vendored import derive

NAME = "inet_pton"

SHIMS = r"""
#define AF_INET 2
#define AF_INET6 10
#define EAFNOSUPPORT 97
#define isdigit(a) (((unsigned)(a)-'0') < 10)
static int errno;
#define memmove(d, s, n) __builtin_memmove(d, s, n)
"""

C = SHIMS + derive("musl/inet_pton.c", "32a7094a7dc9eea10d067f5fcafbcf2651b86c459ff89cd3cd3f7b7f16e58bbe",
                   replace=(("int inet_pton(", "static int inet_pton("),)) + r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    char s[64];
    unsigned char a[16];
    if (n < 1 || n > 63 || cap < 16) return -1;
    int af = (in[0] & 1) ? AF_INET6 : AF_INET;
    for (uint32_t i = 1; i < n; i++) s[i - 1] = (char)in[i];
    s[n - 1] = 0;
    if (inet_pton(af, s, a) <= 0) return -2;
    uint32_t len = af == AF_INET ? 4 : 16;
    for (uint32_t i = 0; i < len; i++) out[i] = a[i];
    return (int32_t)len;
}
"""

RUST_REFERENCE = r"""
#![no_std]
fn hexval(c: u8) -> i32 {
    let c = c as u32;
    if c.wrapping_sub(48) < 10 { return (c - 48) as i32; }
    let c = c | 32;
    if c.wrapping_sub(97) < 6 { return (c - 97 + 10) as i32; }
    -1
}

fn pton4(s: &[u8], mut k: usize, a: &mut [u8]) -> i32 {
    for i in 0..4 {
        let (mut v, mut j) = (0i32, 0usize);
        while j < 3 && s[k + j].is_ascii_digit() { v = 10 * v + (s[k + j] - b'0') as i32; j += 1; }
        if j == 0 || (j > 1 && s[k] == b'0') || v > 255 { return 0; }
        a[i] = v as u8;
        if s[k + j] == 0 && i == 3 { return 1; }
        if s[k + j] != b'.' { return 0; }
        k += j + 1;
    }
    0
}

fn pton6(s: &[u8], a: &mut [u8]) -> i32 {
    let mut ip = [0u16; 8];
    let mut k = 0usize;
    let mut brk: i32 = -1;
    let mut need_v4 = false;
    if s[0] == b':' { k = 1; if s[1] != b':' { return 0; } }
    let mut i: i32 = 0;
    loop {
        if s[k] == b':' && brk < 0 {
            brk = i;
            ip[(i & 7) as usize] = 0;
            k += 1;
            if s[k] == 0 { break; }
            if i == 7 { return 0; }
            i += 1;
            continue;
        }
        let (mut v, mut j) = (0i32, 0usize);
        while j < 4 { let d = hexval(s[k + j]); if d < 0 { break; } v = 16 * v + d; j += 1; }
        if j == 0 { return 0; }
        ip[(i & 7) as usize] = v as u16;
        if s[k + j] == 0 && (brk >= 0 || i == 7) { break; }
        if i == 7 { return 0; }
        if s[k + j] != b':' {
            if s[k + j] != b'.' || (i < 6 && brk < 0) { return 0; }
            need_v4 = true;
            i += 1;
            ip[(i & 7) as usize] = 0;
            break;
        }
        k += j + 1;
        i += 1;
    }
    let i = i as usize;
    if brk >= 0 {
        let b = brk as usize;
        ip.copy_within(b..i + 1, b + 7 - i);
        for j in 0..7 - i { ip[b + j] = 0; }
    }
    for j in 0..8 { a[2 * j] = (ip[j] >> 8) as u8; a[2 * j + 1] = ip[j] as u8; }
    if need_v4 && pton4(s, k, &mut a[12..]) <= 0 { return 0; }
    1
}

pub fn target(input: &[u8], out: &mut [u8]) -> i32 {
    let n = input.len();
    if n < 1 || n > 63 || out.len() < 16 { return -1; }
    let mut s = [0u8; 64];
    s[..n - 1].copy_from_slice(&input[1..]);
    let mut a = [0u8; 16];
    let (r, len) = if input[0] & 1 != 0 { (pton6(&s, &mut a), 16) } else { (pton4(&s, 0, &mut a), 4) };
    if r <= 0 { return -2; }
    out[..len].copy_from_slice(&a[..len]);
    len as i32
}
"""

# Leading zeros look harmless ("010.1.1.1"), but musl refuses them: they read as octal elsewhere.
RUST_NAIVE = RUST_REFERENCE.replace("if j == 0 || (j > 1 && s[k] == b'0') || v > 255 { return 0; }",
                                    "if j == 0 || v > 255 { return 0; }")


def params(rng):
    return {}


V4 = ["0.0.0.0", "1.2.3.4", "192.168.0.1", "255.255.255.255", "256.1.1.1", "01.2.3.4", "1.2.3", "1.2.3.4.5",
      "1..2.3", "1.2.3.04", "0.0.0.00", "999.1.1.1", ".1.2.3", "1.2.3.4.", "10.0.0.255", "1.2.3.4x"]
V6 = ["::", "::1", "1::", "fe80::1", "1:2:3:4:5:6:7:8", "::ffff:1.2.3.4", "1:2:3:4:5:6:1.2.3.4", ":::", "1:::2",
      "12345::", "1:2:3:4:5:6:7:8:9", "::1.2.3.4", "1::2::3", "1:2:3:4:5:6:7::", "::2:3:4:5:6:7:8", "abcd:EF01::",
      "1:2:3:4:5::1.2.3.4", ":1::", "1:", "1:2:3:4:5:6:7:1.2.3.4", "g::1", "::01.2.3.4", "2001:db8::ff00:42:8329"]
ALPHA = b"0123456789abcdefABCDEF:.x"


def inputs(rng, p):
    out = []
    for _ in range(8):
        s = bytearray(rng.choice(V4 + V6).encode())
        for _ in range(rng.choice([0, 0, 0, 1, 2])):
            k, op = rng.randrange(len(s) + 1), rng.randrange(3)
            if op == 1 or not s:
                s.insert(k, rng.choice(ALPHA))
            elif op == 0:
                s[min(k, len(s) - 1)] = rng.choice(ALPHA)
            else:
                del s[min(k, len(s) - 1)]
        if rng.random() < 0.05:
            s = bytearray(rng.randrange(256) for _ in range(rng.randint(0, 70)))
        flag = (b":" in s) ^ (rng.random() < 0.1)
        out.append((bytes([flag | rng.randrange(256) & 0xFE]) + bytes(s), rng.choice([16, 16, 16, 64, 64, 0, 15])))
    return out
