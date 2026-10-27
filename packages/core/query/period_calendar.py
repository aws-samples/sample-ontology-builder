"""A period of a calendar the data or the project defines (a fiscal year, its quarter,
a year the business counts its own way) is that definition's, never the writer's.

2026-10-27: "회계연도 2013년 매출" was written as 2012-07-01..2013-06-30, "by the July
convention" of a well-known sample dataset, while the data's own date table held a
fiscal-year column defining another FY2013; the sales table did not join it, and the
answer was a guess said as a figure. The writer said so itself: it listed the period's
words as its own reading (`assumed_terms`), pointing at that column, and wrote days
instead of reading it.

So a stated period whose words name such a calendar, or that the writer read through a
column it does not read, has days no one stated: read once more, told to filter on the
column defining it or ask back; written so again, asked back here. What defines it for
the question is a project term the spec used (one the knowledge holds: a name the writer
lists that no term has defines nothing, review f8e882776 #4), what the person said when
asked (`answered`): read as they say, never asked again, or the days themselves when the
question writes both whole ("회계연도 2013년(2013-04-01~2014-03-31)", review #5).
"""

import re
from typing import Any

from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.semantics import _norm
from core.query.asked_words import asked
from core.query.relative_days import wrote_days
from core.query.spec import Clarification, QuerySpec

# Words naming a year (or its parts) a business counts its own way: a fiscal or business
# year, in the languages questions are asked in. A civil year, month or quarter is not.
_OWN_CALENDAR = re.compile(
    r"회계\s*(?:연도|년도|년|분기|반기|월)?|사업\s*(?:연도|년도)|"
    r"\bfiscal\b|\bFY\s*'?\d|\bFQ\s*\d|会計|年度",
    re.IGNORECASE,
)

SENT_BACK = (
    "기간 '{quote}'은(는) 질문이 날짜로 말하지 않았습니다: 데이터나 프로젝트가 정의하는 "
    "달력(회계연도·회계 분기 등)의 기간인데, 그 날짜를 직접 적었습니다{columns}. 그 정의를 "
    "담은 컬럼에 측정 테이블이 조인으로 닿으면 period 대신 그 컬럼에 조건을 거세요. 닿지 "
    "않거나 정의가 없으면 잘 알려진 데이터셋이나 업계의 관례로 짐작하지 말고 clarify(kind "
    "term)로 그 기간을 되물으세요."
)
_COLUMNS = " (정의가 있는 컬럼: {columns})"


def _read_columns(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[tuple[str, str]]:
    """Every (table, column) the spec reads: its conditions, dimensions, measures and
    their metrics' own filters, wherever they sit in it; its words about itself (the
    terms it used or assumed, the question back) are not read."""
    found: set[tuple[str, str]] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            table, column = value.get("table"), value.get("column")
            if isinstance(table, str) and isinstance(column, str):
                found.add((table, column))
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    walk(spec.model_dump(exclude={"assumed_terms", "used_terms", "clarify", "parts"}))
    metrics = {m.id: m for m in snapshot.metrics}
    for measure in spec.measures:
        for name in (measure.metric, measure.divide_by):
            metric = metrics.get(name or "")
            if metric is None:
                continue
            found |= {(metric.table, f.column) for f in metric.filters}
            if metric.time_column:
                found.add((metric.table, metric.time_column))
    return found


def _labels(snapshot: KnowledgeSnapshot, columns: list[tuple[str, str]]) -> str:
    """The columns' labels, once each; a table the catalog does not hold by its id."""
    said: list[str] = []
    for table, column in columns:
        try:
            said.append(labelled(snapshot, table, column))
        except StopIteration:
            said.append(f"{table}.{column}")
    return ", ".join(dict.fromkeys(said))


def _said(words: str, quote: str) -> bool:
    """Whether `words` (a term, an answered word) and the period's quote overlap."""
    a, b = _norm(words), _norm(quote)
    return bool(a and b) and (a in b or b in a)


def _defined(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    quote: str,
    answered: list[dict[str, str]] | None,
) -> bool:
    """The period's words have a definition the question may use: a project term the spec
    used that the knowledge holds (by its name or a synonym; the words the period's or the
    term's), or what the person said of them when asked."""
    terms = {_norm(w): t for t in snapshot.terms for w in [t.term, *t.synonyms] if _norm(w)}
    used = [terms[_norm(u)] for u in spec.used_terms if _norm(u) in terms]
    return any(_said(w, quote) for t in used for w in [t.term, *t.synonyms]) or any(
        _said(a.get("term", ""), quote) for a in answered or []
    )


def _unread(snapshot: KnowledgeSnapshot, spec: QuerySpec, quote: str) -> list[tuple[str, str]]:
    """The columns the writer read the period's words through (its assumed terms naming
    them) that the spec does not read."""
    read = _read_columns(snapshot, spec)
    return [
        (r.table, r.column)
        for a in spec.assumed_terms
        if _said(a.term, quote)
        for r in a.refers
        if r.table and r.column and (r.table, r.column) not in read
    ]


def calendar_guessed(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: list[dict[str, str]] | None = None,
    question: str | None = None,
) -> str | None:
    """What the writer is told when the spec's stated period is a calendar the data or
    the project defines, written as days nothing defines (module docstring); None when
    it is not: no period, a civil one, one a used term or the person's answer defines,
    or days the question writes whole."""
    if not spec.answerable or spec.period is None or not spec.period.quote:
        return None
    quote = spec.period.quote
    if wrote_days(spec.period.start, spec.period.end, question or ""):
        return None
    if _defined(snapshot, spec, quote, answered):
        return None
    unread = _unread(snapshot, spec, quote)
    if not unread and not _OWN_CALENDAR.search(quote):
        return None
    columns = _labels(snapshot, unread)
    return SENT_BACK.format(
        quote=quote, columns=_COLUMNS.format(columns=columns) if columns else ""
    )


def calendar_asked(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Clarification:
    """The question back for a period whose calendar nothing the question reaches defines:
    its words, and the columns holding a definition it could not read, in the reader's
    language (asked_words)."""
    assert spec.period is not None and spec.period.quote
    quote = spec.period.quote
    columns = _labels(snapshot, _unread(snapshot, spec, quote))
    return Clarification(
        kind="term",
        term=quote,
        question=asked("calendar_unjoined" if columns else "calendar", word=quote, options=columns),
    )
