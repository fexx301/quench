"""Build the dns_parse customer job: job.c and examples.txt.

job.c is musl v1.2.5's __dns_parse (src/network/dns_parse.c, DNS response answer-section parser,
vendored unmodified in quench/tasks/third_party/musl and derived mechanically) plus our harness:
a callback that serialises each visited answer record (1-byte type low byte, 2-byte big-endian
rdata offset in the packet, 2-byte big-endian rdata length, then rdata bytes) and the target entry
point. The harness is part of the specification.

Entry point: passes the raw input buffer as a DNS packet to __dns_parse. Returns the number of
bytes written on success, -1 if __dns_parse rejects the packet, or -2 if the output buffer is too
small (which makes the callback return -1).

Every hand-worked example's expected output was worked out from musl's exact code (including its
boundary checks p > r+rlen-6 / p > r+rlen-12, RCODE short-circuit, and p[1] type byte); this script
compiles job.c and exits 1 if the C disagrees with any.

  python examples/jobs/dns_parse/make.py
"""
import random
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from quench import build, sandbox  # noqa: E402
from quench.tasks.vendored import derive  # noqa: E402

HERE = Path(__file__).resolve().parent
BODY = derive("musl/dns_parse.c", "96f686c4f906d1a69d660797c35d1f2e80089c417c15ed655b0401ec33c10c31")

HARNESS = r"""
struct dns_out {
    uint8_t *out;
    uint32_t pos;
    uint32_t cap;
    int overflow;
};

static int collect_rr(void *ctx, int rr, const void *data, int len, const void *packet, int plen)
{
    struct dns_out *s = ctx;
    const uint8_t *d = data, *pkt = packet;
    (void)plen;
    uint32_t need = 5u + (uint32_t)len;
    if (need > s->cap - s->pos) {
        s->overflow = 1;
        return -1;
    }
    uint32_t off = (uint32_t)(d - pkt);
    s->out[s->pos++] = (uint8_t)rr;
    s->out[s->pos++] = (uint8_t)(off >> 8);
    s->out[s->pos++] = (uint8_t)off;
    s->out[s->pos++] = (uint8_t)((uint32_t)len >> 8);
    s->out[s->pos++] = (uint8_t)len;
    for (int i = 0; i < len; i++) s->out[s->pos++] = d[i];
    return 0;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
{
    struct dns_out st = { out, 0, cap, 0 };
    int r = __dns_parse(in, (int)n, collect_rr, &st);
    if (st.overflow) return -2;
    if (r < 0) return -1;
    return (int32_t)st.pos;
}
"""


def hdr(txid: int, flags: int, qd: int, an: int, ns: int = 0, ar: int = 0) -> bytes:
    return struct.pack(">HHHHHH", txid, flags, qd, an, ns, ar)


def qname(*labels: bytes) -> bytes:
    return b"".join(bytes([len(x)]) + x for x in labels) + b"\0"


def question(name: bytes, qtype: int = 1, qclass: int = 1) -> bytes:
    return name + struct.pack(">HH", qtype, qclass)


def answer(name: bytes, rtype: int, rdata: bytes, rclass: int = 1, ttl: int = 300) -> bytes:
    return name + struct.pack(">HHIH", rtype, rclass, ttl, len(rdata)) + rdata


def rec(rr: int, off: int, rdata: bytes) -> bytes:
    return struct.pack(">BHH", rr & 0xFF, off, len(rdata)) + rdata


# Build hand-worked packets and their expected outputs.
_Q_EX = question(qname(b"example", b"com"), 1, 1)  # 13 + 4 = 17 bytes
_A1 = hdr(0x1234, 0x8180, 1, 1) + _Q_EX + answer(b"\xc0\x0c", 1, b"\x5d\xb8\xd8\x22")
# header(12) + _Q_EX(17) = 29; ptr(2) + rr_hdr(10) = 12 -> rdata at 41

_AAAA = hdr(0x0001, 0x8180, 1, 1) + _Q_EX + answer(
    b"\xc0\x0c", 28, bytes.fromhex("26062800022000010248189325c81946")
)

_CNAME_RDATA = qname(b"cdn", b"example", b"com")
_MULTI = (
    hdr(0xABCD, 0x8180, 1, 3, ns=1)
    + _Q_EX
    + answer(b"\xc0\x0c", 5, _CNAME_RDATA)          # starts at 29; rdata at 41 (len 17); ends at 58
    + answer(b"\xc0\x29", 1, b"\x01\x02\x03\x04")   # starts at 58; rdata at 70 (len 4); ends at 74
    + answer(b"\xc0\x29", 1, b"\x05\x06\x07\x08")   # starts at 74; rdata at 86 (len 4); ends at 90
    + b"\xde\xad\xbe\xef"                            # trailing authority bytes ignored after ancount
)

# Uncompressed answer name: header(12) + name "\x01a\x00"(3) + rr_hdr(10) + rdata(4) = 29; rdata at 25
_UNCOMP_A = hdr(0x2222, 0x8180, 0, 1) + answer(qname(b"a"), 1, b"\x0a\x00\x00\x01")

# Uncompressed answer name with 0-byte rdata: p stops at '\0' (offset 14).
# If rlen == 25 (12+3+10), r+rlen-12 = r+13 < r+14 -> musl returns -1!
# With 1 trailing byte (rlen == 26), r+rlen-12 = r+14 >= r+14 -> succeeds with len 0 at off 25.
_UNCOMP_EMPTY_EXACT = hdr(0x3333, 0x8180, 0, 1) + answer(qname(b"a"), 16, b"")
_UNCOMP_EMPTY_PAD1 = _UNCOMP_EMPTY_EXACT + b"\x00"

# Question-only packet with uncompressed name: p stops at '\0' (offset 24), rlen = 29 -> p > r+rlen-6 -> -1.
# Adding 1 trailing byte (rlen = 30) or using a compressed QNAME (p at offset 12, rlen = 18) succeeds -> 0.
_QONLY_EXACT = hdr(0x4444, 0x0100, 1, 0) + _Q_EX
_QONLY_PAD1 = _QONLY_EXACT + b"\x00"
_QONLY_PTR = hdr(0x4445, 0x0100, 1, 0) + question(b"\xc0\x0c", 1, 1)

# Two questions + one answer with high type byte 0x0110 (callback receives p[1] == 0x10)
_Q2_NAME1 = question(qname(b"a", b"b"), 1, 1)   # 5 + 4 = 9 bytes
_Q2_NAME2 = question(b"\xc0\x0c", 28, 1)        # 2 + 4 = 6 bytes
_TWO_Q = hdr(0x5555, 0x8180, 2, 1) + _Q2_NAME1 + _Q2_NAME2 + answer(b"\xc0\x0c", 0x0110, b"hi")
# header(12) + 9 + 6 = 27; ptr(2) + rr_hdr(10) = 12 -> rdata at 39

# High byte 0x80 inside answer name stops `*p-1U < 127`, advances 2 bytes (1 + !!*p)
_HIGH_BYTE_AN = hdr(0x6666, 0x8180, 0, 1) + b"\x01x\x80\x00" + struct.pack(">HHIH", 16, 1, 60, 3) + b"abc"
# header(12) + 4(name) + 10(rr_hdr) = 26 -> rdata at 26

# Nonzero RCODE short-circuits to 0 even with ancount > 0 and truncated body
_NXDOMAIN = hdr(0x7777, 0x8183, 1, 2) + b"\x00"
# High nibble of r[3] set (0x80, RA=1), low nibble 0 -> still parses
_RA_ZERO_RCODE = hdr(0x7778, 0x0080, 0, 1) + answer(b"\xc0\x0c", 1, b"\x7f\x00\x00\x01")
# Truncated second answer after valid first answer -> returns -1
_TRUNC_SECOND = _MULTI[:84]

EXAMPLES = [
    (_A1, 64, 9, rec(1, 41, b"\x5d\xb8\xd8\x22")),
    (_AAAA, 64, 21, rec(28, 41, bytes.fromhex("26062800022000010248189325c81946"))),
    (_MULTI, 128, 22 + 9 + 9,
     rec(5, 41, _CNAME_RDATA) + rec(1, 70, b"\x01\x02\x03\x04") + rec(1, 86, b"\x05\x06\x07\x08")),
    (_UNCOMP_A, 64, 9, rec(1, 25, b"\x0a\x00\x00\x01")),
    (_UNCOMP_EMPTY_EXACT, 64, -1, b""),
    (_UNCOMP_EMPTY_PAD1, 64, 5, rec(16, 25, b"")),
    (_QONLY_EXACT, 64, -1, b""),
    (_QONLY_PAD1, 64, 0, b""),
    (_QONLY_PTR, 64, 0, b""),
    (_TWO_Q, 64, 7, rec(0x10, 39, b"hi")),
    (_HIGH_BYTE_AN, 64, 8, rec(16, 26, b"abc")),
    (_NXDOMAIN, 64, 0, b""),
    (_RA_ZERO_RCODE, 64, 9, rec(1, 24, b"\x7f\x00\x00\x01")),
    (hdr(0x0000, 0x8000, 0, 0), 64, 0, b""),
    (b"\x00", 64, -1, b""),                             # 1-byte truncated header
    (b"\x00" * 11, 64, -1, b""),                        # 11-byte header boundary (< 12)
    (_TRUNC_SECOND, 128, -1, b""),
    (_A1, 9, 9, rec(1, 41, b"\x5d\xb8\xd8\x22")),       # exact fit
    (_A1, 8, -2, b""),                                  # 1 byte short -> callback overflow
    (_MULTI, 22, -2, b""),                              # fits 1st answer, overflows on 2nd
    (_MULTI, 0, -2, b""),                               # cap 0 with answer -> overflow
    (hdr(0x0000, 0x8000, 0, 0), 0, 0, b""),             # cap 0 with 0 answers -> ok
]


def extra_inputs() -> list[tuple[bytes, int]]:
    """40 more inputs (C decides): varied qdcount/ancount, compressed and uncompressed names,
    different RR types, rcodes, truncations and tight output caps."""
    rng = random.Random("dns_parse customer inputs")
    labels = [b"www", b"api", b"mail", b"example", b"com", b"org", b"net", b"a", b"sub"]
    out = []
    for _ in range(40):
        qd = rng.randint(0, 3)
        an = rng.randint(0, 5)
        rcode = 0 if rng.random() < 0.85 else rng.randint(1, 15)
        flags = (rng.randrange(0x1000) << 4) | rcode
        pkt = bytearray(hdr(rng.randrange(0x10000), flags, qd, an))
        for _ in range(qd):
            if rng.random() < 0.7:
                nm = qname(*[rng.choice(labels) for _ in range(rng.randint(1, 4))])
            else:
                nm = bytes([rng.choice([0xC0, 0x80]), rng.randrange(256)])
            pkt += question(nm, rng.choice([1, 5, 15, 16, 28, 33]), 1)
        for _ in range(an):
            if rng.random() < 0.75:
                nm = bytes([rng.choice([0xC0, 0xC0, 0x80, 0xFF]), rng.randrange(256)])
            else:
                nm = qname(*[rng.choice(labels) for _ in range(rng.randint(1, 3))])
            rtype = rng.choice([1, 5, 12, 15, 16, 28, 33, 0x0101])
            rlen = rng.choice([0, 2, 4, 4, 8, 16, 24])
            rdata = bytes(rng.randrange(256) for _ in range(rlen))
            pkt += answer(nm, rtype, rdata, ttl=rng.randrange(86400))
        if rng.random() < 0.2:
            pkt += bytes(rng.randrange(256) for _ in range(rng.randint(1, 16)))
        if rng.random() < 0.15 and len(pkt) > 1:
            pkt = pkt[:rng.randrange(len(pkt))]
        out.append((bytes(pkt), rng.choice([256, 256, 128, 64, 16, 8])))
    return out


def job_c() -> str:
    return BODY + HARNESS


def main():
    src = job_c()
    wasm = build.compile_c(src)
    bad = 0
    for pkt, cap, rc, want in EXAMPLES:
        o = sandbox.run(wasm, pkt, cap)
        if o.observable() != (rc, want if rc >= 0 else b""):
            bad += 1
            print(f"MISMATCH len={len(pkt)} cap={cap}: want {(rc, want)}, C gave {o.observable()}")
    if sandbox.run(wasm, b"", 64).observable() != (-1, b""):
        bad += 1
        print("MISMATCH empty input")
    (HERE / "job.c").write_text(src)
    lines = [f"{pkt.hex()} {cap}" for pkt, cap, _, _ in EXAMPLES] + [f"{d.hex()} {cap}" for d, cap in extra_inputs()]
    (HERE / "examples.txt").write_text("\n".join(lines) + "\n")
    print(f"{len(EXAMPLES)} hand-worked examples, {bad} disagree with the C; {len(lines)} inputs in examples.txt; "
          f"wrote job.c ({len(src.splitlines())} lines) and examples.txt")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
