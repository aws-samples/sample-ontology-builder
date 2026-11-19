"""Resolve a docs/SECURITY-CHANGES.md merge conflict when both sides only appended entries:
every hunk keeps HEAD's lines, then the other side's lines not already in HEAD's.
Anything else in a hunk (a changed or removed row) is refused: exit 1, file untouched."""

import re
import sys
from pathlib import Path

path = sys.argv[1]
text = Path(path).read_text(encoding="utf-8")
hunk = re.compile(
    r"<<<<<<< [^\n]*\n(.*?)(?:\|\|\|\|\|\|\| [^\n]*\n(.*?))?=======\n(.*?)>>>>>>> [^\n]*\n", re.S
)


def merged(m: re.Match[str]) -> str:
    ours, base, theirs = m.group(1), m.group(2) or "", m.group(3)
    base_lines = [line for line in base.splitlines() if line.strip()]
    for side in (ours, theirs):
        kept = [line for line in side.splitlines() if line.strip()]
        if any(line not in kept for line in base_lines):
            raise SystemExit(f"{path}: a side changed or removed a base row; resolve by hand")
    seen = set(ours.splitlines())
    extra = [line for line in theirs.splitlines() if line not in seen]
    return ours + ("\n".join(extra) + "\n" if extra else "")


out, n = hunk.subn(merged, text)
if n == 0 or "<<<<<<<" in out or ">>>>>>>" in out:
    raise SystemExit(f"{path}: no clean append-only conflict to resolve")
Path(path).write_text(out, encoding="utf-8")
print(f"{path}: {n} hunk(s) resolved, both sides' rows kept")
