"""Build the dn_comp customer job: job.c and examples.txt.

job.c is musl v1.2.5's dn_comp (src/network/dn_comp.c, RFC 1035 name compression, vendored unmodified
in quench/tasks/third_party/musl and derived mechanically) plus our glue: strnlen, memcpy (the compiler
builtin), memcmp, and the entry point. The glue is part of the specification.

Entry point: in[0] & 15 is a header length h; out starts with h zero bytes (so compression offsets
are not all small). Then up to 8 names, each ended by a 0 byte (at most 255 bytes are kept per name),
are compressed one after another into out with one shared pointer table of 6 slots, as a resolver
builds a message. Returns the message length, -1 if n is 0, -2 if cap < h, or -3 - i if name i fails.

Every example's expected message was worked out by hand from musl's algorithm (which compares labels
case-sensitively with memcmp); this script compiles job.c and exits 1 if the C disagrees with any.

  python examples/jobs/dn_comp/make.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from quench import build, sandbox  # noqa: E402
from quench.tasks.vendored import derive  # noqa: E402

HERE = Path(__file__).resolve().parent
BODY = derive("musl/dn_comp.c", "a3e0cb70d9963eca64c39881ca8cf2b31bda56f524cca984c52495329f237965")

GLUE = r"""
typedef __SIZE_TYPE__ size_t;
#define memcpy __builtin_memcpy
#define memcmp quench_memcmp

static size_t strnlen(const char *s, size_t n)
{
    size_t i = 0;
    while (i < n && s[i]) i++;
    return i;
}

static int quench_memcmp(const void *a, const void *b, size_t n)
{
    const unsigned char *x = a, *y = b;
    for (; n; n--, x++, y++)
        if (*x != *y) return *x - *y;
    return 0;
}
"""

ENTRY = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
{
    static char name[256];
    unsigned char *dnptrs[6], **lastdnptr = dnptrs + 6;
    if (n < 1) return -1;
    uint32_t h = in[0] & 15, pos = h, i = 1;
    if (cap < h) return -2;
    for (uint32_t k = 0; k < h; k++) out[k] = 0;
    dnptrs[0] = out;
    dnptrs[1] = 0;
    for (int idx = 0; i < n && idx < 8; idx++) {
        uint32_t k = 0;
        while (i < n && in[i] && k < 255) name[k++] = (char)in[i++];
        name[k] = 0;
        while (i < n && in[i]) i++;
        i++;
        int r = dn_comp(name, out + pos, (int)(cap - pos), dnptrs, lastdnptr);
        if (r < 0) return -3 - idx;
        pos += r;
    }
    return (int32_t)pos;
}
"""


def L(*labels: bytes) -> bytes:
    """Uncompressed wire form of a name: length-prefixed labels, then the root (0)."""
    return b"".join(bytes([len(x)]) + x for x in labels) + b"\0"


def ptr(off: int) -> bytes:
    return bytes([0xC0 | off >> 8, off & 0xFF])


# (h, names, cap, expected rc, expected message): worked out by hand
EXAMPLES = [
    (0, [b"example.com"], 64, 13, L(b"example", b"com")),
    (0, [b"example.com."], 64, 13, L(b"example", b"com")),                       # a trailing dot is dropped
    (0, [b"example.com", b"www.example.com"], 64, 19, L(b"example", b"com") + b"\3www" + ptr(0)),
    (12, [b"a.b", b"b"], 64, 19, b"\0" * 12 + L(b"a", b"b") + ptr(14)),           # a whole-name match is a bare pointer
    (0, [b"foo.example.com", b"bar.example.com"], 64, 23, L(b"foo", b"example", b"com") + b"\3bar" + ptr(4)),
    (0, [b"example.com", b"EXAMPLE.com"], 64, 23, L(b"example", b"com") + b"\7EXAMPLE" + ptr(8)),  # case-sensitive
    (0, [b"a.example.com", b"b.example.com", b"example.com"], 64, 21,
     L(b"a", b"example", b"com") + b"\1b" + ptr(2) + ptr(2)),
    (3, [b""], 64, 4, b"\0\0\0" + b"\0"),                                         # the root name
    (0, [b"a..b"], 64, -3, b""),                                                  # empty label
    (0, [b"x" * 64 + b".com"], 128, -3, b""),                                     # label over 63
    (0, [b"x" * 63 + b".com"], 128, 69, L(b"x" * 63, b"com")),
    (0, [b"example.com"], 12, -3, b""),                                           # no room for 13 bytes
    (0, [b"example.com"], 13, 13, L(b"example", b"com")),
    (0, [b"example.com", b"example.com"], 15, 15, L(b"example", b"com") + ptr(0)),
    (0, [b"example.com", b"example.com"], 14, -4, b""),                           # 1 byte left; a pointer needs 2
    (0, [b"ok.com", b"bad..name"], 64, -4, b""),                                  # name 1 fails
    (5, [b"a"], 4, -2, b""),                                                      # cap below the header
]


def extra_inputs() -> list[tuple[bytes, int]]:
    """40 more customer inputs (no hand-worked result: the C decides): multi-name messages sharing
    suffixes, a full pointer table, long names, mixed case and offsets past 255."""
    import random
    rng = random.Random("dn_comp customer inputs")
    pool = [b"www", b"mail", b"ns1", b"example", b"com", b"org", b"net", b"a", b"b", b"cdn", b"x" * 40, b"y" * 63]
    out = []
    for _ in range(40):
        names = []
        for _ in range(rng.randint(2, 8)):
            labels = [rng.choice(pool) for _ in range(rng.randint(1, 5))]
            name = b".".join(labels)
            if rng.random() < 0.15:
                name = name.upper()
            if rng.random() < 0.15:
                name += b"."
            names.append(name[:255])
        out.append((encode(rng.randrange(16), names), rng.choice([512, 512, 256, 64, 32])))
    return out


def encode(h: int, names: list[bytes]) -> bytes:
    return bytes([h]) + b"".join(x + b"\0" for x in names)


def job_c() -> str:
    return GLUE.lstrip() + "\n" + BODY + ENTRY


def main():
    src = job_c()
    wasm = build.compile_c(src)
    bad = 0
    for h, names, cap, rc, msg in EXAMPLES:
        o = sandbox.run(wasm, encode(h, names), cap)
        if o.observable() != (rc, msg if rc >= 0 else b""):
            bad += 1
            print(f"MISMATCH h={h} {names} cap={cap}: want {(rc, msg)}, C gave {o.observable()}")
    (HERE / "job.c").write_text(src)
    lines = [f"{encode(h, names).hex()} {cap}" for h, names, cap, _, _ in EXAMPLES] + [f"{d.hex()} {cap}" for d, cap in extra_inputs()]
    (HERE / "examples.txt").write_text("\n".join(lines) + "\n")
    print(f"{len(EXAMPLES)} hand-worked examples, {bad} disagree with the C; {len(lines)} inputs in examples.txt; wrote job.c ({len(src.splitlines())} lines) and examples.txt")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
