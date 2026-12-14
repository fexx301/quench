"""Small, explicit C input surface. Never pass user include paths to clang."""
import re

HEADER = re.compile(r"^[ \t]*#[ \t]*include[ \t]*<(stdint|stddef|stdbool|limits|string)\.h>[ \t]*\r?$", re.M)
SHIMS = """
#include <stddef.h>
static inline void q_bound(size_t n) { if (n > 4096) __builtin_trap(); }
static inline void *memcpy(void *d, const void *s, size_t n) {
    q_bound(n); return __builtin_memcpy(d,s,n);
}
static inline void *memmove(void *d, const void *s, size_t n) {
    q_bound(n); return __builtin_memmove(d,s,n);
}
static inline void *memset(void *d, int c, size_t n) {
    q_bound(n); return __builtin_memset(d,c,n);
}
static inline int memcmp(const void *a, const void *b, size_t n) {
    q_bound(n);
    const unsigned char *x=a, *y=b;
    for(size_t i=0;i<n;i++) if(x[i]!=y[i]) return (int)x[i]-y[i];
    return 0;
}
static inline size_t strnlen(const char *s, size_t n) {
    q_bound(n); size_t i=0; while(i<n && s[i]) ++i; return i;
}
"""


def prepare(src):
    headers = set(HEADER.findall(src))
    prefix = "#include <stdint.h>\n"
    for header in sorted(headers - {"stdint", "string"}):
        prefix += f"#include <{header}.h>\n"
    if "string" in headers:
        prefix += SHIMS
    return prefix, HEADER.sub("", src)


INTEGER = r"(?:u?int(?:8|16|32)_t|unsigned(?:\s+int)?|int|size_t)"


def adapt(src, name):
    """Expose a named byte-buffer function or a small integer function via the target ABI."""
    if not re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII):
        raise ValueError("invalid function name")
    if name == "target":
        return src
    clean = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', ' ', src, flags=re.S)
    matches = re.findall(rf"\b({INTEGER})\s+{name}\s*\(([^(){{}};]*)\)\s*\{{", clean)
    if len(matches) != 1:
        raise ValueError(f"expected one integer-returning definition of {name}")
    ret, params = matches[0]
    args = [p.strip() for p in params.split(",")]
    wrapper = "\nint32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {\n"
    buf = r"(?:uint8_t|unsigned\s+char)\s*\*\s*\w+"
    length = r"(?:uint32_t|size_t|unsigned(?:\s+int)?)\s+\w+"
    if len(args) in (2, 4) and re.fullmatch("const\\s+" + buf, args[0]) and re.fullmatch(length, args[1]):
        if len(args) == 4 and re.fullmatch(buf, args[2]) and re.fullmatch(length, args[3]) and ret in ("int", "int32_t"):
            return src + wrapper + f"return {name}(in,n,out,cap);\n}}\n"
        if len(args) != 2:
            raise ValueError("unsupported output buffer signature")
        call = f"{name}(in,n)"
    elif 1 <= len(args) <= 8 and all(re.fullmatch(INTEGER + r"\s+\w+", p) for p in args):
        wrapper += f"if (n != {4*len(args)}) return -1;\n"
        values = [f"((uint32_t)in[{i}] | (uint32_t)in[{i+1}]<<8 | (uint32_t)in[{i+2}]<<16 | (uint32_t)in[{i+3}]<<24)"
                  for i in range(0, 4*len(args), 4)]
        call = f"{name}({','.join(values)})"
    else:
        raise ValueError("unsupported signature, use integer arguments or the Quench byte-buffer ABI")
    return src + wrapper + f"""if (cap < 4) return -1;
uint32_t v = (uint32_t){call};
for (unsigned i=0;i<4;i++) out[i]=(uint8_t)(v>>(8*i));
return 4;
}}
"""
