"""Build the fnmatch customer job: job.c and examples.txt.

job.c is musl v1.2.5's fnmatch (src/regex/fnmatch.c and include/fnmatch.h, vendored unmodified in
quench/tasks/third_party/musl and derived mechanically) plus our C-locale glue: musl's C-locale
mbtowc (a high byte b decodes to 0xdf80 + b - 0x80), ASCII case mapping and ASCII character classes,
strnlen, and the entry point. The glue is part of the specification: a translation must match it.

Entry point: in[0] holds the flags (low 5 bits: PATHNAME 1, NOESCAPE 2, PERIOD 4, LEADING_DIR 8,
CASEFOLD 16), then the pattern, a 0 byte, then the string. Output: one byte, fnmatch's result
(0 match, 1 no match). Returns -1 if n or cap is 0, -2 if there is no 0 byte after the pattern.

Every example carries a result worked out by hand from POSIX fnmatch; this script compiles job.c and
exits 1 if the C disagrees with any of them.

  python examples/jobs/fnmatch/make.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from quench import build, sandbox  # noqa: E402
from quench.tasks.vendored import derive  # noqa: E402

HERE = Path(__file__).resolve().parent
HEADER = derive("musl/fnmatch.h", "31f19cc2974807ef2c516816a8188e4fbd99e35b85df9514c13276594bc30107")
BODY = derive("musl/fnmatch.c", "b6b0d4f973210b3c825100a3dd684a3147a588e7e61835919096b432334761fe")

GLUE = r"""
typedef __SIZE_TYPE__ size_t;
typedef __WCHAR_TYPE__ wchar_t;
typedef unsigned long wctype_t;
#define MB_CUR_MAX 1
#define memcpy __builtin_memcpy

static size_t strnlen(const char *s, size_t n)
{
    size_t i = 0;
    while (i < n && s[i]) i++;
    return i;
}

static int mbtowc(wchar_t *wc, const char *s, size_t n)
{
    if (!n) return -1;
    unsigned char c = (unsigned char)*s;
    *wc = c < 0x80 ? c : 0xdf80 + (c - 0x80);
    return c != 0;
}

static int towupper(int c) { return c >= 'a' && c <= 'z' ? c - 32 : c; }
static int towlower(int c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }

static wctype_t wctype(const char *s)
{
    static const char names[] = "alnum\0alpha\0blank\0cntrl\0digit\0graph\0lower\0print\0punct\0space\0upper\0xdigit\0";
    wctype_t i = 1;
    for (const char *p = names; *p; p += strnlen(p, 8) + 1, i++) {
        size_t k = 0;
        while (p[k] && p[k] == s[k]) k++;
        if (!p[k] && !s[k]) return i;
    }
    return 0;
}

static int iswctype(int c, wctype_t t)
{
    if (c < 0 || c > 127) return 0;
    int up = c >= 'A' && c <= 'Z', lo = c >= 'a' && c <= 'z', dg = c >= '0' && c <= '9';
    switch (t) {
    case 1: return up || lo || dg;
    case 2: return up || lo;
    case 3: return c == ' ' || c == '\t';
    case 4: return c < 32 || c == 127;
    case 5: return dg;
    case 6: return c > 32 && c < 127;
    case 7: return lo;
    case 8: return c >= 32 && c < 127;
    case 9: return c > 32 && c < 127 && !(up || lo || dg);
    case 10: return c == ' ' || (c >= '\t' && c <= '\r');
    case 11: return up;
    case 12: return dg || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
    }
    return 0;
}
"""

ENTRY = r"""
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
{
    static char pat[4097], str[4097];
    if (n < 1 || cap < 1) return -1;
    uint32_t i = 1, k = 0;
    while (i < n && in[i]) pat[k++] = (char)in[i++];
    pat[k] = 0;
    if (i == n) return -2;
    i++;
    k = 0;
    while (i < n) str[k++] = (char)in[i++];
    str[k] = 0;
    out[0] = (uint8_t)fnmatch(pat, str, in[0] & 0x1f);
    return 1;
}
"""

P, N, D, L, C = 1, 2, 4, 8, 16
# (flags, pattern, string, expected fnmatch result): 0 match, 1 no match
EXAMPLES = [
    (0, b"*.c", b"main.c", 0), (0, b"*.c", b"main.h", 1), (0, b"*.c", b".c", 0), (D, b"*.c", b".hidden.c", 1),
    (D, b".*", b".hidden", 0), (0, b"?", b"a", 0), (0, b"?", b"", 1), (0, b"?", b"ab", 1),
    (0, b"[abc]", b"b", 0), (0, b"[!abc]", b"b", 1), (0, b"[!abc]", b"d", 0), (0, b"[^abc]", b"d", 0),
    (0, b"[a-z]*", b"hello", 0), (0, b"[a-z]*", b"Hello", 1), (C, b"[a-z]*", b"Hello", 0),
    (0, b"[a-c]x", b"bx", 0), (0, b"[a-c]x", b"dx", 1), (0, b"[]]", b"]", 0),
    (0, b"[[:alpha:]]", b"q", 0), (0, b"[[:digit:]]x", b"7x", 0), (0, b"[[:digit:]]", b"a", 1),
    (C, b"[[:upper:]]", b"a", 0), (0, b"[[:space:]]", b" ", 0), (0, b"[[:punct:]]", b"!", 0),
    (0, b"\\*", b"*", 0), (0, b"\\*", b"a", 1), (N, b"\\*", b"\\a", 0), (0, b"a\\", b"a\\", 0),
    (P, b"a/*", b"a/b", 0), (P, b"a/*", b"a/b/c", 1), (0, b"a/*", b"a/b/c", 0), (P, b"*", b"a/b", 1),
    (P, b"a?b", b"a/b", 1), (P, b"a[/]b", b"a/b", 1), (P | L, b"a*", b"a/b", 0),
    (P, b"**/*.c", b"src/main.c", 0), (P, b"*/*.c", b"a/b/main.c", 1),
    (C, b"abc", b"ABC", 0), (0, b"abc", b"ABC", 1), (0, b"*a*", b"banana", 0), (0, b"*x*", b"banana", 1),
    (0, b"", b"", 0), (0, b"", b"a", 1),
    (0, b"?", b"\xe9", 0), (0, b"[\xe9]", b"\xe9", 0), (0, b"\xe9*", b"\xe9t\xe9", 0), (0, b"[[:alpha:]]", b"\xe9", 1),
]


def encode(flags: int, pat: bytes, s: bytes) -> bytes:
    return bytes([flags]) + pat + b"\0" + s


def job_c() -> str:
    return GLUE.lstrip() + "\n" + HEADER + "\n" + BODY + ENTRY


def main():
    src = job_c()
    wasm = build.compile_c(src)
    bad = 0
    for flags, pat, s, want in EXAMPLES:
        o = sandbox.run(wasm, encode(flags, pat, s), 64)
        got = o.observable()
        if got != (1, bytes([want])):
            bad += 1
            print(f"MISMATCH flags={flags} {pat!r} {s!r}: want {want}, C gave {got}")
    for data, want_rc in ((b"", -1), (b"\0*", -2)):
        o = sandbox.run(wasm, data, 64)
        if o.rc != want_rc:
            bad += 1
            print(f"MISMATCH entry {data!r}: want rc {want_rc}, C gave {o.rc}")
    (HERE / "job.c").write_text(src)
    (HERE / "examples.txt").write_text("".join(f"{encode(f, p, s).hex()} 64\n" for f, p, s, _ in EXAMPLES))
    print(f"{len(EXAMPLES)} examples, {bad} disagree with the C; wrote job.c ({len(src.splitlines())} lines) and examples.txt")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
