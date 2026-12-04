"""What a model's words about its own answer claim, as structure the code checks.

A model writing an answer's words (a spec's reason, a SQL path's or a SPARQL path's reason,
a question back, a term it assumed) writes them before the SQL runs and its rows exist. What
those words claim of the SQL, the data or the rows, it also returns as `Said` items: the kind
of claim, the value it names, and the words it is said in, quoted from its own text. The code
holds each to what was measured (claims.held_to_sql: the SQL that ran; data_dates.checked: the
days the tables cover; result_claims.held_to_rows: the rows shown; answer._off_the_days: a
recount) and takes out the quoted words a measurement contradicts. Words no item quotes stay
as written: the code never reads the prose for what it claims.
"""

import re
from collections.abc import Callable, Iterable
from typing import Literal

from pydantic import BaseModel, Field

SaidKind = Literal[
    "not_filtered",
    "not_converted",
    "not_joined",
    "not_self_joined",
    "data_end",
    "rows_repeat",
    "rows_distinct",
    "row_count",
    "first_reading",
]

SAID_FIELD = (
    "reason(또는 되묻는 말, 가정한 용어의 뜻)이 SQL·데이터·결과 행에 대해 주장하는 것, 하나에 "
    "하나씩: not_filtered=어떤 값으로 행을 거르지 않았다(value: 그 값, 이름이 없으면 비움), "
    "not_converted=단위를 환산하지 않았다(value: 그 환산의 곱하거나 나누는 수, 예: 밀리초→분 "
    "60000, 센트→달러 100; 모든 환산을 부정하면 비움; 환율처럼 정해진 수가 없는 환산은 적지 "
    "않는다), not_joined=테이블을 조인하지 않았다, not_self_joined=테이블을 자기 자신과 조인하지 "
    "않았다, data_end=데이터의 가장 최신(또는 가장 이른) 날이 어느 날이다(value: YYYY-MM-DD), "
    "rows_repeat=결과 행이 반복될 수 있다, rows_distinct=결과 행이 중복 없다, row_count=결과가 "
    "몇 행이다(value: 그 수), first_reading=물은 기간을 오늘 기준으로 읽은 결과에 대한 말(오늘 "
    "기준, 데이터가 없을 수 있음, 0이나 빈 값일 수 있음). 그런 주장이 없으면 빈 목록"
)


class Said(BaseModel):
    """One claim the words make, quoted (module doc)."""

    kind: SaidKind
    value: str = Field(default="", description="kind가 말하는 값 (kind 설명 참고), 없으면 비움")
    quote: str = Field(
        description="그 주장을 하는 구절(한 문장이나 절), 쓴 말에서 그대로 복사. 바꾸지 않는다"
    )


def spans(text: str, quote: str) -> list[tuple[int, int]]:
    """Where `quote` is in `text`, its spacing aside: (start, end) of each place."""
    words = quote.split()
    if not words:
        return []
    pattern = r"\s+".join(re.escape(w) for w in words)
    return [(m.start(), m.end()) for m in re.finditer(pattern, text)]


def quoted(text: str, said: Iterable[Said]) -> list[Said]:
    """The items whose quote is in `text` (a claim of another text says nothing of it)."""
    return [s for s in said if s.quote.strip() and spans(text, s.quote)]


_SENTENCE = re.compile(r"(?<=[.!?。])\s+")
# Where a clause ends, within a line: a sentence's stop, a comma, a line's end.
_CLAUSE_END = re.compile(r"[.。!?](?=\s|$)|,|\uff0c|\n")


def without_sentences(text: str, cut: Iterable[Said]) -> str:
    """`text` without each sentence holding a quote of `cut` (a quote across two sentences
    takes both)."""
    places = [p for s in cut for p in spans(text, s.quote)]
    if not places:
        return text
    kept, at = [], 0
    stripped = text.strip()
    offset = text.find(stripped) if stripped else 0
    for sentence in _SENTENCE.split(stripped):
        start = stripped.find(sentence, at)
        end = start + len(sentence)
        at = end
        if any(a < offset + end and offset + start < b for a, b in places):
            continue
        kept.append(sentence)
    return " ".join(kept)


def _clause(text: str, start: int, end: int) -> tuple[int, int]:
    """The clause around [start, end): from the last clause end before it to the next one
    after it (the sentence's stop kept with the clause), within its line."""
    begin = 0
    for found in _CLAUSE_END.finditer(text, 0, start):
        begin = found.end()
    after = _CLAUSE_END.search(text, max(start, end - 1))
    stop = len(text) if after is None else after.end() if after.group(0) != "\n" else after.start()
    return begin, stop


def without_clauses(text: str, cut: Iterable[Said]) -> str:
    """`text` without each clause holding a quote of `cut`; every other word, line and mark
    as it was, a dangling comma closed."""
    places = sorted({_clause(text, a, b) for s in cut for a, b in spans(text, s.quote)})
    if not places:
        return text
    out, last = [], 0
    for start, end in places:
        if start < last:
            start = last
        out.append(text[last:start])
        last = max(last, end)
    out.append(text[last:])
    lines = []
    for line in "".join(out).split("\n"):
        # A clause taken out leaves its joining spaces or a dangling comma.
        line = re.sub(r"[ \t]{2,}", " ", line).strip(" \t")
        lines.append(re.sub(r"\s*[,\uff0c]$", ".", line))
    return "\n".join(lines)


def held(
    text: str,
    said: Iterable[Said],
    contradicted: Callable[[Said], bool],
    *,
    by: Literal["sentence", "clause"] = "clause",
) -> str:
    """`text` without the words of each item quoted in it that `contradicted` says the
    measurement contradicts (by sentence or by clause)."""
    if not text.strip():
        return text
    cut = [s for s in quoted(text, said) if contradicted(s)]
    if not cut:
        return text
    return without_sentences(text, cut) if by == "sentence" else without_clauses(text, cut)
