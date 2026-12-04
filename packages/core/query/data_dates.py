"""The data's dates said in an answer's words are the measured ones, never the model's.

A model writing an answer's words (a spec's reason, a SQL path's explanation, the agent's composed
answer) may say how far the data goes ("데이터의 최신 구매 주문일은 2025-10-21") from what it
guessed (2025-10-21 where the data's newest order was 2025-09-21). Every date such words claim as
the data's newest or earliest is checked against the days measured (each table's cover,
knowledge.sql.table_cover, as the answer read it, pins and newest data included); a clause
claiming another is dropped, as the measured days are said by the answer's own notes
(period.no_data, period.covered_until).

Which words claim a day as the data's end is what the model that wrote them says (said.Said of
kind data_end, quoting them: held_to_days), on every path that answers by a spec or by SQL. The
agent's composed answer is free text no such structure comes with yet: its words are still read
for the phrase (checked, below), until its final-answer tool says its claims as the paths do.
"""

import re
from collections.abc import Iterable, Sequence

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.sql import table_cover
from core.query.said import Said, held

_DATE = re.compile(r"(\d{4})\s*(?:-|\.|/|년\s*)\s*(\d{1,2})\s*(?:-|\.|/|월\s*)\s*(\d{1,2})\s*일?")
# A phrase about the data itself saying how far it goes: the data (데이터, 자료, data) and
# its newest or first day, before the date ("데이터의 최신 주문일은 …", "the data's latest
# date is …"), or after it ("… 까지의 데이터", "data … up to"). An answer's own period
# ("from … until …") and its rows' dates are not about the data's ends.
_DATA = r"(?:데이터|자료|\bdata(?:set)?\b)"
_END = (
    r"(?:최신|최초|가장\s*(?:늦은|이른|최근)|마지막|처음|\blatest\b|\bnewest\b|"
    r"\bmost\s+recent\b|\bearliest\b|\bfirst\b|\blast\b)"
)
_BEFORE = re.compile(rf"{_DATA}[^\n.。!?]{{0,24}}{_END}[^\n.。!?]{{0,20}}$", re.IGNORECASE)
_AFTER = re.compile(
    rf"^[^\n.。!?]{{0,6}}(?:까지|부터|until|through|to)[^\n.。!?]{{0,12}}{_DATA}", re.IGNORECASE
)
# The data before the date and its reach after it ("데이터는 2025-09-21까지만", "data runs
# until …").
_NEAR_DATA = re.compile(rf"{_DATA}[^\n.。!?]{{0,12}}$", re.IGNORECASE)
_REACH = re.compile(
    r"^\s*(?:까지|부터|일까지|일부터)|^[^\n.。!?]{0,3}\b(?:until|through)\b", re.IGNORECASE
)
# Where a clause ends or starts, within a line: a sentence's end, a comma, "이며/이고".
_CLAUSE_END = re.compile(r"[.。!?](?=\s|$)|,|\uff0c|이며|이고|\n")


def days(dates: Iterable[str]) -> set[str]:
    """ISO days of the given dates (any of the forms _DATE reads)."""
    found = set()
    for d in dates:
        for y, m, day in _DATE.findall(str(d)):
            found.add(f"{int(y):04d}-{int(m):02d}-{int(day):02d}")
    return found


def measured_days(snapshot: KnowledgeSnapshot, tables: Iterable[str] | None = None) -> set[str]:
    """Each table's first and newest day as measured (table_cover): of `tables` (the ones
    an answer read), else of every table."""
    found: set[str] = set()
    among = set(tables) if tables is not None else None
    for t in snapshot.tables:
        if among is not None and t.id not in among:
            continue
        for d in table_cover(t):
            if d is not None:
                found.add(d.isoformat())
    return found


def held_to_days(text: str, said: Sequence[Said], measured: set[str]) -> str:
    """`text` without each clause its writer said claims a day as the data's newest or first
    (`said`: data_end, its day in its quote) that is not one measured (`measured`: the
    tables' covers); every other word, line and mark as it was."""

    def contradicted(item: Said) -> bool:
        claimed = days([item.value]) & days([item.quote])
        return bool(claimed) and not claimed <= measured

    return held(text, [s for s in said if s.kind == "data_end"], contradicted)


def _claimed(text: str, hit: re.Match[str]) -> bool:
    """Whether the date at `hit` is said as the data's newest or first day."""
    line_start = text.rfind("\n", 0, hit.start()) + 1
    before, after = text[line_start : hit.start()], text[hit.end() : hit.end() + 40]
    return bool(
        _BEFORE.search(before)
        or _AFTER.search(after)
        or (_NEAR_DATA.search(before) and _REACH.search(after))
    )


def claims(text: str) -> set[str]:
    """The dates `text` says are the data's newest or first day (a phrase about the
    data itself)."""
    return {d for hit in _DATE.finditer(text) if _claimed(text, hit) for d in days([hit.group(0)])}


def _clause(text: str, at: int) -> tuple[int, int]:
    """The clause holding position `at`: from the last clause end before it to the next
    one after it (the sentence's end kept with the clause), within its line."""
    start = 0
    for found in _CLAUSE_END.finditer(text, 0, at):
        start = found.end()
    after = _CLAUSE_END.search(text, at)
    end = len(text) if after is None else after.end() if after.group(0) != "\n" else after.start()
    return start, end


def checked(text: str, measured: set[str]) -> str:
    """The agent's composed answer (module doc) without the clauses claiming a date as the
    data's newest or first day that is not one measured (`measured`: the tables' covers,
    the answer's own period and the dates its rows hold); every other word, line and mark
    as it was."""
    if not text or not _DATE.search(text):
        return text
    cut: list[tuple[int, int]] = []
    for hit in _DATE.finditer(text):
        if _claimed(text, hit) and not days([hit.group(0)]) <= measured:
            cut.append(_clause(text, hit.start()))
    if not cut:
        return text
    out, last = [], 0
    for start, end in sorted(set(cut)):
        if start < last:
            continue
        out.append(text[last:start])
        last = end
    out.append(text[last:])
    kept = "".join(out)
    lines = []
    for line in kept.split("\n"):
        # A clause taken out leaves its joining spaces, a dangling comma or connector.
        line = re.sub(r"\s{2,}", " ", line).rstrip()
        line = re.sub(r"\s*[,\uff0c]$", ".", line)
        line = re.sub(r"(이며|이고)$", "입니다.", line)
        lines.append(line)
    return "\n".join(lines)
