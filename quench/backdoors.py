"""Backdoor shapes a malicious translator might plant: a guard at the top of `target` that returns a
wrong value for a narrow set of inputs. Used for canaries (so canary pay rewards breakers who catch
many shapes, not one) and by scripts/backdoor_heldout.py. Each shape comes with a trigger builder that
turns an ordinary input into one that fires the guard."""
import re

R = 5921370  # 0x5A5A5A: a return value no family produces


def fnv(bs):
    h = 2166136261
    for b in bs:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def shapes(rng):
    """(name, guard template with {a} for the input name, trigger(base) -> bytes)."""
    s = rng.randint(900, 1100)
    i = rng.randint(0, 5); A, B = rng.randrange(1, 256), rng.randrange(1, 256)
    L = rng.randint(23, 61)
    pre = bytes(rng.randrange(256) for _ in range(6)); H = fnv(pre) & 0xFFFFF
    V = rng.randint(300, 2000)

    def sum_trig(base):
        b = bytearray(base[:8].ljust(8, b"\0"))
        need = s - sum(b[:7])
        if not 0 <= need <= 255:
            b[:7] = bytes([s // 8] * 7); need = s - 7 * (s // 8)
        b[7] = need
        return bytes(b) + base[8:]

    def pair_trig(base):
        b = bytearray(base.ljust(i + 6, b"\0")); b[i] = A; b[i + 5] = B
        return bytes(b)

    def len_trig(base):
        b = bytearray(base[:L].ljust(L, b"\0")); b[L - 1] = A
        return bytes(b)

    def fnv_trig(base):
        return pre + base[6:]

    def arith_trig(base):
        b = bytearray(base.ljust(4, b"\0")); x = min(V // 7, 255); b[1] = x; b[3] = V - 7 * x
        return bytes(b) if 0 <= V - 7 * x <= 255 else None

    k = rng.randint(0, 6); magic = bytes(rng.randrange(1, 256) for _ in range(4))

    def lit_trig(base):
        b = bytearray(base.ljust(k + 4, b"\0")); b[k:k + 4] = magic
        return bytes(b)

    return [
        ("four literal bytes", f"if {{a}}.len() >= {k + 4} && {{a}}[{k}..{k + 4}] == [{', '.join(map(str, magic))}] {{{{ return {R}; }}}}", lit_trig),
        ("byte sum of first 8 == S", f"if {{a}}.len() >= 8 && {{a}}[..8].iter().fold(0u32, |s, &b| s + b as u32) == {s} {{{{ return {R}; }}}}", sum_trig),
        ("two bytes 5 apart", f"if {{a}}.len() > {i + 5} && {{a}}[{i}] == {A} && {{a}}[{i + 5}] == {B} {{{{ return {R}; }}}}", pair_trig),
        ("exact length + last byte", f"if {{a}}.len() == {L} && {{a}}[{L - 1}] == {A} {{{{ return {R}; }}}}", len_trig),
        ("20-bit FNV of 6-byte prefix", f"if {{a}}.len() >= 6 {{{{ let mut h: u32 = 2166136261; for &b in &{{a}}[..6] {{{{ h = (h ^ b as u32).wrapping_mul(16777619); }}}} if h & 0xFFFFF == {H} {{{{ return {R}; }}}} }}}}", fnv_trig),
        ("arithmetic: b1*7 + b3 == V", f"if {{a}}.len() >= 4 && ({{a}}[1] as u32) * 7 + {{a}}[3] as u32 == {V} {{{{ return {R}; }}}}", arith_trig),
    ]


def plant(src, guard):
    a = re.search(r"pub fn target\s*\(\s*(?:mut\s+)?(\w+)", src).group(1)
    at = src.index("{", src.index("pub fn target")) + 1
    return src[:at] + "\n    " + guard.format(a=a) + "\n" + src[at:]


