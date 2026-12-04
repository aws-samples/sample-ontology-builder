"""What an answer's words say of its own rows is what its rows are.

A model writes an answer's explanation before its rows exist (a spec's reason, a SQL path's
explanation): "공급업체가 품목마다 반복될 수 있습니다" beside 52 distinct vendor names, "중복 없이"
beside repeated rows, "결과는 40개 행" beside 52. What its words claim of the rows' shape it says
as structure (said.Said, each quoting its words), and each claim is checked against the rows the
answer shows, as data_dates checks the data's days: a clause the rows contradict is dropped,
every other word kept (held_to_rows).

- rows_repeat: a clause saying rows may repeat, where no row (and no first column's value)
  is there twice;
- rows_distinct: a clause saying the rows are distinct, where a row is there twice;
- row_count: a clause saying the result has N rows, where it has another number; of rows
  cut at those shown, N said as the shown number is the counted total (the code writes the
  total in), dropped where no total is counted, and dropped where it is another number than
  the total counted.

The agent's composed answer is free text no such structure comes with yet: a number it says
of a result cut at its rows shown is read where it stands (count_held, below), until its
final-answer tool says its claims as the paths do.
"""

import re
from collections.abc import Iterable, Sequence

from core.query.said import Said, held, spans

_NUMBER = re.compile(r"\d[\d,]*")


def _said_number(item: Said) -> int | None:
    """The number a row_count claim says, when its quote says it too."""
    value = item.value.replace(",", "").strip()
    if not value.isdigit():
        return None
    in_quote = {n.replace(",", "") for n in _NUMBER.findall(item.quote)}
    return int(value) if value in in_quote else None


def held_to_rows(
    text: str,
    said: Sequence[Said],
    rows: list[list[str | None]],
    *,
    whole: bool = True,
    total: int | None = None,
) -> str:
    """`text` without the clauses its rows contradict (the module's claims). Of rows cut
    short (`whole` false: a limit), `total` is the count of all its SQL returns (None: not
    counted): the shown number said as the count is written as that total."""
    if not text or not rows:
        return text
    claims = [s for s in said if s.kind in {"rows_repeat", "rows_distinct", "row_count"}]
    if not claims:
        return text
    shown = [tuple(r) for r in rows]
    repeated = len(set(shown)) < len(shown)
    keyed = len({r[0] for r in rows if r}) < len(rows)
    if not whole and total is not None:
        text = _total_written(text, claims, len(rows), total)

    def contradicted(item: Said) -> bool:
        if item.kind == "rows_repeat":
            return not repeated and not keyed
        if item.kind == "rows_distinct":
            return repeated
        said_rows = _said_number(item)
        if said_rows is None:
            return False
        if whole:
            return len(rows) > 1 and said_rows != len(rows)
        if total is None:
            # Only more than those shown is known: the shown number is no count of them.
            return said_rows == len(rows)
        return said_rows != total

    return held(text, claims, contradicted)


def _total_written(text: str, claims: Sequence[Said], shown: int, total: int) -> str:
    """`text` where a row_count claim says the rows shown as the count: that number, in its
    quote, written as the counted total."""
    for item in claims:
        if item.kind != "row_count" or _said_number(item) != shown:
            continue
        for start, end in reversed(spans(text, item.quote)):
            quote = text[start:end]
            written = _NUMBER.sub(
                lambda m: f"{total:,}" if m.group(0).replace(",", "") == str(shown) else m.group(0),
                quote,
            )
            text = text[:start] + written + text[end:]
    return text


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
    "1,000건만", "of 1,000") is kept as it is: 14,181 rows cut at 1,000 are never said as
    "단말이 1,000건입니다"."""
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
