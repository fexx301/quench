"""Choose unseen upstream C functions without looking at how any translator does on them.

  python scripts/unseen.py pool CHECKOUTS   scan pinned checkouts, write docs/unseen-v1/pool.jsonl (every eligible function)
  python scripts/unseen.py draw BLOCK_HASH  draw the test set from the committed pool

The rules are in docs/unseen-v1/README.md. This file never imports a translator.
"""
import collections
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quench import build, job, sandbox  # noqa: E402

OUT = ROOT / "docs/unseen-v1"
DRAW, PER_REPO = 48, 6
SKIP_DIR = re.compile(r"(^|/)(tests?|testing|t|examples?|demos?|fuzz\w*|bench\w*|docs?|contrib|ports?|build|tools?|util|win32|deprecated)(/|$)", re.I)
BYTE = {"char", "signed char", "unsigned char"}
INTS = {"_Bool": 1, **{b: 1 for b in BYTE}, "short": 2, "unsigned short": 2, "int": 4, "unsigned int": 4, "long": 4,
        "unsigned long": 4, "long long": 8, "unsigned long long": 8}
# Functions the rules translator was developed on. Copies in other projects are excluded by name.
DEVELOPED = re.compile(r"siphash|inet_pton|dn_expand|dn_comp|ns_parse|dns_parse|fnmatch|crc16|^phr_", re.I)
LENGTH = re.compile(r"(^|_)(n|l|len|length|size|sz|count|cnt|num|nbytes?|bytes)$|(len|length|size)$", re.I)
SHIMMED = {"memcpy", "memmove", "memset", "memcmp", "strnlen"}  # quench/c_adapter.py supplies these with <string.h>
LIBC = {
    "strlen": "size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }",
    "strcmp": "int strcmp(const char *a, const char *b) { while (*a && *a == *b) { a++; b++; } return (unsigned char)*a - (unsigned char)*b; }",
    "strncmp": "int strncmp(const char *a, const char *b, size_t n) { for (; n; n--, a++, b++) { if (*a != *b) return (unsigned char)*a - (unsigned char)*b; if (!*a) break; } return 0; }",
    "strchr": "char *strchr(const char *s, int c) { for (;; s++) { if (*s == (char)c) return (char *)s; if (!*s) return 0; } }",
    "memchr": "void *memchr(const void *s, int c, size_t n) { const unsigned char *p = s; for (; n; n--, p++) if (*p == (unsigned char)c) return (void *)p; return 0; }",
    "strcpy": "char *strcpy(char *d, const char *s) { char *r = d; while ((*d++ = *s++)) ; return r; }",
    "isdigit": "int isdigit(int c) { return (unsigned)c - '0' < 10; }",
    "isalpha": "int isalpha(int c) { return ((unsigned)c | 32) - 'a' < 26; }",
    "isupper": "int isupper(int c) { return (unsigned)c - 'A' < 26; }",
    "islower": "int islower(int c) { return (unsigned)c - 'a' < 26; }",
    "isalnum": "int isalnum(int c) { return ((unsigned)c | 32) - 'a' < 26 || (unsigned)c - '0' < 10; }",
    "isspace": "int isspace(int c) { return c == ' ' || (unsigned)c - '\\t' < 5; }",
    "isxdigit": "int isxdigit(int c) { return (unsigned)c - '0' < 10 || ((unsigned)c | 32) - 'a' < 6; }",
    "isprint": "int isprint(int c) { return (unsigned)c - 0x20 < 0x5f; }",
    "tolower": "int tolower(int c) { return (unsigned)c - 'A' < 26 ? c | 32 : c; }",
    "toupper": "int toupper(int c) { return (unsigned)c - 'a' < 26 ? c & 0x5f : c; }",
    "abs": "int abs(int a) { return a > 0 ? a : -a; }",
}
HELPERS = """
static const uint8_t *q_in;
static uint32_t q_left;
static uint64_t q_int(int bytes) { uint64_t v = 0; for (int i = 0; i < bytes; i++) if (q_left) { v |= (uint64_t)*q_in++ << 8 * i; q_left--; } return v; }
static uint32_t q_bytes(uint8_t *b) { uint32_t n = (uint32_t)q_int(1) % 129; if (n > q_left) n = q_left; for (uint32_t i = 0; i < 1024; i++) b[i] = i < n ? q_in[i] : 0; q_in += n; q_left -= n; return n; }
"""


def zig():
    path = Path(build._zig_cc()[0])
    return path, path.parent / "lib"


def desugar(q, typedefs):
    q = re.sub(r"\b(const|volatile|restrict|register|_Atomic)\b", "", q)
    q = re.sub(r"\s+", " ", q).strip()
    for _ in range(12):
        if q in INTS:
            return q
        if q.startswith("enum "):
            return "unsigned int"
        if q not in typedefs:
            return None
        q = re.sub(r"\s+", " ", re.sub(r"\b(const|volatile)\b", "", typedefs[q])).strip()
    return None


def plan(params, ret, typedefs):
    """How each parameter is built from the input, or None when the interface is outside the rules."""
    steps, after_buffer = [], None
    for p in params:
        q, name = p["type"]["qualType"], p.get("name", "")
        if q.count("*") == 1 and q.rstrip().endswith("*") or re.search(r"\*\s*(const|restrict|__restrict)\s*$", q) and q.count("*") == 1:
            target = q.split("*")[0]
            const, base = "const" in target.split(), desugar(target, typedefs)
            if base in BYTE or re.sub(r"\bconst\b", "", target).strip() == "void":
                steps.append(("in" if const else "out", q))
                after_buffer = len(steps) - 1
            elif base in INTS and not const:
                steps.append(("cell", target.strip(), INTS[base]))
                after_buffer = None
            else:
                return None
        elif "*" in q or "[" in q or "(" in q:
            return None
        else:
            base = desugar(q, typedefs)
            if base not in INTS:
                return None
            if after_buffer is not None and LENGTH.search(name) and INTS[base] == 4:
                steps.append(("length", q, after_buffer))
                after_buffer = None
            else:
                steps.append(("int", q, INTS[base]))
    kinds = [s[0] for s in steps]
    result = "void" if ret.strip() == "void" else desugar(ret, typedefs)
    if result not in INTS and result != "void":
        return None
    if not steps or len(steps) > 8 or (result == "void" and not {"out", "cell"} & set(kinds)):
        return None
    return steps, result != "void"


def harness(name, steps, returns):
    lines, args, out = [], [], []
    for i, s in enumerate(steps):
        if s[0] in ("in", "out"):
            lines.append(f"static uint8_t b{i}[1024]; uint32_t n{i} = q_bytes(b{i});")
            args.append(f"({s[1]})b{i}")
            if s[0] == "out":  # writing far past what any caller could expect is outside the comparison
                out.append(f"for (uint32_t i = 512; i < 1024; i++) if (b{i}[i]) __builtin_trap();")
                out.append(f"for (uint32_t i = 0; i < 256; i++) out[w++] = b{i}[i];")
        elif s[0] == "length":
            args.append(f"({s[1]})n{s[2]}")
        elif s[0] == "cell":
            # The pointer may really be an array. Give it room, but only one element is in the comparison.
            lines.append(f"static {s[1]} c{i}[256]; c{i}[0] = ({s[1]})q_int(1);")
            args.append(f"c{i}")
            out.append(f"for (int i = 1; i < 256; i++) if (c{i}[i]) __builtin_trap();")
            out.append(f"for (int i = 0; i < {s[2]}; i++) out[w++] = (uint8_t)((uint64_t)c{i}[0] >> 8 * i);")
        else:
            lines.append(f"{s[1]} v{i} = ({s[1]})q_int({s[2]});")
            args.append(f"v{i}")
    call = f"{name}({', '.join(args)});"
    if returns:
        call = f"uint64_t r = (uint64_t)(int64_t){call}"
        out.insert(0, "for (int i = 0; i < 8; i++) out[w++] = (uint8_t)(r >> 8 * i);")
    return (HELPERS + "int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {\n    if (cap < 4096) return -1;\n"
            "    q_in = in; q_left = n;\n    uint32_t w = 0;\n    " + "\n    ".join([*lines, call, *out, "return (int32_t)w;"]) + "\n}\n")


def twin(c_src):
    """The same function with poisoned memory around every harness buffer. If it answers differently, the C read
    or wrote outside its arguments, which undefined-behaviour traps cannot see through a plain pointer."""
    def pad(m):
        kind, name, size = m.groups()
        return (f"static struct {{ uint8_t before[70000]; {kind} at[{size}]; uint8_t after[70000]; }} s{name}; "
                f"__builtin_memset(s{name}.before, 0xA5, 70000); __builtin_memset(s{name}.after, 0xA5, 70000); {kind} *{name} = s{name}.at;")
    changed, n = re.subn(r"(?<=    )static ([\w ]+?) ([bc]\d+)\[(\d+)\];", pad, c_src)
    return changed if n else c_src


def refs(n, found):
    for key in ("referencedDecl", "decl", "ownedTagDecl", "typedefDecl"):
        if isinstance(n.get(key), dict) and n[key].get("id"):
            found.add(n[key]["id"])
    for x in n.get("inner", []):
        refs(x, found)


def names(n, found):
    for key in ("type", "argType", "computeLHSType", "computeResultType"):
        if isinstance(n.get(key), dict):
            found.update(re.findall(r"[A-Za-z_]\w*", n[key].get("qualType", "")))
    for x in n.get("inner", []):
        names(x, found)


def count(n, tally):
    tally[n.get("kind", "")] += 1
    for x in n.get("inner", []):
        count(x, tally)


def examples(name, steps):
    """Inputs from a fixed generator that sees only the parameter kinds."""
    rng = random.Random(f"unseen-v1|{name}")
    alphabets = [bytes(range(256)), bytes(range(32, 127)), b"0123456789", b"0123456789abcdefABCDEFx", b"abcXYZ019 .,:;/=%&+-_\"'<>()[]{}\\\r\n\t",
                 b"aab ", bytes([0xC3, 0xA9, 0xE2, 0x82, 0xAC, 0xF0, 0x9F, 0x98, 0x80, 65])]
    made = []
    for _ in range(24):
        data = bytearray()
        for s in steps:
            if s[0] in ("in", "out"):
                n = rng.choice((0, 1, 2, 3, 4, 7, 8, 12, 16, 20, 31, 32, 48, 64))
                data += bytes([n]) + bytes(rng.choices(rng.choice(alphabets), k=n))
            elif s[0] == "cell":
                data.append(rng.choice((0, 1, 16, 64, 128)))
            elif s[0] == "int":
                v = rng.choice((0, 1, 2, 7, 10, 16, 32, 48, 65, 97, 127, 128, 255, 256, 1000, 65535, rng.getrandbits(16), rng.getrandbits(8 * s[2])))
                data += (v & ((1 << 8 * s[2]) - 1)).to_bytes(s[2], "little")
        made.append((bytes(data), 4096))
    return made


def scan(task):
    """Every eligible function in one source file."""
    repo, commit, base, path, dirs = task
    z, lib = zig()
    sys.setrecursionlimit(20_000)
    tally, found = collections.Counter(), []
    base = Path(base)
    flags = [x for d in dirs for x in ("-I", d)]
    with tempfile.TemporaryDirectory() as t:
        env, stubs = {**os.environ, "ZIG_LOCAL_CACHE_DIR": t}, Path(t, "stubs")
        stubs.mkdir()
        try:
            for _ in range(60):  # headers written by a project's own build, or missing here, are treated as empty
                r = subprocess.run([str(z), "cc", "--target=wasm32-wasi", "-E", "-P", "-w", "-I", str(base / path.parent), *flags,
                                    "-idirafter", str(stubs), str(base / path)],
                                   capture_output=True, timeout=60, env=env, cwd=t)
                missing = re.search(rb"fatal error: '([\w./+-]+)' file not found", r.stderr)
                if not missing or b".." in missing[1] or missing[1].startswith(b"/"):
                    break
                stub = stubs / missing[1].decode()
                stub.parent.mkdir(parents=True, exist_ok=True)
                stub.touch()
            if not r.stdout.strip():
                return repo, str(path), {"file not preprocessed": 1}, []
            # One byte per character, so clang's byte offsets index this text.
            text = "\n".join(x for x in r.stdout.decode("latin-1").split("\n") if not x.lstrip().startswith("#")) + "\n"
            Path(t, "x.c").write_bytes(text.encode("latin-1"))
            # Errors elsewhere in a file are fine. A chosen function must still compile alone below.
            r = subprocess.run([str(z), "clang", "--target=wasm32-wasi", "-isystem", str(lib / "include"), "-w", "-ferror-limit=0",
                                "-fsyntax-only", "-Xclang", "-ast-dump=json", "x.c"], capture_output=True, timeout=120, cwd=t)
            ast = json.loads(r.stdout.decode("utf-8", "replace"))
        except (subprocess.TimeoutExpired, ValueError, RecursionError):
            return repo, str(path), {"file not parsed": 1}, []
    own = {m for m in re.findall(r"\b([A-Za-z_]\w*)\s*\(", (base / path).read_text(errors="replace"))}
    decls = [d for d in ast["inner"] if all(d.get("range", {}).get(k, {}).get("offset") is not None for k in ("begin", "end"))]
    span = {d["id"]: (d["range"]["begin"]["offset"], d["range"]["end"]["offset"] + d["range"]["end"]["tokLen"]) for d in decls}
    by_id, by_name = {}, collections.defaultdict(list)
    for d in decls:
        by_id[d["id"]] = d
        for x in d.get("inner", []) if d["kind"] == "EnumDecl" else []:
            by_id[x["id"]] = d
        if d.get("name"):
            by_name[d["name"]].append(d)
    typedefs = {d["name"]: d["type"].get("desugaredQualType", d["type"]["qualType"]) for d in decls if d["kind"] == "TypedefDecl"}
    bodies = {d["name"]: d for d in decls if d["kind"] == "FunctionDecl" and any(x["kind"] == "CompoundStmt" for x in d.get("inner", []))}
    for name, d in bodies.items():
        if name not in own or name in ("main", "target", "in_ptr", "out_ptr", "run_case") or name in LIBC or name in SHIMMED:
            continue
        tally["functions"] += 1
        if d.get("variadic"):
            tally["interface"] += 1
            continue
        interface = plan([x for x in d["inner"] if x["kind"] == "ParmVarDecl"], d["type"]["qualType"].split("(")[0], typedefs)
        if not interface:
            tally["interface"] += 1
            continue
        steps, returns = interface
        need, queue, libc, bad = {}, [d], set(), None
        while queue and not bad:
            x = queue.pop()
            if x["id"] in need:
                continue
            if x["kind"] == "FunctionDecl" and x["id"] != d["id"]:
                if x["name"] in bodies:
                    x = bodies[x["name"]]
                    if x["id"] in need:
                        continue
                elif x["name"] in LIBC or x["name"] in SHIMMED:
                    libc.add(x["name"])
                    continue
                elif x["name"].startswith("__builtin_"):
                    continue
                else:
                    bad = "calls outside the file"
                    break
            need[x["id"]] = x
            ids, words = set(), set()
            refs(x, ids)
            names(x, words)
            queue += [by_id[i] for i in ids if i in by_id]
            queue += [y for w in words for y in by_name[w] if y["kind"] in ("TypedefDecl", "RecordDecl", "EnumDecl")]
        if bad:
            tally[bad] += 1
            continue
        if any(DEVELOPED.search(x["name"]) for x in need.values() if x["kind"] == "FunctionDecl"):
            tally["used in development"] += 1
            continue
        size = collections.Counter()
        for x in need.values():
            if x["kind"] == "FunctionDecl":
                count(x, size)
        branches = sum(size[k] for k in ("IfStmt", "ForStmt", "WhileStmt", "DoStmt", "ConditionalOperator", "SwitchStmt"))
        nodes = sum(size.values())
        if branches < 2 or not 60 <= nodes <= 4000:
            tally["too small or too large"] += 1
            continue
        for lib_name in list(libc):  # prototypes and types those helpers use
            libc |= {"strlen"} if lib_name == "strcpy" else set()
        pieces, last = [], -1
        for a, b in sorted(span[i] for i in need if i in span):
            if a >= last:
                pieces.append([a, b])
            else:
                pieces[-1][1] = max(pieces[-1][1], b)
            last = pieces[-1][1]
        source = "#include <stddef.h>\n#include <string.h>\n" + "".join(LIBC[x] + "\n" for x in sorted(libc & set(LIBC)))
        for a, b in pieces:
            chunk = text[a:b].strip()
            if not chunk.endswith("}") or re.match(r"(typedef|struct|enum|union)\b", chunk) or "=" in chunk.split("{")[0]:
                chunk += ";"
            source += re.sub(r"\n\s*\n+", "\n", chunk) + "\n"
        source += harness(name, steps, returns)
        if not source.isascii():
            tally["not ASCII"] += 1
            continue
        try:
            wasm = build.compile_c(source)
        except (build.CompileError, RuntimeError, ValueError):
            tally["does not compile alone in the sandbox"] += 1
            continue
        ex, runner = examples(name, steps), sandbox.Runner(wasm)
        seen = [runner.run(x, cap) for x, cap in ex]
        if sum(o.trapped for o in seen) > len(ex) // 4:
            tally["mostly undefined, trapping or too slow"] += 1
            continue
        ex = [e for e, o in zip(ex, seen) if not o.trapped]
        tests = job.hidden_tests(source, ex, "unseen-v1-eligibility", 1000)
        answers = [runner.run(x, cap).observable() for x, cap in tests]
        if len(tests) < 1000 or len(set(answers)) < 20:
            tally["too few distinct outputs"] += 1
            continue
        other = sandbox.Runner(build.compile_c(twin(source)))
        if any(other.run(x, cap).observable() != a for (x, cap), a in zip(tests, answers)):
            tally["depends on memory outside its arguments"] += 1
            continue
        tally["eligible"] += 1
        found.append(dict(repo=repo, commit=commit, path=str(path), function=name, nodes=nodes, branches=branches,
                          closure=sorted(x["name"] for x in need.values() if x["kind"] == "FunctionDecl"),
                          body_sha256=hashlib.sha256(re.sub(r"\s+", " ", text[slice(*span[d["id"]])]).encode()).hexdigest(),
                          c_sha256=hashlib.sha256(source.encode()).hexdigest(), c=source,
                          examples=[[x.hex(), cap] for x, cap in ex]))
    return repo, str(path), dict(tally), found


def pool(checkouts):
    tasks = []
    for base in sorted(p for p in Path(checkouts).iterdir() if (p / ".git").exists()):
        git = lambda *a: subprocess.check_output(["git", "-C", str(base), *a], text=True).strip()  # noqa: E731, B023
        url, commit = git("remote", "get-url", "origin").removesuffix(".git").removeprefix("https://github.com/"), git("rev-parse", "HEAD")
        dirs = sorted({str(h.parent) for h in base.rglob("*.h") if not SKIP_DIR.search(h.parent.relative_to(base).as_posix())}
                      | {str(h.parent.parent) for h in base.rglob("*.h") if h.parent != base
                         and not SKIP_DIR.search(h.parent.relative_to(base).as_posix())})
        for f in sorted(base.rglob("*.c")):
            rel = f.relative_to(base)
            if not SKIP_DIR.search(rel.parent.as_posix()) and not re.search(r"test|fuzz|bench|example|demo", f.name, re.I) and f.stat().st_size < 2**20:
                tasks.append((url, commit, str(base), rel, dirs))
    totals, rows = collections.defaultdict(collections.Counter), {}
    with ProcessPoolExecutor(10) as ex:
        for repo, _, tally, found in ex.map(scan, tasks, chunksize=4):
            totals[repo].update(files=1, **tally)
            for row in found:
                rows.setdefault(row["body_sha256"], row)  # one copy of each function, first path wins
    ordered = sorted(rows.values(), key=lambda r: (r["repo"], r["path"], r["function"]))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pool.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in ordered))
    (OUT / "pool-counts.json").write_text(json.dumps({k: dict(sorted(v.items())) for k, v in sorted(totals.items())}, indent=1) + "\n")
    print(len(ordered), "eligible from", len(tasks), "files", collections.Counter(r["repo"] for r in ordered).most_common())


def draw(seed):
    """Equal thirds by size, at most PER_REPO from a project, no function inside another chosen one."""
    raw = (OUT / "pool.jsonl").read_bytes()
    rows = [json.loads(x) for x in raw.splitlines()]
    order = sorted(rows, key=lambda r: (r["nodes"], r["c_sha256"]))
    third = {r["c_sha256"]: 3 * i // len(order) for i, r in enumerate(order)}
    ticket = lambda r: hashlib.sha256(f"{seed}|{r['c_sha256']}".encode()).hexdigest()  # noqa: E731
    chosen, repos, sizes = [], collections.Counter(), collections.Counter()
    for r in sorted(rows, key=ticket):
        t = third[r["c_sha256"]]
        overlap = any(r["repo"] == c["repo"] and (r["function"] in c["closure"] or c["function"] in r["closure"]) for c in chosen)
        if sizes[t] < DRAW // 3 and repos[r["repo"]] < PER_REPO and not overlap:
            chosen.append({**r, "third": ("small", "medium", "large")[t]})
            repos[r["repo"]] += 1
            sizes[t] += 1
    if len(chosen) != DRAW:
        raise SystemExit(f"only {len(chosen)} functions satisfy the draw")
    return dict(seed=seed, pool_sha256=hashlib.sha256(raw).hexdigest(), functions=[
        {k: r[k] for k in ("repo", "commit", "path", "function", "third", "nodes", "c_sha256")} for r in chosen])


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("pool", "draw"):
        raise SystemExit(__doc__)
    if sys.argv[1] == "pool":
        pool(sys.argv[2])
    else:
        (OUT / "selection.json").write_text(json.dumps(draw(sys.argv[2]), indent=1) + "\n")
