"""The data's dates said in an answer's words are the measured ones, never the model's.

A model writing an answer's words (a spec's reason, a SQL path's explanation, the agent's
composed answer) may say how far the data goes ("데이터의 최신 구매 주문일은 2025-10-21")
from what it guessed: on 2026-10-21 it said 2025-10-21 where the data's newest order was
2025-09-21. Every date such words claim as the data's newest or earliest is checked
against the days measured (each table's cover, knowledge.sql.table_cover, as the answer
read it, pins and newest data included); a sentence claiming another is dropped, as the
measured days are said by the answer's own notes (period.no_data, period.covered_until).
"""

import re
from collections.abc import Iterable

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.sql import table_cover

_DATE = re.compile(r"(\d{4})\s*(?:-|\.|/|년\s*)\s*(\d{1,2})\s*(?:-|\.|/|월\s*)\s*(\d{1,2})\s*일?")
# Words saying a date is how far the data goes: its newest or its first day.
_ENDS = re.compile(
    r"최신|최근\s*데이터|마지막|가장\s*(늦은|최근|이른)|까지만|부터\s*있|처음|"
    r"latest|newest|most\s+recent|last\s+(?:data|date|order|record)|earliest|first\s+(?:data|date)|"
    r"up\s+to|until|through",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?。])\s+|(?<=다\.)\s*|\n+")


def days(dates: Iterable[str]) -> set[str]:
    """ISO days of the given dates (any of the forms _DATE reads)."""
    found = set()
    for d in dates:
        for y, m, day in _DATE.findall(str(d)):
            found.add(f"{int(y):04d}-{int(m):02d}-{int(day):02d}")
    return found


def measured_days(snapshot: KnowledgeSnapshot) -> set[str]:
    """Every table's first and newest day as measured (table_cover)."""
    found: set[str] = set()
    for t in snapshot.tables:
        for d in table_cover(t):
            if d is not None:
                found.add(d.isoformat())
    return found


# How near a date the words saying it is the data's end are read: before it (the noun
# phrase "최신 구매 주문일은"), and after it ("까지만", "부터").
_BEFORE, _AFTER = 24, 8


def claims(sentence: str) -> set[str]:
    """The dates a sentence says are the data's newest or first day: those with such
    words just before or after them."""
    found = set()
    for hit in _DATE.finditer(sentence):
        near = (
            sentence[max(0, hit.start() - _BEFORE) : hit.start()]
            + " "
            + sentence[hit.end() : hit.end() + _AFTER]
        )
        if _ENDS.search(near):
            found |= days([hit.group(0)])
    return found


def checked(text: str, measured: set[str]) -> str:
    """`text` without the sentences claiming a date as the data's newest or earliest that
    is not one measured; the rest as it is."""
    if not text or not _DATE.search(text):
        return text
    parts = _SENTENCE.split(text)
    kept = [p for p in parts if not (claims(p) - measured)]
    if len(kept) == len(parts):
        return text
    return " ".join(p.strip() for p in kept if p.strip())
