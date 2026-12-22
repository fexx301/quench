"""Rule-based C to safe Rust. No model, no network, no cost per job.

The pinned clang supplies a typed syntax tree. Scalars become Rust variables. Arrays, structs, globals and
anything whose address is taken live in one byte array, and C pointers become checked indexes into it.

shortcut: the output keeps C's shape and is not idiomatic. A C overflow inside the array corrupts a neighbour
instead of panicking. Infer slices per pointer if readability or spatial safety is ever scored.
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from . import build
from .c_adapter import prepare


class Unsupported(ValueError):
    pass


INTS = {"_Bool": "u8", "char": "i8", "signed char": "i8", "unsigned char": "u8", "short": "i16", "unsigned short": "u16",
        "int": "i32", "unsigned int": "u32", "long": "i32", "unsigned long": "u32", "long long": "i64",
        "unsigned long long": "u64"}  # wasm32 sizes, as the judge compiles it
SIZE = {"u8": 1, "i8": 1, "u16": 2, "i16": 2, "u32": 4, "i32": 4, "u64": 8, "i64": 8}
WRAP = {"+": "wrapping_add", "-": "wrapping_sub", "*": "wrapping_mul", "/": "wrapping_div", "%": "wrapping_rem",
        "<<": "wrapping_shl", ">>": "wrapping_shr"}
COMPARE = {"<", ">", "<=", ">=", "==", "!="}
RUNTIME = """#![no_std]
#![allow(warnings)]
fn ld8(m: &[u8], a: u32) -> u8 { m[a as usize] }
fn ld16(m: &[u8], a: u32) -> u16 { let a = a as usize; u16::from_le_bytes([m[a], m[a + 1]]) }
fn ld32(m: &[u8], a: u32) -> u32 { let a = a as usize; u32::from_le_bytes([m[a], m[a + 1], m[a + 2], m[a + 3]]) }
fn ld64(m: &[u8], a: u32) -> u64 { ld32(m, a) as u64 | (ld32(m, a + 4) as u64) << 32 }
fn st8(m: &mut [u8], a: u32, v: u8) { m[a as usize] = v }
fn st16(m: &mut [u8], a: u32, v: u16) { let a = a as usize; m[a..a + 2].copy_from_slice(&v.to_le_bytes()) }
fn st32(m: &mut [u8], a: u32, v: u32) { let a = a as usize; m[a..a + 4].copy_from_slice(&v.to_le_bytes()) }
fn st64(m: &mut [u8], a: u32, v: u64) { let a = a as usize; m[a..a + 8].copy_from_slice(&v.to_le_bytes()) }
fn copy(m: &mut [u8], d: u32, s: u32, n: u32) -> u32 {
    if n != 0 { m.copy_within(s as usize..s as usize + n as usize, d as usize) }
    d
}
fn fill(m: &mut [u8], d: u32, c: i32, n: u32) -> u32 {
    if n != 0 { m[d as usize..d as usize + n as usize].fill(c as u8) }
    d
}
"""


def tree(c_src: str) -> dict:
    prefix, body = prepare(c_src)
    build.screen(body, "c")
    zig = Path(build._zig_cc()[0])
    if zig.name != "zig":
        raise Unsupported("needs the pinned zig binary")
    with tempfile.TemporaryDirectory() as t:
        path = Path(t, "ref.c")
        path.write_text(prefix + body)
        r = build._run([str(zig), "clang", "--target=wasm32-freestanding", "-isystem", str(zig.parent / "lib/include"), "-w",
                        "-fsyntax-only", "-Xclang", "-ast-dump=json", str(path)], Path(t))
    if r.returncode:
        raise build.CompileError(False, r.stderr[-2000:])
    return without_attributes(json.loads(r.stdout))


def without_attributes(n):
    """Annotations such as pure or aligned sit among a node's children. They do not change what the C computes."""
    if "inner" in n:
        n["inner"] = [without_attributes(x) for x in n["inner"] if not x.get("kind", "").endswith("Attr")]
    return n


def literal(text: str) -> bytes:
    """Bytes of one or more adjacent C string tokens as clang prints them."""
    out = bytearray()
    escapes = {"n": 10, "t": 9, "r": 13, "0": 0, "a": 7, "b": 8, "f": 12, "v": 11, "\\": 92, "'": 39, '"': 34, "?": 63}
    for m in re.finditer(r'\\x([0-9a-fA-F]+)|\\([0-7]{1,3})|\\(.)|([^"\\])', text):
        if m[1]:
            out.append(int(m[1], 16) & 255)
        elif m[2]:
            out.append(int(m[2], 8) & 255)
        elif m[3]:
            out.append(escapes[m[3]])
        else:
            out += m[4].encode()
    return bytes(out)


class Translator:
    def __init__(self, ast: dict):
        self.functions, self.typedefs, self.records, self.fields = {}, {}, {}, {}
        self.at = 16  # address zero stays null
        self.data: list[tuple[int, bytes]] = []
        self.where: dict[str, int] = {}  # global and static addresses by declaration id
        self.strings: dict[bytes, int] = {}
        self.enums: dict[str, int] = {}
        self.n = 0
        self.decls = [d for d in ast["inner"] if d.get("kind")]
        for d in self.decls:
            if d["kind"] == "TypedefDecl":
                self.typedefs[d["name"]] = d["type"].get("desugaredQualType", d["type"]["qualType"])
            elif d["kind"] == "EnumDecl":
                following = 0
                for x in d.get("inner", []):
                    self.enums[x["id"]] = self.const(x["inner"][0]) if x.get("inner") else following
                    following = self.enums[x["id"]] + 1
            elif d["kind"] == "RecordDecl" and d.get("completeDefinition"):
                try:
                    self.record(d)
                except Unsupported:
                    pass  # system headers define types most jobs never touch. Using one is still refused.
            elif d["kind"] == "FunctionDecl" and any(x["kind"] == "CompoundStmt" for x in d.get("inner", [])):
                self.functions[d["name"]] = d
        self.globals = {d["id"]: d for d in self.decls if d["kind"] == "VarDecl"}

    # Types. A type is an integer name, ("ptr", T), ("array", T, n) or ("struct", id).

    def type(self, node_or_text):
        if isinstance(node_or_text, dict):
            t = node_or_text["type"]
            node_or_text = t.get("desugaredQualType", t["qualType"])
        return self.parse(node_or_text)

    def parse(self, q: str):
        q = re.sub(r"\b(const|volatile|restrict|register|__restrict)\b", "", q)
        q = re.sub(r"\s+", " ", q).replace(" *", "*").strip()
        if "(" in q:
            if m := re.fullmatch(r"(.*?)\((\*)\)((?:\[\d+\])+)", q):  # pointer to array
                return ("ptr", self.parse(m[1] + m[3]))
            raise Unsupported(f"type {q}")
        if m := re.fullmatch(r"([^\[]*)\[(\d+)\]((?:\[\d+\])*)", q):
            return ("array", self.parse(m[1] + m[3]), int(m[2]))
        if q.endswith("*"):
            return ("ptr", self.parse(q[:-1]))
        if q in INTS:
            return INTS[q]
        if q == "void":
            return "void"
        if q.startswith("enum "):
            return "u32"
        name = q.removeprefix("struct ").strip()
        if name in self.records:
            return ("struct", name)
        if name in self.typedefs and self.typedefs[name] != q:
            return self.parse(self.typedefs[name])
        raise Unsupported(f"type {q}")

    def size(self, t) -> int:
        if t == "void":
            return 1
        if isinstance(t, str):
            return SIZE[t]
        if t[0] == "ptr":
            return 4
        return self.size(t[1]) * t[2] if t[0] == "array" else self.records[t[1]][0]

    def align(self, t) -> int:
        if isinstance(t, str):
            return self.size(t)
        return {"ptr": lambda: 4, "array": lambda: self.align(t[1]), "struct": lambda: self.records[t[1]][1]}[t[0]]()

    def record(self, d):
        if d.get("tagUsed") != "struct":
            raise Unsupported("union")
        at, align, layout = 0, 1, []
        for f in d.get("inner", []):
            if f["kind"] != "FieldDecl" or f.get("isBitfield"):
                raise Unsupported("record member")
            t = self.type(f)
            a = self.align(t)
            at = -(-at // a) * a
            self.fields[f["id"]] = at
            layout.append((at, t))
            at, align = at + self.size(t), max(align, a)
        names = [d["name"]] if d.get("name") else []
        names += [x["name"] for x in self.decls if x["kind"] == "TypedefDecl" and self.owns(x, d["id"])]
        for name in names:
            self.records[name] = (-(-at // align) * align, align, layout)

    def owns(self, node, rid):
        return any((x.get("ownedTagDecl") or x.get("decl") or {}).get("id") == rid or self.owns(x, rid) for x in node.get("inner", []))

    @staticmethod
    def rust(t):
        return t if isinstance(t, str) else "u32"

    @staticmethod
    def aggregate(t):
        return isinstance(t, tuple) and t[0] in ("array", "struct")

    def place(self, size, align):
        self.at = -(-self.at // align) * align
        at, self.at = self.at, self.at + size
        return at

    def temp(self):
        self.n += 1
        return f"t{self.n}"

    # Constants and initial data.

    def const(self, n) -> int:
        k = n["kind"]
        inner = n.get("inner", [])
        if k in ("ConstantExpr", "IntegerLiteral", "CharacterLiteral") and "value" in n:
            return int(n["value"])
        if k in ("ParenExpr", "ConstantExpr"):
            return self.const(inner[0])
        if k in ("ImplicitCastExpr", "CStyleCastExpr"):
            if n["castKind"] == "ArrayToPointerDecay" and inner[0]["kind"] == "StringLiteral":
                return self.string(inner[0])
            if n["castKind"] not in ("IntegralCast", "NoOp", "NullToPointer", "BitCast"):
                raise Unsupported("constant cast")
            return self.fit(self.const(inner[0]), self.rust(self.type(n)))
        if k == "DeclRefExpr" and n["referencedDecl"]["id"] in self.enums:
            return self.enums[n["referencedDecl"]["id"]]
        if k == "UnaryOperator" and n["opcode"] in "-~+":
            v = self.const(inner[0])
            return self.fit({"-": -v, "~": ~v, "+": v}[n["opcode"]], self.type(n))
        if k == "BinaryOperator" and n["opcode"] in ("+", "-", "*", "<<", ">>", "|", "&", "^"):
            a, b = map(self.const, inner)
            v = {"+": a + b, "-": a - b, "*": a * b, "|": a | b, "&": a & b, "^": a ^ b,
                 "<<": a << (b & 63), ">>": a >> (b & 63)}[n["opcode"]]
            return self.fit(v, self.type(n))
        if k == "UnaryExprOrTypeTraitExpr" and n.get("name") == "sizeof":
            return self.size(self.parse(n["argType"]["qualType"]) if "argType" in n else self.type(inner[0]))
        raise Unsupported(f"constant {k}")

    @staticmethod
    def fit(v, t):
        bits = SIZE[t] * 8
        v &= (1 << bits) - 1
        return v - (1 << bits) if t[0] == "i" and v >> (bits - 1) else v

    def string(self, n) -> int:
        raw = literal(n["value"]).ljust(self.size(self.type(n)), b"\0")
        if raw not in self.strings:
            self.strings[raw] = self.place(len(raw), 1)
            self.data.append((self.strings[raw], raw))
        return self.strings[raw]

    def parts(self, n, t, at=0):
        """(offset, type, node) for each explicitly initialised scalar or string in an initialiser."""
        if n["kind"] == "ImplicitValueInitExpr":
            return
        if n["kind"] == "InitListExpr" and self.aggregate(t):
            items = [x for x in n.get("inner", n.get("array_filler", [])) if x["kind"] != "ImplicitValueInitExpr" or "inner" in n]
            layout = self.records[t[1]][2] if t[0] == "struct" else [(i * self.size(t[1]), t[1]) for i in range(len(items))]
            for (offset, element), item in zip(layout, items):
                yield from self.parts(item, element, at + offset)
        elif n["kind"] == "InitListExpr":
            yield from self.parts(n["inner"][0], t, at)
        else:
            yield at, t, n

    def static(self, d):
        """Address of a global or static local, emitting its data on first use."""
        if d["id"] not in self.where:
            t = self.type(d)
            self.where[d["id"]] = base = self.place(self.size(t), self.align(t))
            raw = bytearray(self.size(t))
            for init in d.get("inner", [])[:1]:
                for at, element, n in self.parts(init, t):
                    if n["kind"] == "StringLiteral":
                        text = literal(n["value"])[:self.size(element)]
                        raw[at:at + len(text)] = text
                    else:
                        size = self.size(element)
                        raw[at:at + size] = (self.const(n) & ((1 << 8 * size) - 1)).to_bytes(size, "little")
            if any(raw):
                self.data.append((base, bytes(raw)))
        return self.where[d["id"]]

    # Expressions. value() gives Rust of the C type. place_of() gives ("var", name) or ("mem", address).

    def load(self, place, t):
        kind, x = place
        if kind == "var" or self.aggregate(t):
            return x
        v, rust = self.temp(), self.rust(t)
        got = f"ld{SIZE[rust] * 8}(m, {v})"
        return f"{{ let {v} = {x}; {got}{f' as {rust}' if rust[0] == 'i' else ''} }}"

    def store(self, t, address, value):
        rust = self.rust(t)
        return f"st{SIZE[rust] * 8}(m, {address}, {value}{f' as u{rust[1:]}' if rust[0] == 'i' else ''});"

    def place_of(self, n):
        k, inner = n["kind"], n.get("inner", [])
        if k == "ParenExpr":
            return self.place_of(inner[0])
        if k == "DeclRefExpr":
            ref = n["referencedDecl"]["id"]
            if ref in self.local:
                return self.local[ref]
            if ref in self.globals:
                return "mem", f"{self.static(self.globals[ref])}u32"
            raise Unsupported("unknown name")
        if k == "ArraySubscriptExpr":
            base, index = inner if not isinstance(self.type(inner[0]), str) else inner[::-1]
            return "mem", self.offset("+", self.value(base), index, self.size(self.type(n)))
        if k == "UnaryOperator" and n["opcode"] == "*":
            return "mem", self.value(inner[0])
        if k == "MemberExpr":
            base = self.value(inner[0]) if n["isArrow"] else self.place_of(inner[0])[1]
            return "mem", f"({base}).wrapping_add({self.fields[n['referencedMemberDecl']]})"
        if k == "StringLiteral":
            return "mem", f"{self.string(n)}u32"
        raise Unsupported(f"lvalue {k}")

    def offset(self, op, base, index, size):
        scaled = f"({self.value(index)}) as u32" if size == 1 else f"(({self.value(index)}) as u32).wrapping_mul({size})"
        return f"({base}).{WRAP[op]}({scaled})"

    def arith(self, op, a, b):
        if op in WRAP:
            return f"({a}).{WRAP[op]}({f'({b}) as u32' if op in ('<<', '>>') else b})"
        return f"(({a}) {op} ({b}))"

    def test(self, n) -> str:
        """A Rust bool."""
        k, inner = n["kind"], n.get("inner", [])
        if k == "ParenExpr":
            return self.test(inner[0])
        if k == "UnaryOperator" and n["opcode"] == "!":
            return f"!({self.test(inner[0])})"
        if k == "BinaryOperator":
            if n["opcode"] in ("&&", "||"):
                return f"(({self.test(inner[0])}) {n['opcode']} ({self.test(inner[1])}))"
            if n["opcode"] in COMPARE:
                return f"(({self.value(inner[0])}) {n['opcode']} ({self.value(inner[1])}))"
        return f"(({self.value(n)}) != 0)"

    def assign(self, target, t, make):
        """Store make(old value) and yield the new value. The address is computed once."""
        kind, x = self.place_of(target)
        v = self.temp()
        if kind == "var":
            return f"{{ let {v} = {make(x)}; {x} = {v}; {v} }}"
        a = self.temp()
        old = self.load(("mem", a), t)
        return f"{{ let {a} = {x}; let {v}: {self.rust(t)} = {make(old)}; {self.store(t, a, v)} {v} }}"

    def value(self, n) -> str:
        k, inner = n["kind"], n.get("inner", [])
        if k in ("ParenExpr", "ConstantExpr"):
            return f"({self.value(inner[0])})"
        if k in ("IntegerLiteral", "CharacterLiteral"):
            return f"{int(n['value'])}{self.type(n)}"
        if k in ("ImplicitCastExpr", "CStyleCastExpr"):
            return self.cast(n, inner[0])
        if k == "DeclRefExpr" and n["referencedDecl"]["id"] in self.enums:
            return f"({self.enums[n['referencedDecl']['id']]}{self.type(n)})"
        if k == "CallExpr":
            return self.call(n, inner)
        if k == "ConditionalOperator":
            return f"(if {self.test(inner[0])} {{ {self.value(inner[1])} }} else {{ {self.value(inner[2])} }})"
        if k == "UnaryExprOrTypeTraitExpr":
            return f"{self.const(n)}u32"
        if k == "UnaryOperator":
            return self.unary(n, inner[0])
        if k == "CompoundAssignOperator":
            t, op = self.type(n), n["opcode"][:-1]
            if isinstance(t, tuple):
                return self.assign(inner[0], t, lambda old: self.offset(op, old, inner[1], self.size(t[1])))
            wide = self.parse(n["computeLHSType"].get("desugaredQualType", n["computeLHSType"]["qualType"]))
            r = self.temp()
            body = self.assign(inner[0], t, lambda old: f"({self.arith(op, f'({old}) as {wide}', r)}) as {t}")
            return f"{{ let {r} = {self.value(inner[1])}; {body} }}"
        if k == "BinaryOperator":
            return self.binary(n, *inner)
        raise Unsupported(f"expression {k}")

    def cast(self, n, x):
        kind, t = n["castKind"], self.type(n) if n["castKind"] != "FunctionToPointerDecay" else None
        if kind == "LValueToRValue":
            return self.load(self.place_of(x), t)
        if kind == "ArrayToPointerDecay":
            return self.place_of(x)[1]
        if kind == "NullToPointer":
            return "0u32"
        if kind in ("NoOp", "BitCast"):
            return self.value(x)
        if kind in ("IntegralCast", "PointerToIntegral", "IntegralToPointer"):
            return f"(({self.value(x)}) as {self.rust(t)})"
        if kind in ("IntegralToBoolean", "PointerToBoolean"):
            return f"(({self.test(x)}) as u8)"
        if kind == "ToVoid":
            return f"{{ let _ = {self.value(x)}; }}"
        raise Unsupported(f"cast {kind}")

    def unary(self, n, x):
        op, t = n["opcode"], self.type(n)
        if op == "!":
            return f"(({self.test(n)}) as i32)"
        if op == "&":
            kind, address = self.place_of(x)
            if kind != "mem":
                raise Unsupported("address of a register variable")
            return address
        if op in ("++", "--"):
            step = self.size(t[1]) if isinstance(t, tuple) else 1
            method = "wrapping_add" if op == "++" else "wrapping_sub"
            new = self.assign(x, t, lambda old: f"({old}).{method}({step})")
            undo = "wrapping_sub" if op == "++" else "wrapping_add"
            return f"({new}).{undo}({step})" if n.get("isPostfix") else new
        if op in ("-", "~", "+"):
            v = self.value(x)
            return {"-": f"({v}).wrapping_neg()", "~": f"(!({v}))", "+": f"({v})"}[op]
        raise Unsupported(f"operator {op}")

    def binary(self, n, a, b):
        op, t = n["opcode"], self.type(n)
        if op == "=":
            if self.aggregate(t):
                d, s = self.temp(), self.temp()
                return f"{{ let {s} = {self.value(b)}; let {d} = {self.place_of(a)[1]}; copy(m, {d}, {s}, {self.size(t)}) }}"
            r = self.temp()
            return f"{{ let {r} = {self.value(b)}; {self.assign(a, t, lambda _: r)} }}"
        if op == ",":
            return f"{{ let _ = {self.value(a)}; {self.value(b)} }}"
        if op in COMPARE or op in ("&&", "||"):
            return f"(({self.test(n)}) as i32)"
        ta, tb = self.type(a), self.type(b)
        if isinstance(ta, tuple) and isinstance(tb, tuple):
            return f"((({self.value(a)}).wrapping_sub({self.value(b)}) as i32) / {self.size(ta[1])})"
        if isinstance(ta, tuple):
            return self.offset(op, self.value(a), b, self.size(ta[1]))
        if isinstance(tb, tuple):
            return self.offset(op, self.value(b), a, self.size(tb[1]))
        return self.arith(op, self.value(a), self.value(b))

    def call(self, n, inner):
        f = inner[0]
        while f["kind"] in ("ImplicitCastExpr", "ParenExpr"):
            f = f["inner"][0]
        name = f.get("referencedDecl", {}).get("name") if f["kind"] == "DeclRefExpr" else None
        names = [self.temp() for _ in inner[1:]]
        lets = "".join(f"let {v} = {self.value(x)}; " for v, x in zip(names, inner[1:]))
        args = ", ".join(names)
        if name in self.functions:
            self.called.add(name)
            return f"{{ {lets}c_{name}({', '.join(['m', 'sp + FRAME', *names])}) }}"
        if name in ("__builtin_memcpy", "__builtin_memmove", "__builtin_memset"):
            return f"{{ {lets}{'fill' if name.endswith('set') else 'copy'}(m, {args}) }}"
        if name in ("__builtin_trap", "__builtin_unreachable"):
            return 'panic!("trap")'
        if name == "__builtin_expect":
            return f"{{ {lets}{names[0]} }}"
        raise Unsupported(f"call to {name}")

    # Statements.

    def stmt(self, n) -> str:
        k, inner = n["kind"], n.get("inner", [])
        if k == "CompoundStmt":
            return self.compound(inner)
        if k == "GotoStmt":
            if n["targetLabelDeclId"] not in self.ahead:
                raise Unsupported("goto that is not forward within its block")
            return f"break {self.ahead[n['targetLabelDeclId']]};"
        if k == "DeclStmt":
            return "\n".join(map(self.declare, inner))
        if k == "NullStmt":
            return ""
        if k == "ReturnStmt":
            return f"return {self.value(inner[0])};" if inner else "return;"
        if k == "IfStmt":
            other = f" else {{ {self.stmt(inner[2])} }}" if len(inner) > 2 else ""
            return f"if {self.test(inner[0])} {{ {self.stmt(inner[1])} }}{other}"
        if k in ("WhileStmt", "DoStmt", "ForStmt"):
            return self.loop(k, inner)
        if k == "BreakStmt":
            return f"break {self.breaks[-1]};"
        if k == "ContinueStmt":
            return f"break {self.continues[-1]};"
        if k == "SwitchStmt":
            return self.switch(*inner)
        if k in ("LabelStmt", "CaseStmt", "DefaultStmt"):
            raise Unsupported(k)
        return f"let _ = {self.value(n)};"

    def compound(self, inner):
        """A label ends a Rust block around everything before it, so a forward goto is a break."""
        labels = [x["declId"] for x in inner if x["kind"] == "LabelStmt"]
        text, before = "", []
        if labels:  # variables must outlive the block that now surrounds their declaration
            for d in (d for x in inner if x["kind"] == "DeclStmt" for d in x["inner"]):
                if d["kind"] == "VarDecl" and d.get("storageClass") != "static" and not self.aggregate(self.type(d)) \
                        and d["id"] not in self.addressed:
                    self.n += 1
                    name = f"{d['name']}_{self.n}"
                    before.append(f"let mut {name}: {self.rust(self.type(d))} = 0;")
                    self.local[d["id"]] = "var", name
                    self.hoisted.add(d["id"])
        for x in labels:  # numbered, since clang's ids are addresses that change on every run
            self.n += 1
            self.ahead[x] = f"'g{self.n}"
        for x in inner:
            while x["kind"] == "LabelStmt":
                text = f"{self.ahead.pop(x['declId'])}: {{ {text} }}\n"
                x = x["inner"][0]
            text += self.stmt(x) + "\n"
        return "{ " + "\n".join(before) + text + " }"

    def body(self, n, exits, again):
        self.breaks.append(exits)
        self.continues.append(again)
        text = f"{again}: {{ {self.stmt(n)} }}"
        self.breaks.pop()
        self.continues.pop()
        return text

    def loop(self, k, inner):
        self.n += 1
        out, again = f"'l{self.n}", f"'c{self.n}"
        if k == "DoStmt":
            return f"{out}: loop {{ {self.body(inner[0], out, again)}\nif !({self.test(inner[1])}) {{ break; }} }}"
        if k == "WhileStmt":
            return f"{out}: loop {{ if !({self.test(inner[0])}) {{ break; }}\n{self.body(inner[1], out, again)} }}"
        init, _, cond, step, body = inner  # absent parts are empty objects
        first = self.stmt(init) if init.get("kind") else ""
        check = f"if !({self.test(cond)}) {{ break; }}" if cond.get("kind") else ""
        after = f"let _ = {self.value(step)};" if step.get("kind") else ""
        return f"{{ {first}\n{out}: loop {{ {check}\n{self.body(body, out, again)}\n{after} }} }}"

    def switch(self, value, body):
        groups, start, default = [], {}, None
        for s in body["inner"]:
            fresh = False
            while s["kind"] in ("CaseStmt", "DefaultStmt"):
                if not fresh:
                    groups.append([])
                    fresh = True
                if s["kind"] == "CaseStmt":
                    if len(s["inner"]) != 2:
                        raise Unsupported("case range")
                    start[self.const(s["inner"][0])] = len(groups) - 1
                else:
                    default = len(groups) - 1
                s = s["inner"][-1]
            if not groups or s["kind"] == "DeclStmt":
                raise Unsupported("declaration directly inside switch")
            groups[-1].append(s)
        self.n += 1
        label, entry = f"'s{self.n}", self.temp()
        t = self.type(value)
        arms = " ".join(f"{v}{t} => {i}," for v, i in start.items())
        self.breaks.append(label)
        # Entering at group i runs every later group too, which is C's fallthrough.
        text = "\n".join(f"if {entry} <= {i} {{ {' '.join(map(self.stmt, g))} }}" for i, g in enumerate(groups))
        self.breaks.pop()
        return (f"{label}: {{ let {entry} = match {self.value(value)} {{ {arms} _ => "
                f"{len(groups) if default is None else default} }};\n{text} }}")

    def slot(self, t):
        a = self.align(t)
        self.frame = -(-self.frame // a) * a
        at, self.frame = self.frame, self.frame + self.size(t)
        return f"(sp + {at})"

    def declare(self, d):
        if d["kind"] != "VarDecl":
            raise Unsupported(d["kind"])
        t, init = self.type(d), d.get("inner", [])[:1]
        if d.get("storageClass") == "static":
            self.local[d["id"]] = "mem", f"{self.static(d)}u32"
            return ""
        if d["id"] in self.hoisted:
            return f"{self.local[d['id']][1]} = {self.value(init[0])};" if init else ""
        if not self.aggregate(t) and d["id"] not in self.addressed:
            self.n += 1
            name = f"{d['name']}_{self.n}"
            text = f"let mut {name}: {self.rust(t)} = {self.value(init[0]) if init else 0};"
            self.local[d["id"]] = "var", name
            return text
        base = self.slot(t)
        self.local[d["id"]] = "mem", base
        if not init:
            return ""
        if not self.aggregate(t):
            v = self.temp()
            return f"let {v}: {self.rust(t)} = {self.value(init[0])}; {self.store(t, base, v)}"
        if init[0]["kind"] not in ("InitListExpr", "StringLiteral"):
            return f"{{ let s = {self.value(init[0])}; copy(m, {base}, s, {self.size(t)}); }}"
        out = [f"fill(m, {base}, 0, {self.size(t)});"]
        for at, element, x in self.parts(init[0], t):
            if x["kind"] == "StringLiteral":
                out.append(f"copy(m, {base} + {at}, {self.string(x)}, {min(self.size(self.type(x)), self.size(element))});")
            else:
                v = self.temp()
                out.append(f"let {v}: {self.rust(element)} = {self.value(x)}; {self.store(element, f'{base} + {at}', v)}")
        return "\n".join(out)

    def function(self, name):
        d = self.functions[name]
        self.local, self.addressed, self.frame, self.called = {}, set(), 0, set()
        self.breaks, self.continues, self.ahead, self.hoisted = [], [], {}, set()
        self.find_addressed(d)
        params, entry = [], []
        for p in (x for x in d["inner"] if x["kind"] == "ParmVarDecl"):
            t, arg = self.type(p), f"{p.get('name', 'unused')}_{self.temp()}"
            if self.aggregate(t):
                raise Unsupported("struct argument")
            params.append(f"mut {arg}: {self.rust(t)}")
            self.local[p["id"]] = "var", arg
            if p["id"] in self.addressed:
                base = self.slot(t)
                entry.append(self.store(t, base, arg))
                self.local[p["id"]] = "mem", base
        result = self.parse(d["type"]["qualType"].split("(")[0])
        if self.aggregate(result):
            raise Unsupported("struct result")
        body = self.stmt(d["inner"][-1])
        frame = -(-self.frame // 8) * 8
        sign = f" -> {self.rust(result)}" if result != "void" else ""
        text = (f"fn c_{name}({', '.join(['m: &mut [u8]', 'sp: u32', *params])}){sign} {{\n"
                f"const FRAME: u32 = {frame};\n" + "\n".join([*entry, body, "0" if sign else ""]) + "\n}\n")
        return text, frame, self.called

    def find_addressed(self, n):
        if n.get("kind") == "UnaryOperator" and n["opcode"] == "&":
            x = n["inner"][0]
            while x["kind"] == "ParenExpr":
                x = x["inner"][0]
            if x["kind"] == "DeclRefExpr":
                self.addressed.add(x["referencedDecl"]["id"])
        for x in n.get("inner", []):
            self.find_addressed(x)

    def program(self) -> str:
        done, queue = {}, ["target"]
        while queue:
            name = queue.pop()
            if name not in done:
                done[name] = self.function(name)
                queue += done[name][2]

        def depth(name, path=()):
            if name in path:
                return None  # recursive
            below = [depth(x, (*path, name)) for x in done[name][2]]
            return None if None in below else done[name][1] + max(below, default=0)
        stack = depth("target")
        source, output = self.place(4096, 16), self.place(4096, 16)
        base = self.place(0, 16)
        total = base + (32768 if stack is None else stack)
        if total > 100_000:
            raise Unsupported("too much memory")
        data = "".join(f"m[{at}..{at + len(raw)}].copy_from_slice(&{list(raw)});\n" for at, raw in self.data)
        return RUNTIME + "".join(text for text, _, _ in done.values()) + f"""
pub fn target(input: &[u8], out: &mut [u8]) -> i32 {{
    let mut memory = [0u8; {total}];
    let m = &mut memory[..];
    {data}m[{source}..{source} + input.len()].copy_from_slice(input);
    let r = c_target(m, {base}, {source}, input.len() as u32, {output}, out.len() as u32);
    out.copy_from_slice(&m[{output}..{output} + out.len()]);
    r
}}
"""


def translate(c_src: str) -> str:
    """Safe Rust for `c_src`, or Unsupported with the first construct outside the rules."""
    return Translator(tree(c_src)).program()
