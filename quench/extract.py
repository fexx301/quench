"""Turn one function of a real C project into a job: a single C file with the byte-buffer interface, and example inputs.

  python -m quench extract src/packet.c parse_header [--bits 64] [--example TEXT ...] -o jobs/parse_header

clang parses the file. The function, everything it needs from the project, and a harness built from its parameter types become
one file that compiles alone. The harness reads each argument from the input bytes and writes everything the caller could see
afterwards to the output: the result, changed buffers and structs, and where returned pointers point.

What it understands: integers, enums and floating point; byte buffers with or without a length; a pointer with an `end` pointer; a
pointer to such a pointer (a cursor); numbers and arrays of them by pointer; structs of all of these, by pointer or by value;
results that are numbers, structs, or pointers into the arguments or to text. Callbacks and links to objects it cannot build are
left empty and named as such: a function that needs them fails its checks instead of becoming a job. Not unions, files or variable
arguments. Everything is built for a 32-bit machine. With --bits 64 the same build computes with the sizes of a 64-bit one. scripts/unseen.py holds the older, narrower rules and stays as it was, because a published test set was drawn with it.
"""
from __future__ import annotations

import bisect
import collections
import itertools
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import build

BUFFER, CELLS = 1024, 64          # room behind a byte pointer, and behind a pointer to numbers. Writing into the last half traps
MAX_OBJECTS, MAX_FIELDS, MAX_TYPES = 24, 300, 40   # beyond these, what structs lead to is left empty or not compared, and named as such
CHANGED = -77
LENGTH = re.compile(r"(^|_)(n|l|len|length|size|sz|count|cnt|num|nbytes?|bytes|cap|capacity|avail|remaining)$|(len|length|size|count)$", re.I)
END = re.compile(r"(^|_)(end|e|limit|lim|last|stop|eof|top)$|end$", re.I)
KINDS = {"_Bool": (1, False), "bool": (1, False), "char": (1, True), "signed char": (1, True), "unsigned char": (1, False), "short": (2, True),
         "unsigned short": (2, False), "int": (4, True), "unsigned int": (4, False), "long": (4, True), "unsigned long": (4, False),
         "long long": (8, True), "unsigned long long": (8, False)}
BYTES = {"char", "signed char", "unsigned char"}
# For --bits 64, what the headers and every #if of a project see. The compiler itself stays the same.
MACHINE_64 = {**{f"__{x}_MAX__": "9223372036854775807L" for x in ("LONG", "PTRDIFF", "INTPTR")}, **{f"__{x}_MAX__": "18446744073709551615UL" for x in ("SIZE", "UINTPTR")},
              **{f"__SIZEOF_{x}__": "8" for x in ("LONG", "POINTER", "SIZE_T", "PTRDIFF_T")}, **{f"__{x}_WIDTH__": "64" for x in ("LONG", "SIZE", "PTRDIFF", "INTPTR", "UINTPTR", "POINTER")},
              "__LP64__": "1", "_LP64": "1"}
LIMITS_64 = "".join(f"#undef {k}\n#define {k} {v}\n" for k, v in {  # stdint.h has these as fixed numbers
    "SIZE_MAX": "__SIZE_MAX__", "UINTPTR_MAX": "__UINTPTR_MAX__", "INTPTR_MAX": "__INTPTR_MAX__", "INTPTR_MIN": "(-__INTPTR_MAX__ - 1)",
    "PTRDIFF_MAX": "__PTRDIFF_MAX__", "PTRDIFF_MIN": "(-__PTRDIFF_MAX__ - 1)"}.items())
WIDE = re.compile(r"""  "(?:\\.|[^"\\])*" | '(?:\\.|[^'\\])*' | /\*.*?\*/ | //[^\n]*
  | \b0[xX][\da-fA-F.]+[pP][+-]?\d+[fFlL]? | (?:\b\d+\.\d*|\.\d+|\b\d+(?=[eE]))(?:[eE][+-]?\d+)?[fFlL]?
  | (?P<number>\b(?:0[xX][\da-fA-F]+|\d+)[uUlL]*\b) | \blong\s+(?:long|double)\b | (?P<long>\blong\b) | (?P<most>\b__LONG_MAX__\b)
  | (?P<size>\b(?:sizeof|_Alignof|__alignof__|__alignof|__builtin_offsetof)\b) """, re.X | re.S)
HEAD_64 = """/* This C computes as on a 64-bit machine: long, size_t and their kin have 64 bits. Only pointers stay short. */
typedef unsigned long long q_size_t, q_uintptr_t;
typedef long long q_ptrdiff_t, q_intptr_t;
static inline size_t q_fit(q_size_t n) { if (n >> 32) __builtin_trap(); return (size_t)n; }
#define memcpy(d, s, n) memcpy(d, s, q_fit(n))
#define memmove(d, s, n) memmove(d, s, q_fit(n))
#define memset(d, c, n) memset(d, c, q_fit(n))
#define memcmp(a, b, n) memcmp(a, b, q_fit(n))
#define strnlen(s, n) strnlen(s, q_fit(n))
#define size_t q_size_t
#define uintptr_t q_uintptr_t
#define ptrdiff_t q_ptrdiff_t
#define intptr_t q_intptr_t
"""
ASIDE = re.compile(r"(^|/)(tests?|examples?|fuzz\w*|bench\w*|demos?|node_modules|\.git)(/|$)", re.I)  # not the library itself
UNNAMED = re.compile(r"(?:struct|union) \((?:unnamed|anonymous)[^)]*\)(?:\[(\d+)\])?")
PROVIDED = {"memcpy", "memmove", "memset", "memcmp", "strnlen"}  # c_adapter.py supplies these with <string.h>
# what a job may call of the C library, by name: the block of libc.c that defines it
LIBRARY = {name: block for block in Path(__file__).with_name("libc.c").read_text().split("\n\n")
           for name in re.findall(r"^(?!static\b)[A-Za-z_][\w *]*?[ *](\w+)(?:\(| =|;)", block, re.M)}
CALLS = {name: set(re.findall(r"\w+", re.sub(r"/\*.*?\*/", "", block, flags=re.S))) & set(LIBRARY) for name, block in LIBRARY.items()}
RUNTIME = """
static const uint8_t *q_in;
static uint32_t q_left;
static uint64_t q_int(int bytes) { uint64_t v = 0; for (int i = 0; i < bytes; i++) if (q_left) { v |= (uint64_t)*q_in++ << 8 * i; q_left--; } return v; }
static uint32_t q_bytes(uint8_t *b) { uint32_t n = (uint32_t)q_int(1) % 129; if (n > q_left) n = q_left; for (uint32_t i = 0; i < n; i++) b[i] = q_in[i]; q_in += n; q_left -= n; return n; }
/* The answer: 4,000 bytes as they are, and a checksum of what does not fit. */
static uint8_t *q_out;
static uint32_t q_w, q_h = 2166136261u;
static void q_put(uint8_t b) { if (q_w < 4000) q_out[q_w++] = b; else q_h = (q_h ^ b) * 16777619u; }
static void q_num(uint64_t v, int bytes) { for (int i = 0; i < bytes; i++) q_put((uint8_t)(v >> 8 * i)); }
static __attribute__((unused)) void q_real(double v) { uint64_t u = ~0ull; if (v == v) memcpy(&u, &v, 8); q_num(u, 8); }
static __attribute__((unused)) void q_mem(const void *p, uint32_t size) { const uint8_t *b = p; while (size && !b[size - 1]) size--; q_num(size, 2); for (uint32_t i = 0; i < size; i++) q_put(b[i]); }
/* Each object once: 0 for none, its number if it was written before, or 255 in front of a new one. */
static __attribute__((unused)) int q_new(const void *p) {
    static const void *seen[250];
    static int n;
    if (!p) { q_put(0); return 0; }
    for (int i = 0; i < n; i++) if (seen[i] == p) { q_put((uint8_t)(i + 1)); return 0; }
    if (n == 250) { q_put(254); return 0; }
    seen[n++] = p;
    q_put(255);
    return 1;
}
"""
# Where a pointer points: nowhere, an offset into an argument, or the text it leads to.
WHERE = """static void q_ptr(const void *v) {
    static const uint8_t *const from[] = {%s};
    const uint8_t *p = v;
    if (!p) { q_put(0); return; }
    for (int i = 0; from[i]; i++) if (p >= from[i] && p < from[i] + %d) { q_put((uint8_t)(i + 1)); q_num((uint64_t)(p - from[i]), 2); return; }
    uint32_t n = 0;
    while (n < %d && p[n]) n++;
    q_put(255);
    q_mem(p, n);
}"""


class Unsupported(ValueError):
    """Why this function cannot be a job yet, in words for its owner."""


def wide(c: str) -> str:
    """The same C with `long` and what sizeof gives written out as 64 bits, so that our 32-bit build computes like a 64-bit machine."""
    def put(m):
        if m["long"]:
            return "long long"
        if m["size"]:
            return f"(unsigned long long){m[0]}"
        if m["most"]:
            return "__LONG_LONG_MAX__"
        return re.sub(r"(?<![lL])[lL](?![lL])", lambda x: x[0] * 2, m[0]) if m["number"] else m[0]
    return WIDE.sub(put, c)


def narrow(c: str) -> bool:
    """Whether this C names a `long`, which has 32 bits in our build and 64 on most machines."""
    return any(m["long"] for m in WIDE.finditer(c))


def bare(q: str) -> str:
    q = re.sub(r"\b(const|volatile|restrict|__restrict|register|_Atomic)\b", " ", q)
    return re.sub(r"\s+", " ", re.sub(r"\s*\*\s*", " *", q)).strip()


class Project:
    """Where functions and tables are defined, for code that leaves its file. Files are parsed when first needed."""

    def __init__(self, root: Path, include: list[Path] = (), bits: int = 32):
        root, self.bits = root.resolve(), bits
        own = lambda f: not ASIDE.search(f.relative_to(root).parent.as_posix())
        headers = {d for h in root.rglob("*.h") if own(h) for d in (h.parent, h.parent.parent) if d.is_relative_to(root)}
        self.include, self.parsed, self.where = [*include, *sorted(headers)], {}, collections.defaultdict(set)
        for f in sorted(root.rglob("*.c")):
            if f.stat().st_size < 2**20 and own(f):
                text = f.read_text(errors="replace")
                for m in re.finditer(r"\b\w+[ \t]*\([^;{}]*\)\s*\{", text):  # MACRO(type) name(arguments) {
                    depth = 0
                    for token in re.findall(r"\w+(?=[ \t]*\()|[()]", m[0]):
                        depth += {"(": 1, ")": -1}.get(token, 0)
                        if not depth and token != ")":
                            self.where[token].add(f)
                for name in re.findall(r"^(?!static\b|extern\b|typedef\b)[A-Za-z_][\w \t*]*?\b(\w+)\s*(?:\[[^\]]*\]\s*)*[=;]", text, re.M):
                    self.where[name].add(f)

    def file(self, path: Path) -> "Source":
        path = Path(path).resolve()
        if path not in self.parsed:
            self.parsed[path] = Source(path, self.include, self, self.bits)
        return self.parsed[path]

    def owner(self, name: str) -> "tuple[Source, dict] | None":
        """The one file that defines it, with the definition. Two candidates usually mean two builds, and guessing would be wrong."""
        found = []
        for f in sorted(self.where.get(name, ()))[:12]:
            d = self.file(f).defined(name)
            if d and d.get("storageClass") != "static":
                found.append((self.file(f), d))
        return found[0] if len(found) == 1 else None


class Source:
    """One parsed C file."""

    def __init__(self, path: Path, include: list[Path] = (), project: Project | None = None, bits: int = 32):
        self.path, self.project, self.bits = path, project, bits
        self.kinds = KINDS if bits == 32 else {**KINDS, "long": (8, True), "unsigned long": (8, False)}
        zig = Path(build._zig_cc()[0])
        with tempfile.TemporaryDirectory() as t:
            env, stubs = {**os.environ, "ZIG_LOCAL_CACHE_DIR": t}, Path(t, "stubs")
            stubs.mkdir()
            flags = [x for d in include for x in ("-I", str(d))] + ["-include", "stdint.h"]
            flags += [f"-DHAVE_{h}_H=1" for h in ("STDINT", "INTTYPES", "STDDEF", "STDLIB", "STDIO", "STRING", "STRINGS", "CTYPE", "LIMITS", "MEMORY", "ERRNO", "SYS_TYPES")]
            flags += [f"-D_WASI_EMULATED_{x}" for x in ("SIGNAL", "MMAN", "PROCESS_CLOCKS", "GETPID")]  # lets those headers be read; calling into them is refused
            if bits == 64:
                Path(t, "limits_64.h").write_text(LIMITS_64)
                flags += [x for k, v in MACHINE_64.items() for x in (f"-U{k}", f"-D{k}={v}")] + ["-U__ILP32__", "-U_ILP32", "-include", f"{t}/limits_64.h"]
            for _ in range(60):  # headers a project's own build would write, or that are missing here, count as empty
                r = subprocess.run([str(zig), "cc", "--target=wasm32-wasi", "-E", "-P", "-w", "-I", str(path.parent), *flags, "-idirafter", str(stubs), str(path)],
                                   capture_output=True, timeout=60, env=env, cwd=t)
                missing = re.search(rb"fatal error: '([\w./+-]+)' file not found", r.stderr)
                if not missing or b".." in missing[1] or missing[1].startswith(b"/"):
                    break
                stub = stubs / missing[1].decode()
                stub.parent.mkdir(parents=True, exist_ok=True)
                stub.touch()
            if not r.stdout.strip():
                raise Unsupported("the file does not preprocess: " + r.stderr.decode(errors="replace")[-300:])
            # one byte per character, so clang's byte offsets index this text
            self.text = "\n".join(x for x in r.stdout.decode("latin-1").split("\n") if not x.lstrip().startswith("#")) + "\n"
            Path(t, "x.c").write_bytes(self.text.encode("latin-1"))
            # errors elsewhere in the file are fine: the chosen function must still compile alone
            r = subprocess.run([str(zig), "clang", "--target=wasm32-wasi", "-isystem", str(zig.parent / "lib/include"), "-w", "-ferror-limit=0", "-fsyntax-only",
                                "-Xclang", "-ast-dump=json", "x.c"], capture_output=True, timeout=120, cwd=t)
        sys.setrecursionlimit(max(20_000, sys.getrecursionlimit()))
        try:
            ast = json.loads(r.stdout.decode("utf-8", "replace"))
        except ValueError:
            raise Unsupported("clang could not parse the file") from None
        decls = [d for d in ast["inner"] if all(d.get("range", {}).get(k, {}).get("offset") is not None for k in ("begin", "end"))]
        self.span = {d["id"]: (d["range"]["begin"]["offset"], d["range"]["end"]["offset"] + d["range"]["end"]["tokLen"]) for d in decls}
        self.by_id, self.by_name, self.types, self.records, self.enumerators = {}, collections.defaultdict(list), {}, {}, {}
        for d in decls:
            self.by_id[d["id"]] = d
            for x in d.get("inner", []) if d["kind"] == "EnumDecl" else []:
                self.by_id[x["id"]] = self.enumerators[x.get("name")] = d
            if d.get("name"):
                self.by_name[d["name"]].append(d)
            if d["kind"] == "RecordDecl" and d.get("completeDefinition") and d.get("name"):
                self.records[f"{d['tagUsed']} {d['name']}"] = d
        for d in decls:
            if d["kind"] == "TypedefDecl":
                self.types[d["name"]] = d["type"]["qualType"]
                target = self.by_id.get((d.get("inner") or [{}])[0].get("decl", {}).get("id"), {})
                if target.get("kind") == "RecordDecl" and target.get("completeDefinition"):
                    self.records.setdefault(d["type"]["qualType"], target)
        self.bodies = {d["name"]: d for d in decls if d["kind"] == "FunctionDecl" and any(x["kind"] == "CompoundStmt" for x in d.get("inner", []))}
        self.variables = {d["name"]: d for d in decls if d["kind"] == "VarDecl" and (d.get("init") or d.get("storageClass") != "extern")}
        named = sorted((self.span[d["id"]], d["id"]) for d in decls if d["kind"] in ("TypedefDecl", "VarDecl"))
        self.within = {}  # `typedef enum { A, B } name;` and `extern struct s { … } table[];` are one text, whichever half is asked for
        for d in decls:
            if d["kind"] in ("EnumDecl", "RecordDecl"):
                a, b = self.span[d["id"]]
                k = bisect.bisect_right(named, ((a, len(self.text)), "~")) - 1
                if k >= 0 and named[k][0][0] <= a and b <= named[k][0][1]:
                    self.within[d["id"]] = self.by_id[named[k][1]]

    def defined(self, name: str) -> dict | None:
        return self.bodies.get(name) or self.variables.get(name)

    def resolve(self, q: str):
        """('int', bytes, signed, spelling) | ('float', bytes) | ('byte',) | ('struct', decl, spelling) | ('ptr', pointee, const) | ('array', element, n) | None"""
        q = q.strip()
        for _ in range(16):
            if m := re.fullmatch(r"(.*?)\s*\[(\d+)\]((?:\[\d+\])*)", q):
                return "array", m[1] + m[3], int(m[2])
            if m := re.fullmatch(r"(.*)\*\s*(?:const|volatile|restrict|__restrict|\s)*", q):
                return None if "(" in q else ("ptr", m[1].strip(), bool(re.search(r"\bconst\b", m[1].split("*")[-1] if m[1].rstrip().endswith("*") else m[1])))
            b = bare(q)
            if "(" in b and not UNNAMED.match(b) and "unnamed" not in b:
                return None
            if b in BYTES:
                return ("byte",)
            if b in self.kinds:
                return "int", *self.kinds[b], b
            if b in ("float", "double"):
                return "float", 4 if b == "float" else 8
            if b.startswith("enum "):
                return "int", 4, True, "enum"
            if b in self.records:
                return "struct", self.records[b], q
            if b not in self.types or self.types[b] == q:
                return None
            const = "const " if re.search(r"\bconst\b", q) else ""
            q = const + self.types[b]
        return None

    def signature(self, q: str) -> str:
        """The shape of a callback type: its result and arguments as p(ointer), i(nteger of four bytes), l(ong one of 64 bits), v(oid) or ?."""
        for _ in range(16):
            if m := re.fullmatch(r"(.+?)\(\*(?:const)?\)\(([^()]*)\)", q):
                def shape(x: str) -> str:
                    t = self.resolve(x)
                    return "v" if bare(x) == "void" else "p" if "*" in x or t and t[0] == "ptr" or self.is_pointer(x) else \
                        "i" if t and t[0] == "int" and t[1] == 4 else "l" if t and t[0] == "int" and t[1] == 8 and self.bits == 64 else "?"
                return shape(m[1]) + ":" + "".join(shape(x) for x in m[2].split(","))
            q = self.types.get(bare(q), "")
        return ""

    def with_pointers(self, q: str, depth: int = 0) -> bool:
        """Whether something of this type has another size on a 64-bit machine because of the pointers in it."""
        t = self.resolve(q)
        if t is None:
            return "*" in q or "(" in q or self.is_pointer(q)
        return t[0] == "ptr" or t[0] == "array" and self.with_pointers(t[1], depth) or t[0] == "struct" and depth < 6 and \
            any(self.with_pointers(x["type"]["qualType"], depth + 1) for x in t[1].get("inner", []) if x["kind"] == "FieldDecl")

    def is_pointer(self, q: str) -> bool:
        """Whether a name stands for some pointer, such as a callback type."""
        for _ in range(16):
            if "*" in q:
                return True
            q = self.types.get(bare(q), "")
            if not q:
                return False
        return False

    def closure(self, d: dict, abroad: dict) -> tuple[dict, set]:
        """The definition and everything it uses from this file, and the library functions it calls. What other files define goes
        into `abroad`, by name."""
        need, queue, library = {}, [d], set()
        while queue:
            x = queue.pop()
            if x["id"] in need:
                continue
            name = x.get("name", "")
            if x["kind"] in ("FunctionDecl", "VarDecl") and x["id"] != d["id"]:
                if home := self.defined(name):
                    queue.append(home)  # it may come after its first use, so a declaration before that stays too
                elif name in LIBRARY or name in PROVIDED:
                    library.add(name)
                    continue
                elif name.startswith("__builtin_"):
                    continue
                elif self.project and (found := self.project.owner(name)):
                    abroad[name] = found
                else:
                    raise Unsupported(f"it {'calls' if x['kind'] == 'FunctionDecl' else 'uses'} {name}, which is not in this {'project' if self.project else 'file'}")
            need[x["id"]] = x
            ids, words = set(), set()
            _references(x, ids, words)
            if any((self.resolve(q) or ())[:3] == ("int", 8, True) for q in _products(x)):
                library.add("__multi3")
            queue += [self.by_id[i] for i in ids if i in self.by_id]
            queue += [y for w in words for y in self.by_name[w] if y["kind"] in ("TypedefDecl", "RecordDecl", "EnumDecl")]
            queue += [self.within[x["id"]]] if x["id"] in self.within else []
            a, b = self.span.get(x["id"], (0, 0))  # an enum constant that is only the size of an array is not in clang's tree
            queue += [self.enumerators[w] for w in set(re.findall(r"[A-Za-z_]\w*", self.text[a:b])) & self.enumerators.keys()]
        return need, library

    def pieces(self, need: dict) -> list[str]:
        """The text of these declarations, in file order, each once."""
        joined, last = [], -1
        for a, b in sorted(self.span[i] for i in need if i in self.span):
            if a >= last:
                joined.append([a, b])
            else:
                joined[-1][1] = max(joined[-1][1], b)
            last = joined[-1][1]
        out = []
        for a, b in joined:
            chunk = re.sub(r"\n\s*\n+", "\n", self.text[a:b].strip())
            if not chunk.endswith("}") or re.match(r"(typedef|struct|enum|union)\b", chunk) or "=" in chunk.split("{")[0]:
                chunk += ";"
            out.append(chunk)
        return out

    def everything(self, d: dict) -> tuple[list[str], set, list[str], list, dict]:
        """Source pieces from every file involved, library functions, the names of all functions, the constants they contain, and the
        global variables they change, with the type of those in this file."""
        abroad: dict[str, tuple[Source, dict]] = {}
        self.measured = False  # it takes the size of something with pointers in it
        parts, library, functions, constants, written, state, done = [], set(), set(), set(), set(), {}, set()
        todo = [(self, d)]
        while todo:
            home, x = todo.pop()
            need, more = home.closure(x, abroad)
            library |= more
            parts.insert(0, home.pieces(need))
            for y in need.values():
                if y["kind"] == "FunctionDecl":
                    functions.add(y["name"])
                    _constants(y, constants)
                    _written(y, written)
                    self.measured |= home.bits == 64 and any(home.with_pointers(q) for q in _sizes(y))
                    state |= {f"{x['name']} in {y['name']}()": None for x in _statics(y)}
                elif y["kind"] == "VarDecl" and not re.search(r"\bconst\b", y["type"]["qualType"].split("[")[0].split("*")[-1]):
                    state[y["name"]] = y["type"]["qualType"] if home is self else None
            todo += [abroad[n] for n in abroad if n not in done]
            done |= set(abroad)
            if len(done) > 60:
                raise Unsupported("it reaches too much of the project")
        out, seen, defined = [], set(), {}
        for chunk in (c for part in parts for c in part):
            flat = re.sub(r"\s+", " ", re.sub(r"__attribute__\s*\(\(.*?\)\)", "", chunk, flags=re.S))
            if flat in seen:
                continue
            seen.add(flat)
            for name in re.findall(r"^(?:typedef )?(?:struct|union|enum) (\w+) \{", flat) + re.findall(r"\} (\w+);$", flat) + re.findall(r"\b(\w+) ?\([^;{}]*\) \{", flat[:400])[:1]:
                if defined.setdefault(name, flat) != flat:
                    raise Unsupported(f"two files define {name} differently")
            out.append(chunk)
        return out, library, sorted(functions), sorted(constants, key=repr), {k: q for k, q in sorted(state.items()) if k in written or q and "[" in q or k.endswith("()")}

    def job(self, name: str, links: bool = True, texts: tuple = ()) -> dict:
        """The C of a job, inputs to choose examples from, and what the harness does with each argument. `twin` is the same job with
        junk around every object: where its answers differ, the C looks at memory that is not its own. `links` also builds the
        objects that structs point to. `texts` are examples that must be among the inputs, each a tuple with one text per const buffer."""
        d = self.bodies.get(name)
        if d is None:
            raise Unsupported(f"no definition of {name}() in this file")
        chunks, library, functions, constants, state = self.everything(d)
        harness = Harness(self, d, state, links)
        if "errno" in library:
            harness.show.append("q_num((uint64_t)(errno), 4);")
            harness.words.append("errno: compared")
        library |= harness.library
        while more := set().union(*(CALLS.get(x, ()) for x in library)) - library:
            library |= more
        blocks = [b for b in dict.fromkeys(LIBRARY.values()) if any(LIBRARY.get(n) is b for n in library)]
        head, own = "#include <stddef.h>\n#include <string.h>\n", "\n".join(re.sub(r"^/\*.*?\*/\n", "", b.strip(), flags=re.S) for b in blocks) + "\n"
        body = own + "".join(chunk + "\n" for chunk in chunks)
        c, twin = (body + harness.write(name, padded, heap="malloc" in library) for padded in (False, True))
        c, twin = (head + HEAD_64 + wide(x) if self.bits == 64 else head + x for x in (c, twin))
        if self.measured:
            harness.words.append("sizeof something with pointers: as on a 32-bit machine")
        if not c.isascii():
            raise Unsupported("the source is not plain ASCII")
        if any("dropped" in b for b in blocks):
            harness.words.append("printing: dropped")
        return dict(c=c, twin=twin, inputs=harness.inputs(name, constants, texts), linked=harness.linked, interface=harness.words, functions=functions)


def _statics(n):
    """The variables inside a function that keep their value between calls."""
    if n.get("storageClass") == "static" and n["kind"] == "VarDecl" and not re.search(r"\bconst\b", n["type"]["qualType"]):
        yield n
    for x in n.get("inner", []):
        if x.get("kind"):
            yield from _statics(x)


def _sizes(n):
    """The types whose size a function takes."""
    if n["kind"] == "UnaryExprOrTypeTraitExpr" and n.get("name") == "sizeof":
        yield (n.get("argType") or n["inner"][0].get("type", {})).get("qualType", "int")
    for x in n.get("inner", []):
        if x.get("kind"):
            yield from _sizes(x)


def _written(n, found: set) -> None:
    """The variables a function assigns to, steps, or lets others change through their address."""
    if n.get("opcode") in ("=", "++", "--", "&") or n["kind"] == "CompoundAssignOperator":
        x = n["inner"][0]
        while x.get("kind") != "DeclRefExpr" and x.get("inner"):
            x = x["inner"][0]
        found.add(x.get("referencedDecl", {}).get("name"))
    for x in n.get("inner", []):
        if x.get("kind") and not (x.get("opcode") == "&" and n["kind"] == "ImplicitCastExpr" and n["type"]["qualType"].startswith("const ")):
            _written(x, found)


def _products(n):
    """The types of the multiplications in a function."""
    if n.get("opcode") in ("*", "*=") and n["kind"] != "UnaryOperator":
        yield (n.get("computeResultType") or n["type"])["qualType"]
    for x in n.get("inner", []):
        yield from _products(x)


def _constants(n, found: set) -> None:
    """The characters, numbers and texts a function compares with or writes: what its inputs should contain."""
    if n["kind"] in ("CharacterLiteral", "IntegerLiteral"):
        v = int(n["value"])
        found.add(v if n["kind"] == "IntegerLiteral" else bytes([v & 255]))
    elif n["kind"] == "StringLiteral" and 2 < len(n.get("value", "")) < 40:
        found.add(re.sub(rb"\\([nrt\\\"'])", lambda m: {b"n": b"\n", b"r": b"\r", b"t": b"\t"}.get(m[1], m[1]), n["value"][1:-1].encode("latin-1", "replace")))
    for x in n.get("inner", []):
        if x.get("kind"):
            _constants(x, found)


def _references(n, ids, words):
    for key in ("referencedDecl", "decl", "ownedTagDecl", "typedefDecl"):
        if isinstance(n.get(key), dict) and n[key].get("id"):
            ids.add(n[key]["id"])
    for key in ("type", "argType", "computeLHSType", "computeResultType"):
        if isinstance(n.get(key), dict):
            words.update(re.findall(r"[A-Za-z_]\w*", n[key].get("qualType", "")))
    for x in n.get("inner", []):
        _references(x, ids, words)


class Harness:
    """C that builds the arguments from the input, calls the function, and writes down all that a caller can reach afterwards."""

    def __init__(self, source: Source, function: dict, state: dict, links: bool = True):
        self.source, self.links, self.linked = source, links, False
        self.fill, self.args, self.show, self.words = [], [], [], []
        self.plan: list[tuple] = []     # what the input holds, in order: ("bytes",) or ("bytes", "input") if const, ("int", size) ("few", size) ("place",) ("flag",)
        self.storage: list[str] = []    # static objects behind the pointers
        self.buffers: list[str] = []    # the byte buffers among them
        self.promised: list[str] = []   # objects the function says it will not change, which `twin` checks
        self.empty, self.unseen, self.path, self.library, self.writers = [], [], [], set(), {}
        params = [x for x in function.get("inner", []) if x["kind"] == "ParmVarDecl"]
        if function.get("variadic"):
            raise Unsupported("it takes variable arguments")
        if len(params) > 10:
            raise Unsupported("more than ten parameters")
        self.last = self.text = None  # (buffer or array, its length) for a length or an end pointer that follows, and the last input
        for i, p in enumerate(params):
            self.args.append(self.argument(f"q_a{i}", p["type"]["qualType"], p.get("name") or f"argument {i + 1}"))
        q = function["type"]["qualType"].split("(")[0].strip()
        self.call = "%s;"
        if bare(q) != "void":
            self.call = f"{q} r = %s;"
            self.show = self.value("r", q, "its result") + self.show
            self.words.append(f"result: {q}")
        for name, kept in state.items():
            if kept:
                self.show += self.value(name, kept, name)
                self.words.append(f"{name}: global that may change")
            else:
                self.unseen.append(name)
        for about, names in (("left empty", self.empty), ("not compared", self.unseen)):
            if names:
                self.words.append(f"{about}: " + ", ".join(dict.fromkeys(names)))
        if not self.show:
            raise Unsupported("nothing it does is visible to a caller")

    # --- arguments, from the input

    def number(self, q: str, t: tuple) -> str:
        """An expression that reads one number."""
        cast = "" if "(" in q else f"({bare(q)})"
        return f"{cast}((int32_t)q_int(4) / 64.0)" if t[0] == "float" else f"{cast}q_int({_read(t)})"

    def buffer(self, n: str, shown: bool) -> str:
        self.storage.append(f"uint8_t {n}[{BUFFER}]")
        self.fill.append(f"uint32_t {n}_n = q_bytes({n});")
        self.plan.append(("bytes",) if shown else ("bytes", "input"))
        self.buffers.append(n)
        if shown:
            self.show += [f"for (int i = {BUFFER // 2}; i < {BUFFER}; i++) if ({n}[i]) __builtin_trap();", f"q_mem({n}, {BUFFER // 2});"]
        else:
            self.promised.append(n)
        self.last = (n, f"{n}_n")
        return n

    def numbers(self, n: str, pointee: str, to: tuple, shown: bool, single: bool) -> str:
        """An array of numbers, or the one number that an `int *length` points to."""
        self.storage.append(f"{bare(pointee)} {n}[{CELLS}]")
        if single:
            self.plan.append(("int", 1))
            self.fill.append(f"{n}[0] = ({bare(pointee)})q_int(1);")
        else:
            self.plan.append(("few", _read(to)))
            self.fill.append(f"uint32_t {n}_n = (uint32_t)q_int(1) % 17; for (uint32_t i = 0; i < {n}_n; i++) {n}[i] = {self.number(pointee, to)};")
        if shown:
            self.show.append(f"for (int i = {CELLS // 2}; i < {CELLS}; i++) if ({n}[i] != 0) __builtin_trap();")
            self.show += [f"for (int i = 0; i < {CELLS // 2}; i++) q_real({n}[i]);" if to[0] == "float" else f"q_mem({n}, sizeof {n} / 2);"]
        else:
            self.promised.append(n)
        self.last = None if single else (n, f"{n}_n")
        return n

    def object(self, n: str, pointee: str, record: dict, shown: bool, depth: int) -> str:
        """A struct behind a pointer. Whatever the call does to its links, the object itself stays in view."""
        self.storage.append(f"{bare(pointee)} {n}")
        self.members(n, record, depth)
        if shown:
            self.show.append(f"if (q_new(&{n})) {self.writer(record, pointee)}(&{n});")
        else:
            self.promised.append(n)
        return n

    def callback(self, q: str, name: str) -> str:
        """An allocator gets a working one and a comparison gets an order of bytes. Anything else stays empty: a function that needs
        it traps and fails its checks."""
        shape, frees = self.source.signature(q), re.search(r"free|dealloc|release|destroy", name, re.I)
        n = "l" if self.source.bits == 64 else "i"  # shortcut: for --bits 64 only allocators that take size_t, write int versions when one is needed
        use = {f"p:{n}": "malloc", f"p:{n}{n}": "calloc", f"p:p{n}": "realloc" if "realloc" in name.lower() else "q_malloc", f"p:p{n}{n}": "q_calloc", f"p:pp{n}": "q_realloc",
               "v:p": "free" if frees else "", "v:pp": "q_free" if frees else "", "i:pp": "q_order"}.get(shape, "")
        if not use:
            self.empty.append(name)
            return "0"
        self.library.add(use)
        return f"({q}){use}" if "(" not in q else f"(void *){use}"

    def argument(self, n: str, q: str, name: str) -> str:
        """Set up one parameter and return the expression to pass."""
        t = self.source.resolve(q)
        if t is None:
            if "*" in q or "(" in q or self.source.is_pointer(q):
                return self.callback(q, name)
            raise Unsupported(f"parameter {name} has type {q}")
        if t[0] == "ptr":
            return self.pointer(n, q, t, name)
        if t[0] == "array":
            raise Unsupported(f"parameter {name} is an array type")
        if t[0] == "struct":
            self.storage.append(f"{bare(q)} {n}")
            self.members(n, t[1], depth=0)
        elif self.last and t[0] == "int" and t[1] >= 2 and LENGTH.search(name):
            length, self.last = self.last[1], None
            self.words.append(f"{name}: length")
            return f"({q}){length}"
        else:
            self.plan.append(("int", _read(t)))
            self.fill.append(f"{bare(q)} {n} = {self.number(q, t)};")
        self.words.append(f"{name}: {'struct' if t[0] == 'struct' else 'number'}")
        return n

    def pointer(self, n: str, q: str, t: tuple, name: str) -> str:
        _, pointee, const = t
        to = self.source.resolve(pointee)
        if bare(pointee) == "void" or to == ("byte",):
            if self.last and self.last[0] and const and END.search(name):
                self.words.append(f"{name}: end pointer")
                return f"({q})({self.last[0]} + {self.last[1]})"
            self.words.append(f"{name}: {'input' if const else 'buffer'}")
            self.text = n if const else self.text
            return f"({q}){self.buffer(n, shown=not const)}"
        if to is None or to[0] == "array":
            self.empty.append(name)
            return "0"
        if to[0] in ("int", "float"):
            single = not const and bool(LENGTH.search(name))
            self.words.append(f"{name}: {'number' if single else 'numbers'}")
            return self.numbers(n, pointee, to, not const, single)
        if to[0] == "struct":
            self.object(n, pointee, to[1], shown=not const, depth=0)
            self.last = (None, "1")  # a count that follows means this one object
            self.words.append(f"{name}: struct{'' if const else ' that may change'}")
            return f"&{n}"
        inner = self.source.resolve(to[1])
        self.storage.append(f"{re.sub(r'[*]\s*const$', '*', pointee)} {n}")
        if inner == ("byte",) or bare(to[1]) == "void":
            # f(const char *s, const char **end) starts in s. One that may be written through has a buffer of its own
            start = to[2] and (self.last and self.last[0] or self.text) or self.buffer(f"{n}_b", shown=not to[2])
            self.fill.append(f"{n} = ({pointee}){start};")
            self.words.append(f"{name}: cursor")
        else:
            if inner and inner[0] == "struct" and self.links:
                self.linked = True
                self.plan.append(("flag",))
                self.fill.append(f"if (q_int(1) & 7) {n} = &{self.object(f'{n}_o', to[1], inner[1], not to[2], 1)};")
            self.last = None
            self.words.append(f"{name}: pointer that may change")
        self.show += self.value(n, pointee, name)
        return f"&{n}"

    def members(self, at: str, record: dict, depth: int) -> None:
        if record.get("tagUsed") != "struct":
            if not self.plain(record):
                return self.empty.append(at.split(".")[-1])
            self.plan.append(("bytes",))
            return self.fill.append(f"{{ static uint8_t t[{BUFFER}]; q_bytes(t); memcpy(&{at}, t, sizeof {at} < 128 ? sizeof {at} : 128); }}")
        if depth > 5 or len(self.plan) > MAX_FIELDS:
            return self.empty.append(at.split(".")[-1])
        self.last, inline = None, None
        self.path.append(record["id"])
        for f in record.get("inner", []):
            if f["kind"] == "RecordDecl":
                inline = f
            elif f["kind"] == "FieldDecl":
                q, name = f["type"]["qualType"], f.get("name")
                if inline and (m := UNNAMED.fullmatch(q)) and (name or inline["tagUsed"] == "struct"):
                    for i in range(min(int(m[1] or 1), 8)):
                        self.members((f"{at}.{name}" if name else at) + (f"[{i}]" if m[1] else ""), inline, depth + 1)
                elif name:
                    self.member(f"{at}.{name}", q, name, depth, bitfield=bool(f.get("isBitfield")))
                else:
                    self.empty.append("an unnamed union")
        self.path.pop()
        self.last = None

    def plain(self, record: dict) -> bool:
        """Whether it holds numbers only."""
        def holds(q: str) -> bool:
            t = self.source.resolve(q)
            return bool(t) and (t[0] in ("int", "byte", "float") or t[0] == "array" and holds(t[1]) or t[0] == "struct" and self.plain(t[1]))
        inner = record.get("inner", [])
        return all(self.plain(x) for x in inner if x["kind"] == "RecordDecl" and x.get("completeDefinition")) and \
            all(holds(x["type"]["qualType"]) for x in inner if x["kind"] == "FieldDecl" and not UNNAMED.match(x["type"]["qualType"]))

    def member(self, at: str, q: str, name: str, depth: int, bitfield: bool) -> None:
        t = self.source.resolve(q)
        if t is None:
            if q.endswith("[]"):
                return self.empty.append(name)
            if "*" in q or ("(" in q and "unnamed" not in q) or self.source.is_pointer(q):
                f = self.callback(q, name)
                self.fill += [f"{at} = {f};"] if f != "0" else []
                return
            raise Unsupported(f"member {name} has type {q}")
        if t[0] in ("int", "byte", "float"):
            if t[0] == "int" and t[1] >= 2 and self.last and LENGTH.search(name):
                self.fill.append(f"{at} = {self.last[1]};")
                self.last = None
            elif t[0] == "int" and t[1] >= 2 and self.last:
                self.plan.append(("place",))  # often a position in the buffer before it
                self.fill.append(f"{at} = q_int(1);")
            else:
                self.plan.append(("int", _read(t)))
                self.fill.append(f"{at} = {f'q_int({_read(t)})' if bitfield else self.number(q, t)};")
        elif t[0] == "struct":
            self.members(at, t[1], depth + 1)
        elif t[0] == "array":
            self.array(at, t, name, depth)
        else:
            to, n = self.source.resolve(t[1]), re.sub(r"\W+", "_", at)
            if to == ("byte",) or bare(t[1]) == "void":
                if self.last and self.last[0] and END.search(name):
                    self.fill.append(f"{at} = ({q})({self.last[0]} + {self.last[1]});")
                elif self.last and self.last[0] and t[2]:  # p, cur, pos beside a buffer usually point into it
                    self.fill.append(f"{at} = ({q}){self.last[0]};")
                else:
                    self.fill.append(f"{at} = ({q}){self.buffer(n + '_b', shown=not t[2])};")
            elif to and to[0] in ("int", "float") and self.links:
                self.linked = True
                self.fill.append(f"{at} = {self.numbers(n + '_v', t[1], to, not t[2], single=False)};")
            elif to and to[0] == "struct" and self.links and depth < 3 and self.path.count(to[1]["id"]) < 2 and len(self.storage) < MAX_OBJECTS:
                self.linked = True
                self.plan.append(("flag",))  # present most of the time
                self.fill.append(f"if (q_int(1) & 7) {at} = &{n}_o;")
                self.object(f"{n}_o", t[1], to[1], not t[2], depth + 1)
            else:
                self.empty.append(name)

    def array(self, at: str, t: tuple, name: str, depth: int) -> None:
        inner = self.source.resolve(t[1])
        if inner and inner[0] == "struct" and t[2] <= 8:
            for i in range(t[2]):
                self.members(f"{at}[{i}]", inner[1], depth + 1)
        elif inner is None or inner[0] not in ("int", "byte") or t[2] > 16384:
            self.empty.append(name)
        elif _size(inner) == 1:
            self.plan.append(("bytes",))
            self.fill.append(f"{{ static uint8_t t[{BUFFER}]; q_bytes(t); memcpy({at}, t, {min(t[2], 128)}); }}")
        else:
            self.plan.append(("few", _read(inner)))
            self.fill.append(f"for (uint32_t i = 0, k = (uint32_t)q_int(1) % 17; i < k; i++) {{ uint64_t v = q_int({_read(inner)}); if (i < {t[2]}) {at}[i] = ({bare(t[1])})v; }}")

    # --- everything a caller can reach, to the output

    def value(self, at: str, q: str, name: str) -> list[str]:
        """C that writes down one number, text, struct or array, and through pointers whatever they lead to."""
        t = self.source.resolve(q)
        if t is None:
            if self.source.signature(q):
                return [f"q_put({at} != 0);"]
            self.unseen.append(name)
            return [f"q_put({at} != 0);"] if ("*" in q or self.source.is_pointer(q)) and not q.endswith("]") else []
        if t[0] in ("int", "byte"):
            return [f"q_num((uint64_t)({at}), {_size(t)});"]
        if t[0] == "float":
            return [f"q_real({at});"]
        if t[0] == "struct":
            return self.fields(f"{at}.", t[1]) if t[1]["tagUsed"] == "struct" else self.union(at, t[1], name)
        if t[0] == "array":
            inner = self.source.resolve(t[1])
            if inner and inner[0] in ("int", "byte"):
                return [f"q_mem({at}, sizeof {at});"]
            i = f"i{at.count('[')}"
            return [f"for (int {i} = 0; {i} < {t[2]}; {i}++) {{", *self.value(f"{at}[{i}]", t[1], name), "}"]
        to = self.source.resolve(t[1])
        if to == ("byte",) or bare(t[1]) == "void":
            if "char" not in q or "unsigned" in q:
                self.unseen.append(f"new memory behind {name} after its first zero byte")
            return [f"q_ptr({at});"]
        if to and to[0] == "struct" and to[1]["tagUsed"] == "struct" and (to[1]["id"] in self.writers or len(self.writers) < MAX_TYPES):
            return [f"if (q_new({at})) {self.writer(to[1], t[1])}({at});"]
        self.unseen.append(f"what {name} points to")
        return [f"q_put({at} != 0);"]

    def union(self, at: str, record: dict, name: str) -> list[str]:
        if self.plain(record):
            return [f"q_mem(&{at}, sizeof {at});"]
        self.unseen.append(name)
        return []

    def fields(self, at: str, record: dict) -> list[str]:
        lines, inline = [], None
        for f in record.get("inner", []):
            if f["kind"] == "RecordDecl":
                inline = f
            elif f["kind"] == "FieldDecl":
                q, name = f["type"]["qualType"], f.get("name")
                if inline and (m := UNNAMED.fullmatch(q)) and (name or inline["tagUsed"] == "struct"):
                    i = f"i{at.count('[')}"
                    x = f"{at}{name or ''}" + (f"[{i}]" if m[1] else "")
                    one = self.fields(f"{x}." if name else at, inline) if inline["tagUsed"] == "struct" else self.union(x, inline, name)
                    lines += [f"for (int {i} = 0; {i} < {m[1]}; {i}++) {{", *one, "}"] if m[1] else one
                elif name:
                    lines += self.value(at + name, q, name)
                else:
                    self.unseen.append("an unnamed union")
        return lines

    def writer(self, record: dict, spelled: str) -> str:
        """The name of the C function that writes down one object of this type."""
        if record["id"] not in self.writers:
            name = f"q_show{len(self.writers)}"
            self.writers[record["id"]] = [name, ""]
            self.writers[record["id"]][1] = f"static void {name}(const {bare(spelled)} *p) {{\n    " + "\n    ".join(self.fields("p->", record) or ["(void)p;"]) + "\n}"
        return self.writers[record["id"]][0]

    def write(self, name: str, padded: bool, heap: bool) -> str:
        """`padded` surrounds every object with junk and leaves some on the stack and the heap, to see whether the C ever looks there.
        It also answers CHANGED if an object that is not compared did change."""
        before, checks, after = [], [], [x for _, x in self.writers.values()]
        objects = []
        for s in self.storage:
            n = re.fullmatch(r".*?\b(\w+)(?:\[\d+\])*", s)[1]
            if padded:
                objects.append(f"static struct {{ uint8_t before[20000]; {s}; uint8_t after[20000]; }} s_{n};\n#define {n} s_{n}.{n}")
                before.append(f"__builtin_memset(s_{n}.before, 0xA5, 20000); __builtin_memset(s_{n}.after, 0xA5, 20000);")
            else:
                objects.append(f"static {s};")
        if padded:
            objects.append("static __attribute__((noinline)) void q_dirty(void) { volatile uint8_t b[16384]; for (int i = 0; i < 16384; i++) b[i] = 0xA5; }")
            before += (["__builtin_memset(q_heap, 0xA5, sizeof q_heap);"] if heap else []) + ["q_dirty();"]
            for n in self.promised:
                objects.append(f"static uint8_t k_{n}[sizeof {n}];")
                checks.append(f"for (uint32_t i = 0; i < sizeof {n}; i++) if (((const uint8_t *)&{n})[i] != k_{n}[i]) return {CHANGED};")
        if any("q_ptr" in x for x in [*self.show, *after]):
            objects.append(WHERE % (", ".join([*self.buffers, "0"]), BUFFER, BUFFER))
        objects += [x.split(" {")[0] + ";" for x in after] + after
        keep = [f"__builtin_memcpy(k_{n}, &{n}, sizeof {n});" for n in self.promised if padded]
        body = [*before, *self.fill, *keep, self.call % f"{name}({', '.join(self.args)})", *checks, *self.show]
        return (RUNTIME + "\n".join(objects) + "\nint32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {\n    if (cap < 4096) return -1;\n"
                "    q_in = in; q_left = n; q_out = out;\n    " + "\n    ".join(body)
                + "\n    if (q_w == 4000) for (int i = 0; i < 4; i++) out[q_w++] = (uint8_t)(q_h >> 8 * i);\n    return (int32_t)q_w;\n}\n")

    def inputs(self, name: str, constants: list, given: tuple = (), count: int = 400) -> list[tuple[bytes, int]]:
        """Inputs from a fixed generator, made of the kinds of the arguments and the constants in the code. The given ones come first,
        each a text for every const buffer in order, or for the first buffer if none is const."""
        buffers = [i for i, x in enumerate(self.plan) if x[0] == "bytes"]
        slots = [i for i in buffers if self.plan[i] == ("bytes", "input")] or buffers[:1]
        if any(len(texts) > len(slots) or any(len(x) > 128 for x in texts) for texts in given):
            raise Unsupported(f"an example is one text for each input, up to 128 bytes, and {name} takes {len(slots)}")
        rng = random.Random(f"extract|{name}")
        texts, numbers = [x for x in constants if isinstance(x, bytes)], [x for x in constants if isinstance(x, int)]
        alphabets = [bytes(range(256)), bytes(range(32, 127)), b"0123456789", b"0123456789abcdefABCDEFx", b"abcXYZ019 .,:;/=%&+-_\"'<>()[]{}\\\r\n\t", b"aab ",
                     bytes([0xC3, 0xA9, 0xE2, 0x82, 0xAC, 0xF0, 0x9F, 0x98, 0x80, 65]), bytes([0, 0, 0, 1, 2, 4, 8, 16, 255])]

        def text() -> bytes:
            n, own, data = rng.choice((0, 1, 2, 3, 4, 7, 8, 12, 16, 20, 31, 32, 48, 64)), rng.choice(alphabets), b""
            looked_for = 0.5 if texts and rng.random() < 0.7 else 0
            while len(data) < n:
                data += rng.choice(texts) if rng.random() < looked_for else bytes([rng.choice(own)])
            return data[:128]

        def number(size: int) -> bytes:
            v = rng.choice(rng.choice((range(17), numbers or range(17), (32, 48, 65, 97, 127, 128, 255, 256, 1000, 65535, rng.getrandbits(16), rng.getrandbits(8 * size)))))
            return ((v + rng.choice((0, 0, 0, 0, 1, -1))) & ((1 << 8 * size) - 1)).to_bytes(size, "little")

        made = []
        for mine in itertools.chain((dict(zip(slots, texts)) for texts in given), itertools.repeat({}, count)):
            data = b""
            for i, (kind, *size) in enumerate(self.plan):
                if kind == "bytes":
                    t = mine[i] if i in mine else text()
                    data += bytes([len(t)]) + t
                elif kind == "place":
                    data += bytes([rng.choice((0, 0, 0, 1, 2, 4, 8))])
                elif kind == "flag":
                    data += bytes([rng.choice((1, 1, 1, 1, 1, 1, 1, 0))])
                elif kind == "few":
                    n = rng.choice((0, 1, 2, 3, 5, 8, 16))
                    data += bytes([n]) + b"".join(number(size[0]) for _ in range(n))
                else:
                    data += number(size[0])
            made.append((data[:4096], 4096))
        return made


def _size(t: tuple) -> int:
    return 1 if t[0] == "byte" else t[1]


def _read(t: tuple) -> int:
    """How much input a number takes."""
    return 4 if t[0] == "float" else 1 if t[-1] == "enum" else _size(t)


def verify(made: dict, given: int = 0, tests: int = 1000) -> list[tuple[bytes, int]]:
    """Two dozen varied examples after the given ones, or Unsupported: the job must compile alone, run on simple inputs, tell them apart
    and mind its own memory."""
    from . import job, sandbox
    try:
        run, other = (sandbox.Runner(build.compile_c(made[k])) for k in ("c", "twin"))
    except (build.CompileError, RuntimeError) as e:
        raise Unsupported("it does not compile on its own: " + ("; ".join(re.findall(r"(?:error|undefined symbol): (.*)", str(e))[:2]) or str(e))[:200]) from None
    by_answer, defined = collections.defaultdict(list), 0
    if any(run.run(d, cap).trapped for d, cap in made["inputs"][:given]):
        raise Unsupported("one of your examples is undefined in C, or runs too long")
    for d, cap in made["inputs"][given:]:
        o = run.run(d, cap)
        if not o.trapped:
            defined += 1
            by_answer[o.observable()].append((d, cap))
    if defined * 4 < len(made["inputs"]):
        raise Unsupported("it is undefined, or runs too long, on most simple inputs. Give your own examples")
    columns = itertools.zip_longest(*by_answer.values())  # one input for each answer, then a second for each
    kept = made["inputs"][:given] + [x for column in columns for x in column if x][:24]
    cases = job.hidden_tests(made["c"], kept, "extract", tests)
    answers = [run.run(d, cap).observable() for d, cap in cases]
    elsewhere = [other.run(d, cap) for d, cap in cases]
    if any(o.rc == CHANGED for o in elsewhere):
        raise Unsupported("it writes to an argument that it declares const")
    if any(o.observable() != a for o, a in zip(elsewhere, answers)):
        raise Unsupported("its answers depend on memory outside its arguments")
    tally = collections.Counter(answers)
    made["answers"] = len(tally)
    if len(cases) < tests or len(tally) < 20 and max(tally.values()) > 0.9 * tests:
        raise Unsupported("it gives nearly the same answer to every input. Give your own examples")
    return kept


def make(source: Source, name: str, texts: tuple = ()) -> dict:
    """A job that is ready to use, or Unsupported with the reason."""
    refusal = None
    for links in (True, False):  # with the objects its structs point to, or else with those links left empty
        made = {}
        try:
            made = source.job(name, links, texts)
            made["examples"] = verify(made, len(texts))
            return made
        except Unsupported as e:
            refusal = refusal or e
            if made and not made["linked"]:
                break
    raise refusal


def cli(a) -> int:
    path = a.file.resolve()
    root = a.project or next((d for d in path.parents if (d / ".git").exists()), path.parent)
    try:
        made = make(Project(root, a.include, a.bits).file(path), a.function, tuple(tuple(x.encode() for x in one) for one in a.example))
    except Unsupported as e:
        print(f"{a.function}: {e}", file=sys.stderr)
        return 1
    helpers = len(made["functions"]) - 1
    print(f"{a.function}" + (f" with {helpers} function{'s' * (helpers > 1)} it calls" if helpers else ""))
    for word in made["interface"]:
        name, _, what = word.partition(": ")
        print(f"  {name:<24} {what}")
    if a.bits == 64:
        print("computes as on a 64-bit machine")
    elif narrow(made["c"]):
        print("computes as on a 32-bit machine, where long and size_t have 32 bits. For a 64-bit one, add --bits 64")
    print(f"{len(made['examples'])} examples; 1,000 tests made from them gave {made['answers']} different answers")
    a.output.mkdir(parents=True, exist_ok=True)
    (a.output / "job.c").write_text(made["c"])
    (a.output / "examples.txt").write_text("".join(f"{d.hex() or '-'} {cap}\n" for d, cap in made["examples"]))
    print(f"wrote {a.output / 'job.c'} and {a.output / 'examples.txt'}")
    return 0
