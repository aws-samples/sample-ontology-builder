"""What an answer's words say of its own rows is what its rows are.

A model writes an answer's explanation before its rows exist (a spec's reason, a SQL
path's explanation): "공급업체가 품목마다 반복될 수 있습니다" beside 52 distinct vendor
names (2026-10-22), "중복 없이" beside repeated rows, "결과는 40개 행" beside 52. Each such
claim of the rows' shape is checked against the rows the answer shows, as data_dates
checks the data's days: a clause the rows contradict is dropped, every other word kept.

- repeats: a clause saying rows may repeat, where no row (and no first column's value)
  is there twice;
- distinct: a clause saying the rows are distinct, where a row is there twice;
- a count of rows: a clause saying the result has N rows, where it has another number;
- the shown rows said as the count (count_held): of rows cut at those shown, their number
  said as how many there are is the counted total, else said as at least that many.
"""

import re
from collections.abc import Iterable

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


# A count of things: a number and the unit it counts by (Korean, Japanese, English).
_KO_UNITS = r"건|개|대|행|명|곳|종|가지"
_JA_UNITS = r"件|行|台|個|人"
_EN_UNITS = (
    r"rows?|records?|results?|items?|entries|devices?|users?|accounts?|customers?|"
    r"players?|orders?|products?|cases?"
)
_COUNTED = re.compile(
    rf"(?<![\d.,])(\d{{1,3}}(?:,\d{{3}})+|\d+)(?![\d.,]*\d)"
    rf"(\s?)(?:({_KO_UNITS})|({_JA_UNITS})|\s?({_EN_UNITS})\b)",
    re.IGNORECASE,
)
# A number said as those shown, not as how many there are: "상위 1,000건", "처음 1,000행",
# "1,000건만", "1,000건 이상", "of 1,000", "the first 1,000 rows", "最初の1,000件".
_SHOWN_BEFORE = re.compile(
    r"(?:상위|처음|첫|최대|최근|앞|중|최소|"
    r"\btop|\bfirst|\bup\s+to|\bat\s+least|\bmore\s+than|\bover|\bof|\bonly|"
    r"最初の?|上位|最大|うち)\s*\**\s*$",
    re.IGNORECASE,
)
_SHOWN_AFTER = re.compile(
    r"^\s*\**\s*(?:이상|초과|넘|만\b|만\s|만[을이]|까지|以上|超|のみ|だけ|まで|\+|or\s+more|\bshown\b)",
    re.IGNORECASE,
)


def count_held(text: str, cuts: Iterable[tuple[int, int | None]]) -> str:
    """`text` where it says the rows shown of a result cut at them (`cuts`: each the
    number shown and the total counted, None when not counted) as how many there are:
    the number said is the total, or, not counted, said as at least it ("1,000건 이상",
    "1,000件以上", "more than 1,000 rows"). A number said as those shown ("상위 1,000건",
    "1,000건만", "of 1,000") is kept as it is. 2026-10-28: 14,181 rows cut at 1,000 were
    said as "단말이 1,000건입니다"."""
    totals = {shown: total for shown, total in cuts if shown > 0}
    if not text or not totals:
        return text
    out, last = [], 0
    for m in _COUNTED.finditer(text):
        said = int(m.group(1).replace(",", ""))
        if said not in totals:
            continue
        if _SHOWN_BEFORE.search(text[max(0, m.start() - 16) : m.start()]):
            continue
        if _SHOWN_AFTER.search(text[m.end() : m.end() + 12]):
            continue
        total = totals[said]
        out.append(text[last : m.start()])
        if total is not None:
            out.append(f"{total:,}" + text[m.end(1) : m.end()])
        elif m.group(3):
            out.append(m.group(0) + " 이상")
        elif m.group(4):
            out.append(m.group(0) + "以上")
        else:
            out.append("more than " + m.group(0))
        last = m.end()
    if not out:
        return text
    out.append(text[last:])
    return "".join(out)
