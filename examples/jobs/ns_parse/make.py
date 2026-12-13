"""Build the ns_parse customer job: job.c and examples.txt.

job.c is musl v1.2.5's ns_parse (src/network/ns_parse.c, DNS message and RR parser), plus its two
musl helpers dn_skipname.c and dn_expand.c (all three vendored unmodified in
quench/tasks/third_party/musl and derived mechanically), plus minimal arpa/nameser.h definitions
and our target entry point. The glue and entry point are part of the specification.

Entry point: parses the raw input buffer as a DNS message via ns_initparse, writes the 12-byte
header (id, flags, and the four section counts, big-endian), then walks every RR in sections
QD, AN, NS, AR via ns_parserr and serialises each one:
  1 byte section | 2-byte name len | name bytes | 2-byte type | 2-byte class | 4-byte ttl |
  2-byte rdlength | rdata bytes.
Returns bytes written on success, -1 if ns_initparse rejects the message, -2 if cap is too small,
or -3 - section if ns_parserr fails on a record in that section (for example, a bad compression
pointer or pointer loop that dn_skipname accepted during ns_initparse).

Every hand-worked example's expected output was worked out from musl's exact code; this script
compiles job.c and exits 1 if the C disagrees with any.

  python examples/jobs/ns_parse/make.py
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
DN_EXPAND = derive(
    "musl/dn_expand.c",
    "65f33dceff184f13aa3f9a6d5617d1ef5c33ae144c8b0940c9a4265a51bac463",
    replace=(("int __dn_expand(", "int dn_expand("),),
    drop=("weak_alias(",),
)
DN_SKIPNAME = derive(
    "musl/dn_skipname.c",
    "76080e686cf1ffb7a2247bcf3f85457bf51c9a31ad9a5673e9f5c128db477a1a",
)
NS_PARSE = derive(
    "musl/ns_parse.c",
    "1902806ee66d1a096102f9c44031d3c976e8c2c2022f02b6396c65e3c9752f01",
    drop=("#define _BSD_SOURCE",),
)

GLUE = r"""
typedef __SIZE_TYPE__ size_t;
#define NULL ((void *)0)
#define EMSGSIZE 90
#define ENODEV 19
static int errno;

#define NS_MAXDNAME 1025
#define NS_INT32SZ 4
#define NS_INT16SZ 2

typedef enum __ns_sect {
    ns_s_qd = 0,
    ns_s_an = 1,
    ns_s_ns = 2,
    ns_s_ar = 3,
    ns_s_max = 4
} ns_sect;

typedef struct __ns_msg {
    const unsigned char *_msg, *_eom;
    uint16_t _id, _flags, _counts[ns_s_max];
    const unsigned char *_sections[ns_s_max];
    ns_sect _sect;
    int _rrnum;
    const unsigned char *_msg_ptr;
} ns_msg;

struct _ns_flagdata { int mask, shift; };

typedef struct __ns_rr {
    char name[NS_MAXDNAME];
    uint16_t type;
    uint16_t rr_class;
    uint32_t ttl;
    uint16_t rdlength;
    const unsigned char *rdata;
} ns_rr;

#define NS_GET16(s, cp) (void)((s) = ns_get16(((cp)+=2)-2))
#define NS_GET32(l, cp) (void)((l) = ns_get32(((cp)+=4)-4))

unsigned ns_get16(const unsigned char *);
unsigned long ns_get32(const unsigned char *);
void ns_put16(unsigned, unsigned char *);
void ns_put32(unsigned long, unsigned char *);
int ns_initparse(const unsigned char *, int, ns_msg *);
int ns_parserr(ns_msg *, ns_sect, int, ns_rr *);
int ns_skiprr(const unsigned char *, const unsigned char *, ns_sect, int);
int ns_name_uncompress(const unsigned char *, const unsigned char *, const unsigned char *, char *, size_t);
"""

ENTRY = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
{
    static ns_rr rr;
    ns_msg handle;
    errno = 0;
    if (ns_initparse(in, (int)n, &handle) < 0) return -1;
    if (cap < 12) return -2;
    uint32_t pos = 0;
    ns_put16(handle._id, out + pos); pos += 2;
    ns_put16(handle._flags, out + pos); pos += 2;
    for (int s = 0; s < ns_s_max; s++) {
        ns_put16(handle._counts[s], out + pos); pos += 2;
    }
    for (int s = 0; s < ns_s_max; s++) {
        for (int i = 0; i < (int)handle._counts[s]; i++) {
            if (ns_parserr(&handle, (ns_sect)s, i, &rr) < 0) return -3 - s;
            uint32_t nlen = 0;
            while (rr.name[nlen]) nlen++;
            uint32_t need = 1u + 2u + nlen + 2u + 2u + 4u + 2u + (uint32_t)rr.rdlength;
            if (need > cap - pos) return -2;
            out[pos++] = (uint8_t)s;
            ns_put16(nlen, out + pos); pos += 2;
            for (uint32_t k = 0; k < nlen; k++) out[pos++] = (uint8_t)rr.name[k];
            ns_put16(rr.type, out + pos); pos += 2;
            ns_put16(rr.rr_class, out + pos); pos += 2;
            ns_put32(rr.ttl, out + pos); pos += 4;
            ns_put16(rr.rdlength, out + pos); pos += 2;
            for (uint32_t k = 0; k < rr.rdlength; k++) out[pos++] = rr.rdata[k];
        }
    }
    return (int32_t)pos;
}
"""


def hdr(txid: int, flags: int, qd: int, an: int, ns: int = 0, ar: int = 0) -> bytes:
    return struct.pack(">HHHHHH", txid, flags, qd, an, ns, ar)


def qname(*labels: bytes) -> bytes:
    return b"".join(bytes([len(x)]) + x for x in labels) + b"\0"


def question(name: bytes, qtype: int = 1, qclass: int = 1) -> bytes:
    return name + struct.pack(">HH", qtype, qclass)


def rr_wire(name: bytes, rtype: int, rdata: bytes, rclass: int = 1, ttl: int = 300) -> bytes:
    return name + struct.pack(">HHIH", rtype, rclass, ttl, len(rdata)) + rdata


def rr_out(sec: int, name: bytes, rtype: int, rclass: int, ttl: int, rdata: bytes) -> bytes:
    return (
        struct.pack(">BH", sec, len(name))
        + name
        + struct.pack(">HHIH", rtype, rclass, ttl, len(rdata))
        + rdata
    )


_Q_EX = question(qname(b"example", b"com"), 1, 1)
# 1. Standard A response: 1 QD, 1 AN using compression pointer 0xC00C
_A1 = hdr(0x1234, 0x8180, 1, 1) + _Q_EX + rr_wire(b"\xc0\x0c", 1, b"\x5d\xb8\xd8\x22", ttl=3600)
_A1_OUT = (
    hdr(0x1234, 0x8180, 1, 1)
    + rr_out(0, b"example.com", 1, 1, 0, b"")
    + rr_out(1, b"example.com", 1, 1, 3600, b"\x5d\xb8\xd8\x22")
)

# 2. All 4 sections (QD, AN, NS, AR) with chained compression pointers
# header(12) + qname "\x03www\x07example\x03com\x00"(17) + qtype/qclass(4) -> "example.com" is at offset 16 (0x10)
_ALL4 = (
    hdr(0xBEEF, 0x8580, 1, 1, 1, 1)
    + question(qname(b"www", b"example", b"com"), 28, 1)
    + rr_wire(b"\xc0\x0c", 28, bytes.fromhex("26062800022000010248189325c81946"), ttl=120)
    + rr_wire(b"\xc0\x10", 2, b"\x03ns1\xc0\x10", ttl=86400)
    + rr_wire(b"\x03ns1\xc0\x10", 1, b"\x0a\x00\x00\x02", ttl=86400)
)
_ALL4_OUT = (
    hdr(0xBEEF, 0x8580, 1, 1, 1, 1)
    + rr_out(0, b"www.example.com", 28, 1, 0, b"")
    + rr_out(1, b"www.example.com", 28, 1, 120, bytes.fromhex("26062800022000010248189325c81946"))
    + rr_out(2, b"example.com", 2, 1, 86400, b"\x03ns1\xc0\x10")
    + rr_out(3, b"ns1.example.com", 1, 1, 86400, b"\x0a\x00\x00\x02")
)

# 3. Root domain name ("") in QD and AN, zero-length RDATA, high TTL (MSB set -> unsigned 32-bit!)
_ROOT = hdr(0x0042, 0x8180, 1, 1) + question(b"\x00", 2, 1) + rr_wire(b"\x00", 41, b"", rclass=4096, ttl=0x80000001)
_ROOT_OUT = (
    hdr(0x0042, 0x8180, 1, 1)
    + rr_out(0, b"", 2, 1, 0, b"")
    + rr_out(1, b"", 41, 4096, 0x80000001, b"")
)

# 4. Header only (0 records in all sections)
_HDR_ONLY = hdr(0xCAFE, 0x8183, 0, 0)

# 5. Trailing garbage byte after valid packet -> ns_initparse checks msg != _eom -> -1
_TRAILING = _A1 + b"\x00"

# 6. Truncated header (11 bytes) and 1-byte packet -> -1
_SHORT11 = b"\x00" * 11
_SHORT1 = b"\x01"

# 7. Truncated RR rdata -> ns_skiprr fails -> -1
_TRUNC_RDATA = _A1[:-1]

# 8. Self-loop compression pointer in AN (offset 29 = 0x1D points to itself):
#    dn_skipname succeeds (2-byte pointer), so ns_initparse succeeds, then ns_parserr(AN) fails -> -4!
_LOOP_AN = hdr(0x1111, 0x8180, 1, 1) + _Q_EX + rr_wire(b"\xc0\x1d", 1, b"\x01\x02\x03\x04")

# 9. Out-of-bounds compression pointer in QD (0xC0FF past eom):
#    dn_skipname succeeds, ns_initparse succeeds, ns_parserr(QD) fails -> -3!
_OOB_PTR_QD = hdr(0x2222, 0x0100, 1, 0) + question(b"\xc0\xff", 1, 1)

# 10. Out-of-bounds compression pointer in AR (section 3): ns_parserr(AR) fails -> -6!
_OOB_PTR_AR = hdr(0x3333, 0x8180, 0, 0, 0, 1) + rr_wire(b"\xc0\xfe", 16, b"hi")

# 11. Label byte 0x40 (64): dn_skipname skips 65 bytes (since 0x40 < 192), so ns_initparse passes if
#     64 bytes + 0x00 follow. Then dn_expand treats 0x40 as a pointer (0x40 & 0xC0 != 0) to offset 0x0000
#     and returns 2 (not 66!), so ns_parserr reads RR fields from inside the label body!
#     With 'z' bytes, rdlength=0x7a7a > remaining -> ns_parserr fails (-4).
#     With zero bytes, rdlength=0 <= remaining -> ns_parserr succeeds with type=0, class=0, ttl=0, rdata=b"".
_QUIRK_0X40_FAIL = (
    hdr(0x0161, 0x0000, 0, 1)
    + rr_wire(b"\x40\x00" + b"z" * 63 + b"\x00", 16, b"ok", ttl=10)
)
_QUIRK_0X40_OK = (
    hdr(0x0161, 0x0000, 0, 1)
    + rr_wire(b"\x40\x00" + b"\x00" * 63 + b"\x00", 16, b"ok", ttl=10)
)
_QUIRK_0X40_OK_OUT = (
    hdr(0x0161, 0x0000, 0, 1)
    + rr_out(1, b"a", 0, 0, 0, b"")
)

# 12. Multiple RRs in same section (3 answers, exercises rrnum advancing in ns_parserr)
_MULTI_AN = (
    hdr(0x5555, 0x8180, 1, 3)
    + _Q_EX
    + rr_wire(b"\xc0\x0c", 1, b"\x01\x01\x01\x01", ttl=60)
    + rr_wire(b"\xc0\x0c", 1, b"\x02\x02\x02\x02", ttl=120)
    + rr_wire(b"\xc0\x0c", 1, b"\x03\x03\x03\x03", ttl=180)
)
_MULTI_AN_OUT = (
    hdr(0x5555, 0x8180, 1, 3)
    + rr_out(0, b"example.com", 1, 1, 0, b"")
    + rr_out(1, b"example.com", 1, 1, 60, b"\x01\x01\x01\x01")
    + rr_out(1, b"example.com", 1, 1, 120, b"\x02\x02\x02\x02")
    + rr_out(1, b"example.com", 1, 1, 180, b"\x03\x03\x03\x03")
)

EXAMPLES = [
    (_A1, 256, len(_A1_OUT), _A1_OUT),
    (_ALL4, 512, len(_ALL4_OUT), _ALL4_OUT),
    (_ROOT, 256, len(_ROOT_OUT), _ROOT_OUT),
    (_HDR_ONLY, 64, 12, _HDR_ONLY),
    (_HDR_ONLY, 12, 12, _HDR_ONLY),                     # exact fit for header
    (_HDR_ONLY, 11, -2, b""),                           # cap < 12 -> overflow
    (_A1, len(_A1_OUT), len(_A1_OUT), _A1_OUT),         # exact fit for full output
    (_A1, len(_A1_OUT) - 1, -2, b""),                   # 1 byte short -> overflow
    (_TRAILING, 256, -1, b""),
    (_SHORT11, 64, -1, b""),
    (_SHORT1, 64, -1, b""),
    (_TRUNC_RDATA, 256, -1, b""),
    (_LOOP_AN, 256, -4, b""),
    (_OOB_PTR_QD, 256, -3, b""),
    (_OOB_PTR_AR, 256, -6, b""),
    (_QUIRK_0X40_FAIL, 256, -4, b""),
    (_QUIRK_0X40_OK, 256, len(_QUIRK_0X40_OK_OUT), _QUIRK_0X40_OK_OUT),
    (_MULTI_AN, 512, len(_MULTI_AN_OUT), _MULTI_AN_OUT),
    (_MULTI_AN, 40, -2, b""),                           # fits QD, overflows on AN
]


def extra_inputs() -> list[tuple[bytes, int]]:
    """60 more inputs (C decides): valid multi-section packets with compression chains,
    pointer loops/OOB pointers, trailing bytes, truncations, and tight output caps."""
    rng = random.Random("ns_parse customer inputs")
    labels = [b"www", b"mail", b"ns1", b"api", b"example", b"com", b"org", b"net", b"io", b"a"]
    out = []
    for _ in range(60):
        counts = [rng.randint(0, 2), rng.randint(0, 3), rng.randint(0, 2), rng.randint(0, 2)]
        pkt = bytearray(hdr(rng.randrange(0x10000), rng.randrange(0x10000), *counts))
        name_offs = []
        for sec, cnt in enumerate(counts):
            for _ in range(cnt):
                off = len(pkt)
                if name_offs and rng.random() < 0.6:
                    target_off = rng.choice(name_offs)
                    if rng.random() < 0.35:
                        nm = bytes([len(labels[0])]) + labels[0] + bytes([0xC0 | (target_off >> 8), target_off & 0xFF])
                    else:
                        nm = bytes([0xC0 | (target_off >> 8), target_off & 0xFF])
                else:
                    nm = qname(*[rng.choice(labels) for _ in range(rng.randint(1, 3))])
                name_offs.append(off)
                if sec == 0:
                    pkt += question(nm, rng.choice([1, 2, 5, 15, 16, 28]), 1)
                else:
                    rlen = rng.choice([0, 2, 4, 4, 8, 16])
                    rdata = bytes(rng.randrange(256) for _ in range(rlen))
                    ttl = rng.choice([0, 60, 3600, 0x80000000 | rng.randrange(1000)])
                    pkt += rr_wire(nm, rng.choice([1, 2, 5, 15, 16, 28, 41]), rdata, ttl=ttl)
        r = rng.random()
        if r < 0.08 and len(pkt) > 12:
            pkt = pkt[:rng.randrange(len(pkt))]          # truncated
        elif r < 0.14:
            pkt += b"\x00"                                # trailing garbage
        out.append((bytes(pkt), rng.choice([512, 512, 256, 128, 64])))
    return out


def job_c() -> str:
    return GLUE.lstrip() + "\n" + DN_EXPAND + "\n" + DN_SKIPNAME + "\n" + NS_PARSE + ENTRY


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
