"""quench/extract.py turns functions of real C projects into jobs. What a job does not compare, a wrong translation can get away with,
so most of these tests are about what the harness must notice."""
import hashlib
import re
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from quench import build, extract, job, judge, prove, sandbox

ROOT = Path(__file__).resolve().parent.parent

HEADER = """
#include <stddef.h>
#include <stdint.h>
struct packet { uint8_t kind; uint16_t size; char name[8]; };
int packet_read(const uint8_t *p, size_t n, struct packet *out);
int weigh(const uint8_t *p, size_t n);
"""
READ = """
#include <string.h>
#include "packet.h"
int packet_read(const uint8_t *p, size_t n, struct packet *out) {
    if (n < 3) return -1;
    out->kind = p[0];
    out->size = (uint16_t)(p[1] << 8 | p[2]);
    memcpy(out->name, p + 3, n - 3 < 8 ? n - 3 : 8);
    return weigh(p, n);
}
"""
WEIGH = """
#include "packet.h"
extern const int weights[4];
static int one(uint8_t b);
int weigh(const uint8_t *p, size_t n) { int t = 0; for (size_t i = 0; i < n; i++) t += one(p[i]); return t; }
static int one(uint8_t b) { return weights[b & 3]; }
"""


def project(tmp_path, **files):
    for name, text in files.items():
        path = tmp_path / name.replace("_h", ".h").replace("_c", ".c")
        path.write_text(text)
    return extract.Project(tmp_path)


def single(tmp_path, text):
    return project(tmp_path, a_c="#include <stddef.h>\n#include <stdint.h>\n#include <stdlib.h>\n#include <string.h>\n" + text).file(tmp_path / "a.c")


def answer(made, i=0):
    return sandbox.Runner(build.compile_c(made["c"])).run(*made["examples"][i])


def test_the_c_library_matches_the_systems_own(tmp_path):
    """Millions of random strings, numbers and formats, among them decimals exactly halfway between two doubles."""
    names = [n for n in extract.LIBRARY if not n.startswith("q_")]
    (tmp_path / "names.h").write_text("".join(f"#define {n} our_{n}\n" for n in names))
    (tmp_path / "unnames.h").write_text("".join(f"#undef {n}\n" for n in names))
    subprocess.run([build._zig_cc()[0], "cc", "-O1", "-w", "-fno-builtin", "-fsanitize=undefined", "-fno-sanitize-recover=all", "-I", str(tmp_path),
                    str(ROOT / "tests/c/libc_check.c"), "-o", str(tmp_path / "check"), "-lm"], check=True, timeout=120)
    r = subprocess.run([str(tmp_path / "check")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert int(r.stdout.split()[0]) > 5_000_000


def test_a_function_brings_what_it_needs_from_other_files(tmp_path):
    p = project(tmp_path, packet_h=HEADER, read_c=READ, weigh_c=WEIGH, tables_c="const int weights[4] = {1, 10, 100, 1000};\n")
    made = extract.make(p.file(tmp_path / "read.c"), "packet_read", ((b"\x07\x01\x02hello",),))
    assert made["functions"] == ["one", "packet_read", "weigh"]
    assert made["interface"] == ["p: input", "n: length", "out: struct that may change", "result: int"]
    total = sum((1, 10, 100, 1000)[b & 3] for b in b"\x07\x01\x02hello")
    out = answer(made).output
    assert out[:4] == total.to_bytes(4, "little")                      # the result
    assert out[4:] == b"\xff" b"\x07" b"\x02\x01" b"\x05\x00hello"     # one new object: kind, size, name
    assert len(job.hidden_tests(made["c"], made["examples"], "t", 200)) == 200


def test_everything_reachable_is_compared(tmp_path):
    """A wrong value deep in a returned structure changes the answer."""
    lists = """
    struct node { struct node *next, *first; int value; char *text; };
    struct node *build(const char *s) {
        struct node *head = 0, **end = &head;
        for (; *s; s++) {
            struct node *n = calloc(1, sizeof *n);
            if (!n) return head;
            n->value = *s * %s; n->text = malloc(2); n->text[0] = *s; n->text[1] = 0; n->first = head ? head : n;
            *end = n; end = &n->next;
        }
        return head;
    }"""
    texts = ((b"abc",),)
    right, wrong = (answer(extract.make(single(tmp_path, lists % x), "build", texts)).output for x in ("2", "(s[1] ? 2 : 3)"))
    assert right != wrong and right.count(b"\xff\x01\x00") == 3        # three texts of one letter, each seen
    assert (2 * ord("c")).to_bytes(4, "little") in right and (3 * ord("c")).to_bytes(4, "little") in wrong


def test_writes_through_a_pointer_are_compared(tmp_path):
    """The output goes through `to`. An earlier harness aimed it at the input, and saw none of it."""
    made = extract.make(single(tmp_path, """
    int copy(const char *from, const char *end, char **to) {
        int n = 0;
        for (; from < end; from++, n++) *(*to)++ = (char)(*from ^ 1);
        return n;
    }"""), "copy", ((b"hello",),))
    assert bytes(b ^ 1 for b in b"hello") in answer(made).output


def test_global_state_is_compared(tmp_path):
    made = extract.make(single(tmp_path, "static struct { int at; const char *text; } last;\nint find(const char *s, char c) { int i = 0; while (s[i] && s[i] != c) i++;"
                                         " last.at = i; last.text = s + i; return s[i] == c; }"), "find")
    assert "last: global that may change" in made["interface"]


def test_small_channels_are_compared_or_named(tmp_path):
    """An enum above 255, errno, memory behind a const struct, and a static variable that no caller can read."""
    made = extract.make(single(tmp_path, """
    #include <errno.h>
    enum level { LOW = 1, HIGH = 70000 };
    struct view { char *text; size_t length; };
    enum level f(const struct view *v) {
        static int calls;
        calls++;
        if (v->length > 2) { v->text[1] = '!'; errno = EINVAL; return HIGH; }
        return LOW;
    }"""), "f", ((b"hello",),))
    out = answer(made).output
    assert out.startswith((70000).to_bytes(4, "little")) and b"h!llo" in out and out.endswith((28).to_bytes(4, "little"))
    assert "errno: compared" in made["interface"] and "not compared: calls in f()" in made["interface"]


@pytest.mark.parametrize("why, code", [
    ("declares const", "int f(const char *s, size_t n) { if (n > 2) ((char *)s)[1] = 7; int t = 0; for (size_t i = 0; i < n; i++) t += s[i]; return t; }"),
    ("outside its arguments", "int f(const uint8_t *s, size_t n) { int t = (s + 1100)[n]; for (size_t i = 0; i < n; i++) t += s[i]; return t; }"),
    ("outside its arguments", "int f(const uint8_t *s) { uint8_t *p = malloc(8); return s[0] + p[5]; }"),
    ("undefined, or runs", "int f(int (*g)(int), int x) { return g(x); }"),
    ("calls time", "long time(long *); int f(const char *s) { return (int)time(0) + s[0]; }"),
    ("variable arguments", "int f(const char *s, ...) { return s[0]; }"),
    ("nearly the same answer", "int f(const char *s) { return s == 0; }"),
    ("nothing it does", "void f(const char *s) { (void)s; }"),
    ("no definition of f", "int g(void) { return 1; }"),
])
def test_what_cannot_be_judged_is_refused_with_a_reason(tmp_path, why, code):
    with pytest.raises(extract.Unsupported, match=why):
        extract.make(single(tmp_path, code), "f")


def test_what_is_left_out_is_named(tmp_path):
    made = extract.make(single(tmp_path, """
    #include <stdio.h>
    struct box { int n; void *(*grow)(size_t); void (*report)(int); FILE *log; };
    int f(struct box *b, const char *s) { fprintf(stderr, "%s", s); char *p = b->grow(4); p[0] = s[0]; b->n += p[0]; return b->n; }"""), "f")
    assert made["interface"][-3:] == ["left empty: report, log", "not compared: what log points to", "printing: dropped"]


SIZES = """
#include <limits.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
long sizes(const char *s) {
    static char copy[8];
    size_t huge = SIZE_MAX - UINT32_MAX + 4;  /* 4 on a 32-bit machine */
    switch (s[0]) {
    case 'a': return LONG_MAX / 3;
    case 'b': return (long)(ULONG_MAX / 7);
    case 'c': return (long)(SIZE_MAX / 9);
    case 'd': return PTRDIFF_MAX / 5 + INTPTR_MAX / 2;
    case 'e': return (long)sizeof(long);
    case 'f': return (sizeof(int) - 5) / 2 > UINT32_MAX;
    case 'g': return strtol(s + 1, 0, 10);
    case 'h': memcpy(copy, s, huge); return copy[0];
    }
#if defined(__LP64__) && LONG_MAX > 0x7fffffffL
    return 64L << 33;
#else
    return 32;
#endif
}
"""


def test_sizes_of_a_64_bit_machine(tmp_path):
    """The same function, computed as each machine does. memcpy of more than 4 GB must not be cut to its low 32 bits."""
    source, got = single(tmp_path, SIZES), {}
    for bits in (32, 64):
        run = sandbox.Runner(build.compile_c(extract.make(extract.Source(source.path, bits=bits), "sizes")["c"]))
        for text in (b"a", b"b", b"c", b"d", b"e", b"f", b"g99999999999", b"h", b"z"):
            o = run.run(bytes([len(text)]) + text, 4096)
            got[bits, chr(text[0])] = None if o.trapped else int.from_bytes(o.output[:bits // 8], "little", signed=True)
    assert [got[32, x] for x in "abcdefgz"] == [(2**31 - 1) // 3, (2**32 - 1) // 7, (2**32 - 1) // 9, (2**31 - 1) // 5 + (2**31 - 1) // 2, 4, 0, 2**31 - 1, 32]
    assert [got[64, x] for x in "abcdefgz"] == [(2**63 - 1) // 3, (2**64 - 1) // 7, (2**64 - 1) // 9, (2**63 - 1) // 5 + (2**63 - 1) // 2, 8, 1, 99999999999, 64 << 33]
    assert (got[32, "h"], got[64, "h"]) == (ord("h"), None)


def test_only_long_becomes_wider():
    c = """long a = 5L, b = 0xFFul; long long c = 7LL; long double d = 1.0L; unsigned long int e = 3e2L; /* long */ char *f = "long 5L"; int g = 'l'; double h = 2.L; int belong = sizeof(long);"""
    assert extract.wide(c) == """long long a = 5LL, b = 0xFFull; long long c = 7LL; long double d = 1.0L; unsigned long long int e = 3e2L; /* long */ char *f = "long 5L"; int g = 'l'; double h = 2.L; int belong = (unsigned long long)sizeof(long long);"""


def test_a_size_that_64_bits_do_not_fix_is_named(tmp_path):
    source = single(tmp_path, "struct node { struct node *next; int v; };\nint room(const char *s) { return s[0] ? (int)sizeof(struct node) + s[0] : s[1] + 7; }")
    named = {bits: [w for w in extract.make(extract.Source(source.path, bits=bits), "room")["interface"] if "sizeof" in w] for bits in (32, 64)}
    assert named == {32: [], 64: ["sizeof something with pointers: as on a 32-bit machine"]}


def test_the_command_writes_a_job(tmp_path):
    single(tmp_path, "static int skip(const char *s) { int n = 0; while (s[n] == ' ') n++; return n; }\nint indent(const char *s) { return 4 * skip(s); }")
    r = subprocess.run([sys.executable, "-m", "quench", "extract", str(tmp_path / "a.c"), "indent", "--example", "   x", "-o", str(tmp_path / "out")],
                       capture_output=True, text=True, cwd=ROOT, timeout=120)
    assert r.returncode == 0, r.stderr
    assert "indent with 1 function it calls" in r.stdout
    examples = job.load_examples((tmp_path / "out/examples.txt").read_text())
    c = (tmp_path / "out/job.c").read_text()
    assert examples[0][0].startswith(b"\x04   x") and re.search(r"\bskip\(", c)
    assert sandbox.Runner(build.compile_c(c)).run(*examples[0]).output[:4] == (12).to_bytes(4, "little")


def test_examples_go_to_the_inputs_and_not_to_a_buffer_in_front_of_them(tmp_path):
    source = single(tmp_path, "int both(char *out, const char *a, const char *b) { int n = 0; while (a[n] && a[n] == b[n]) { out[n] = a[n]; n++; } return n; }")
    made = extract.make(source, "both", ((b"same", b"sample"),))
    assert answer(made).output[:4] == (3).to_bytes(4, "little")
    with pytest.raises(extract.Unsupported, match="takes 2"):
        extract.make(source, "both", ((b"1", b"2", b"3"),))


@pytest.mark.parametrize("name, size, slips", [
    ("signature", 64, ((">= 0x80", ">= 0x81"), ("i < 31", "i < 32"), ("(end - 2)", "(end - 1)"))),
    ("keccak", 200, (("0x0000000000008082", "0x0000000000008083"), ("(i + 4) % 5", "(i + 3) % 5"), ("[0, 1, 62", "[0, 1, 61"))),
    ("sha256", 96, (("rotate_right(17)", "rotate_right(16)"), ("(!e & g)", "(e & g)"), ("(j + 9) & 15", "(j + 8) & 15"))),
    ("blake2b", 224, (("rotate_right(63)", "rotate_right(62)"), ("(i + 3) % 4 + 12", "(i + 2) % 4 + 12"), ("^ v[i + 8]", "")))])
def test_wallet_functions_are_proven_for_every_input(name, size, slips):
    """examples/trezor: their inputs always have the same size, so these proofs leave nothing out."""
    d = ROOT / "examples/trezor" / name
    c, rust, cases = (d / "job.c").read_text(), (d / "job.rs").read_text(), job.load_examples((d / "examples.txt").read_text())
    c_wasm, rust_wasm = build.compile_c(c), build.compile_rust(rust)
    [row] = prove.check_all(c_wasm, rust_wasm, zlib.decompress((d / "proof.qp.z").read_bytes()))
    assert row["bytes"] == size == len(cases[0][0])
    assert sandbox.Runner(c_wasm).run(*cases[0]).rc >= 32 and job.run_tests(c, rust, cases)[1] is None
    for right, wrong in slips:
        assert rust.count(right) == 1 and job.run_tests(c, rust.replace(right, wrong), cases)[1]


def test_the_proven_hash_makes_the_checksum_of_a_tao_address():
    """BLAKE2b is what Bittensor's chain is built on. The Rust in examples/trezor/blake2b, on the address of our own subnet's key."""
    run, start = sandbox.Runner(build.compile_rust((ROOT / "examples/trezor/blake2b/job.rs").read_text())), hashlib.blake2b
    address, letters, number = "5D7GAVByMkQX7e8gipDp7dNP3ruERRPSYQrzgWBdnLG7o6vZ", "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz", 0
    for c in address:
        number = number * 58 + letters.index(c)
    raw = number.to_bytes(35, "big")
    text = b"SS58PRE" + raw[:33]
    state = [0x6a09e667f3bcc908 ^ 0x01010040, 0xbb67ae8584caa73b, 0x3c6ef372fe94f82b, 0xa54ff53a5f1d36f1,
             0x510e527fade682d1, 0x9b05688c2b3e6c1f, 0x1f83d9abfb41bd6b, 0x5be0cd19137e2179, len(text), 0, 2**64 - 1, 0]
    digest = run.run(b"".join(w.to_bytes(8, "little") for w in state) + text.ljust(128, b"\0"), 64).output[:64]
    assert digest == start(text).digest() and digest[:2] == raw[33:]


@pytest.mark.parametrize("right,wrong", [("version == 0 { Encoding::Bech32 }", "version <= 16 { Encoding::Bech32 }"), ("bits >= 5 ||", "bits >= 8 ||"),
                                         ("(2..=40)", "(1..=40)"), ("is_ascii_uppercase) {", "is_ascii_control) {"), ("0x2bc830a3 =>", "0x2bc830a2 =>")])
def test_the_wallet_example_holds_and_one_slip_in_it_shows(right, wrong):
    """examples/trezor/address: the decoder that says who gets the bitcoin, tested with the official vectors of BIP 173 and BIP 350."""
    c, rust, examples = ((ROOT / "examples/trezor/address" / f).read_text() for f in ("job.c", "job.rs", "examples.txt"))
    cases = job.hidden_tests(c, job.load_examples(examples), "example", 400)
    gate, fail = job.run_tests(c, rust, cases)
    assert gate.code == judge.ACCEPTED and fail is None
    assert rust.count(right) == 1 and job.run_tests(c, rust.replace(right, wrong), cases)[1]


@pytest.mark.parametrize("name", ["parser", "escape"])
def test_the_cjson_example_holds(name):
    """examples/cjson: two jobs taken out of cJSON, with safe Rust for both and a proof for the second."""
    d = ROOT / "examples/cjson" / name
    c, rust, examples = (d / "job.c").read_text(), (d / "job.rs").read_text(), job.load_examples((d / "examples.txt").read_text())
    gate, fail = job.run_tests(c, rust, job.hidden_tests(c, examples, "example", 2000))
    assert gate.code == judge.ACCEPTED and fail is None
    wrong = rust.replace("0x3FF) << 10", "0x3FF) << 9")  # one slip in a surrogate pair, and it shows
    assert wrong != rust and job.run_tests(c, wrong, job.hidden_tests(c, examples, "example", 2000))[1]
    if (d / "proof.qp.z").exists():
        [row] = prove.check_all(build.compile_c(c), build.compile_rust(rust), zlib.decompress((d / "proof.qp.z").read_bytes()))
        assert row["bytes"] == 32
