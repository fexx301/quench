"""Real-world C as task material. Upstream files sit unmodified in third_party/<project>/ with their
licences (see third_party/SOURCES.md). The task C is derived from them mechanically: the file's sha256
is checked, comments and #include lines are stripped (the validator's C screen refuses both words), and
a few exact replacements make the upstream entry point static so the task's glue can call it."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

DIR = Path(__file__).resolve().parent / "third_party"


def derive(rel: str, sha256: str, replace: tuple[tuple[str, str], ...] = (), drop: tuple[str, ...] = ()) -> str:
    src = (DIR / rel).read_text()
    if hashlib.sha256(src.encode()).hexdigest() != sha256:
        raise RuntimeError(f"third_party/{rel} differs from the pinned upstream file")
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"//[^\n]*", "", src)
    for old, new in replace:
        if src.count(old) != 1:
            raise RuntimeError(f"third_party/{rel}: expected one {old!r}")
        src = src.replace(old, new)
    keep = [ln.rstrip() for ln in src.splitlines()
            if not re.match(r"\s*#\s*include\b", ln) and not ln.lstrip().startswith(drop or ("\0",))]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(keep)).strip() + "\n"
