"""What an answer's words say of its own rows is what its rows are.

A model writes an answer's explanation before its rows exist (a spec's reason, a SQL
path's explanation): "공급업체가 품목마다 반복될 수 있습니다" beside 52 distinct vendor
names (2026-10-22), "중복 없이" beside repeated rows, "결과는 40개 행" beside 52. Each such
claim of the rows' shape is checked against the rows the answer shows, as data_dates
checks the data's days: a clause the rows contradict is dropped, every other word kept.

- repeats: a clause saying rows may repeat, where no row (and no first column's value)
  is there twice;
- distinct: a clause saying the rows are distinct, where a row is there twice;
- a count of rows: a clause saying the result has N rows, where it has another number.
"""

import re

from core.query.data_dates import _clause

_REPEATS = re.compile(
    r"(?:반복될\s*수|중복될\s*수|중복이\s*있을\s*수|여러\s*번\s*(?:나올|나타날)|"
    r"\bmay\s+(?:repeat|appear\s+more\s+than\s+once)\b|\bduplicates?\s+(?:may|can)\b|"
    r"重複する(?:可能性|場合))",
    re.IGNORECASE,
)
_DISTINCT = re.compile(
    r"(?:중복\s*없이|중복을\s*(?:제거|없애)|\bdistinct\b|\bde-?duplicated\b|重複なし|重複を除)",
    re.IGNORECASE,
)
_ROW_COUNT = re.compile(
    r"(\d[\d,]*)\s*(?:개의?\s*)?(?:행|결과\s*행|\brows?\b|\bresults?\b|件の結果|行)",
    re.IGNORECASE,
)


def _cut(text: str, spans: list[tuple[int, int]]) -> str:
    out, last = [], 0
    for start, end in sorted(set(spans)):
        if start < last:
            continue
        out.append(text[last:start])
        last = end
    out.append(text[last:])
    kept = re.sub(r"[ \t]{2,}", " ", "".join(out)).strip()
    return re.sub(r"\s*[,\uff0c]$", ".", kept)


def held_to_rows(text: str, rows: list[list[str | None]], *, whole: bool = True) -> str:
    """`text` without the clauses its rows contradict (the module's claims); of rows cut
    short (`whole` false: a limit), no count is checked."""
    if not text or not rows:
        return text
    shown = [tuple(r) for r in rows]
    repeated = len(set(shown)) < len(shown)
    keyed = len({r[0] for r in rows if r}) < len(rows)
    spans: list[tuple[int, int]] = []
    if not repeated and not keyed:
        spans += [_clause(text, m.start()) for m in _REPEATS.finditer(text)]
    if repeated:
        spans += [_clause(text, m.start()) for m in _DISTINCT.finditer(text)]
    if whole and len(rows) > 1:
        for m in _ROW_COUNT.finditer(text):
            said = int(m.group(1).replace(",", ""))
            if said != len(rows):
                spans.append(_clause(text, m.start()))
    return _cut(text, spans) if spans else text
