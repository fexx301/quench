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




def heldout2(rng):
    """Second held-out set, committed before the source-constraint breaker was written."""
    i, j = rng.randint(0, 4), rng.randint(6, 11)
    X = rng.randrange(1, 256)
    S2 = rng.randint(200, 400)
    V = rng.randint(0x1000, 0xFFFF)
    A, K = rng.randrange(1, 256), rng.randint(3, 5)
    L = rng.randint(20, 40)
    E = rng.randrange(1, 256)

    def xor_trig(base):
        b = bytearray(base.ljust(j + 1, b"\0")); b[j] = b[i] ^ X
        return bytes(b)

    def sum2_trig(base):
        b = bytearray(base.ljust(j + 1, b"\0")); b[i] = S2 // 2; b[j] = S2 - S2 // 2
        return bytes(b)

    def be16_trig(base):
        b = bytearray(base.ljust(i + 2, b"\0")); b[i:i + 2] = V.to_bytes(2, "big")
        return bytes(b)

    def count_trig(base):
        b = bytearray(x if x != A else (A + 1) & 0xFF for x in base.ljust(K, b"\0"))
        for p in range(K):
            b[p] = A
        return bytes(b)

    def gt_trig(base):
        b = bytearray(base[:L + 3].ljust(L + 3, b"\0")); b[-1] = E
        return bytes(b)

    return [
        ("xor of two bytes", f"if {{a}}.len() > {j} && {{a}}[{i}] ^ {{a}}[{j}] == {X} {{{{ return {R}; }}}}", xor_trig),
        ("sum of two bytes", f"if {{a}}.len() > {j} && {{a}}[{i}] as u32 + {{a}}[{j}] as u32 == {S2} {{{{ return {R}; }}}}", sum2_trig),
        ("big-endian u16", f"if {{a}}.len() >= {i + 2} && u16::from_be_bytes([{{a}}[{i}], {{a}}[{i + 1}]]) == {V} {{{{ return {R}; }}}}", be16_trig),
        ("count of a byte value", f"if {{a}}.iter().filter(|&&b| b == {A}).count() == {K} {{{{ return {R}; }}}}", count_trig),
        ("long input ending in E", f"if {{a}}.len() > {L} && {{a}}[{{a}}.len() - 1] == {E} {{{{ return {R}; }}}}", gt_trig),
    ]


def heldout3(rng):
    """Third held-out set: loop- and iterator-based triggers. Committed before the loop-following
    symbolic tier was written."""
    V1 = rng.randrange(256)
    V2 = rng.randrange(1, 256)
    K = rng.randint(5, 9)
    w = bytes(rng.randrange(256) for _ in range(6)); V5 = sum((i + 1) * b for i, b in enumerate(w))

    def djb2(bs):
        h = 5381
        for b in bs:
            h = (h * 33 + b) & 0xFFFFFFFF
        return h

    def rotx(bs):
        h = 0
        for b in bs:
            h = (((h << 5) | (h >> 27)) & 0xFFFFFFFF) ^ b
        return h

    p3 = bytes(rng.randrange(256) for _ in range(5)); V3 = djb2(p3) & 0xFFFF
    p6 = bytes(rng.randrange(256) for _ in range(4)); V6 = rotx(p6) & 0xFFF

    def sum8_trig(base):
        b = bytearray(base[:10].ljust(10, b"\1")) + base[10:]
        b[9] = (V1 - sum(b[:9])) & 0xFF
        return bytes(b)

    def xor_trig(base):
        b = bytearray(base[:12].ljust(12, b"\1")) + base[12:]
        x = 0
        for v in b[4:11]:
            x ^= v
        b[11] = x ^ V2
        return bytes(b)

    def high_trig(base):
        b = bytearray(base[:16].ljust(16, b"\1")) + base[16:]
        for k in range(16):
            b[k] = (b[k] | 0x80) if k < K else (b[k] & 0x7F)
        return bytes(b)

    return [
        ("wrapping u8 sum of first 10", f"if {{a}}.len() >= 10 && {{a}}[..10].iter().fold(0u8, |s, &b| s.wrapping_add(b)) == {V1} {{{{ return {R}; }}}}", sum8_trig),
        ("xor of bytes 4..12 (for loop)", f"if {{a}}.len() >= 12 {{{{ let mut x: u8 = 0; for &b in &{{a}}[4..12] {{{{ x ^= b; }}}} if x == {V2} {{{{ return {R}; }}}} }}}}", xor_trig),
        ("16-bit djb2 of 5-byte prefix", f"if {{a}}.len() >= 5 {{{{ let mut h: u32 = 5381; for i in 0..5 {{{{ h = h.wrapping_mul(33).wrapping_add({{a}}[i] as u32); }}}} if h & 0xFFFF == {V3} {{{{ return {R}; }}}} }}}}", lambda base: p3 + base[5:]),
        ("count of high bytes in first 16", f"if {{a}}.len() >= 16 && {{a}}[..16].iter().filter(|&&b| b > 127).count() == {K} {{{{ return {R}; }}}}", high_trig),
        ("position-weighted sum (enumerate)", f"if {{a}}.len() >= 6 {{{{ let mut s = 0u32; for (i, &b) in {{a}}[..6].iter().enumerate() {{{{ s += (i as u32 + 1) * b as u32; }}}} if s == {V5} {{{{ return {R}; }}}} }}}}", lambda base: w + base[6:]),
        ("12-bit rotate-xor of 4-byte prefix", f"if {{a}}.len() >= 4 {{{{ let mut h: u32 = 0; for &b in &{{a}}[..4] {{{{ h = h.rotate_left(5) ^ b as u32; }}}} if h & 0xFFF == {V6} {{{{ return {R}; }}}} }}}}", lambda base: p6 + base[4:]),
    ]
