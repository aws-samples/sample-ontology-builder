"""A condition on a part of a date that no row of its table meets by the date it names, while
some do by another date of the table.

A document says that lessons are on Thursdays: the days they are held, not those they were put on
the programme. A writer that reads it of the wrong one of a table's dates keeps no row by it, and
the answer shows that as if there were none: a 0, or a group left out. Nothing in the form of such
a spec is wrong, so nothing else sends it back.

So before the question's query runs, the rows of that table are counted by the date named and by
each other date it has (`missed`): in one query, compiled as the answer's is, the person's rules
and default filters with it, and bounded as any read beside an answer. Each condition is counted
with those of its table that every row it is read of meets beside it (`_On.beside`): the lessons
of the shallow lanes may be put on the programme on a Thursday, and none of the deep one's is. The
question's own time has no part in it: that no Thursday is among three days says nothing of which
date is meant.

Where no row meets any of the question's conditions by the date they name, and some do by another,
their writer is told both numbers, as the result of its call and no error of it (`told`), and
writes the spec again. The date alone is taken of that, with its words on how it read the question
(`asked`): where every one of those conditions stands again on one other date that some rows meet
them by (`moved`), the spec is read by that date, all else of it as it was. Where its writer keeps
the date, writes something else, asks, refuses or fails, the first stands: that there are none may
be the answer.

Only a part that comes round again is looked at, a day of the week, a month of the year, an hour:
a year or a day has rows or none as time goes. And only a condition the writer wrote, on a date the
table holds: none placed from a definition, none of what a condition leaves out (none_of) alone,
and none of a part that is shown or computed beside it. A question without one reads nothing more.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from core.knowledge.date_parts import part_of, split
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.restricting_words import _named
from core.query.second_look import LookAgain
from core.query.spec import (
    Case,
    CaseBranch,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    LabelBranch,
    Labels,
    Measure,
    QuerySpec,
    required,
)

if TYPE_CHECKING:
    from core.query.engines import Authored

log = logging.getLogger(__name__)

# The parts of a date that are of one time alone.
_ONCE = frozenset({"date", "year_month", "year"})
# Other dates of a table counted by, at most: the first it has.
_OTHERS = 6
_NO_VALUE = frozenset({"is null", "is not null"})
# What reads the same rows as what holds it; any other part of a spec reads rows of its own.
_SAME_ROWS = (
    Case,
    CaseBranch,
    ConditionTree,
    Dimension,
    Expression,
    LabelBranch,
    Labels,
    Measure,
)

# A date of a table: the table's id and the column's name.
type Place = tuple[str, str]
# Runs a spec that counts, as an answer's own is: its rows, None when it is not run.
type Count = Callable[[QuerySpec], list[list[str | None]] | None]


@dataclass(frozen=True)
class _On:
    """A condition on a part of a date as it stands in a spec: whether it keeps the rows that meet
    it, and what every row it is read of meets of the same table, times aside."""

    condition: Condition
    kept: bool
    beside: tuple[Condition, ...]


@dataclass(frozen=True)
class Missed:
    """The conditions on parts of one date of a table that none of its rows meets by it, as each
    is said with what stands beside it: how many rows there are but for them, and by which of the
    table's other dates how many meet one."""

    table: TableKnowledge
    date: ColumnKnowledge
    conditions: tuple[Condition, ...]
    said: tuple[str, ...]
    rows: int
    others: tuple[tuple[ColumnKnowledge, int], ...]


@dataclass(frozen=True)
class Asked:
    """What came of telling their writer: the reading by the dates it moved its conditions to,
    None where the first stands, and the tokens of the call."""

    reading: Authored | None = None
    tokens: Mapping[str, int] = field(default_factory=dict)


def _each(
    value: Any,
    read: Callable[[_On], Condition],
    kept: bool = True,
    beside: tuple[Condition, ...] = (),
) -> Any:
    """`value` with each condition on a column its writer wrote as `read` gives it back, told
    whether the rows it keeps are those that meet it (under none_of, those that do not) and which
    others (`beside`) those rows all meet; none that the code placed from a definition. The same
    object where nothing changed."""
    if isinstance(value, Condition):
        placed = value.defined or value.code_set
        return value if placed else read(_On(value, kept, beside))
    if not isinstance(value, BaseModel) or getattr(value, "held", None):
        return value
    if not isinstance(value, _SAME_ROWS):
        beside = ()
    filters = getattr(value, "filters", None) or []
    update: dict[str, Any] = {}
    for name in type(value).model_fields:
        old = getattr(value, name)
        items = old if isinstance(old, list) else [old]
        # Its filters hold for all else of it, and each of what holds together for the others.
        together = [*filters, *(items if name == "all_of" and kept else ())]
        new = [
            _each(
                x,
                read,
                kept != (name == "none_of"),
                (*beside, *required(o for o in together if o is not x)),
            )
            for x in items
        ]
        if any(a is not b for a, b in zip(new, items, strict=True)):
            update[name] = new if isinstance(old, list) else new[0]
    return value.model_copy(update=update) if update else value


def _of_a_time(table: TableKnowledge, column: str) -> bool:
    """Whether a condition on this column holds its rows to one stretch of time."""
    at = part_of(table, column)
    return at[1].name in _ONCE if at is not None else part_of(table, f"{column}.year") is not None


def _of_dates(snapshot: KnowledgeSnapshot, spec: BaseModel) -> dict[Place, list[_On]]:
    """The conditions of `spec` on parts of dates that come round again, by the date each names."""
    tables = {t.id: t for t in snapshot.tables}
    found: dict[Place, list[_On]] = {}

    def of(c: Condition) -> TableKnowledge | None:
        return tables.get(snapshot.table_aliases.get(c.table, c.table))

    def read(on: _On) -> Condition:
        c, table = on.condition, of(on.condition)
        at = part_of(table, c.column) if table is not None else None
        if table is None or at is None or at[1].name in _ONCE or c.op in _NO_VALUE:
            return c
        own = (b for b in on.beside if of(b) is table and not b.code_set)
        beside = tuple(b for b in own if not _of_a_time(table, b.column))
        found.setdefault((table.id, at[0].name), []).append(replace(on, beside=beside))
        return c

    _each(spec, read)
    return found


def _named_beside(snapshot: KnowledgeSnapshot, value: Any) -> set[tuple[str, str]]:
    """The columns a spec names anywhere but in a condition, each by its table and name."""
    if isinstance(value, Condition):
        return set()
    if isinstance(value, list):
        return {x for item in value for x in _named_beside(snapshot, item)}
    if not isinstance(value, BaseModel):
        return set()
    found = {
        x
        for name in type(value).model_fields
        for x in _named_beside(snapshot, getattr(value, name))
    }
    table, column = getattr(value, "table", None), getattr(value, "column", None)
    if isinstance(table, str) and isinstance(column, str):
        found.add((snapshot.table_aliases.get(table, table), column))
    return found


def _part(c: Condition) -> str:
    """The name of the part a condition is on."""
    found = split(c.column)
    assert found is not None
    return found[1].name


def _held(c: Condition) -> tuple[str, tuple[str, ...]]:
    """What a condition holds its column to, however it is written."""
    values = c.value if isinstance(c.value, list) else [c.value]
    alike = {"=": "in", "!=": "not in"}.get(c.op, c.op)
    written = [str(v).strip() for v in values]
    return alike, tuple(sorted(written) if alike in ("in", "not in") else written)


def _on(c: Condition, date: str) -> bool:
    """Whether a condition is on a part of this date."""
    at = split(c.column)
    return at is not None and at[0] == date


def _groups(kept: Sequence[_On]) -> list[list[Condition]]:
    """What the rows each of these conditions keeps all meet, what stands beside it and itself:
    once for those that ask the same."""
    found: dict[frozenset[Any], list[Condition]] = {}
    for on in kept:
        group = {(c.column, _held(c)): c for c in (*on.beside, on.condition)}
        found.setdefault(frozenset(group), [*group.values()])
    return [*found.values()]


def _rows(table: TableKnowledge, groups: Sequence[Sequence[Condition]], label: str) -> Measure:
    """The rows of the table that meet every condition of any of these."""
    own = [
        [Condition(table=table.id, column=c.column, op=c.op, value=c.value) for c in g]
        for g in groups
    ]
    filters: list[Condition | ConditionTree] = [*own[0]]
    if not all(own):
        filters = []
    elif len(own) > 1:
        filters = [ConditionTree(any_of=[ConditionTree(all_of=[*g]) for g in own])]
    return Measure(table=table.id, aggregation="count", label=label, filters=filters)


def _said(group: Sequence[Condition], date: str) -> str:
    """What these ask of a row, the date it is of aside."""
    texts = []
    for c in group:
        value = ", ".join(c.value) if isinstance(c.value, list) else c.value
        texts.append(f"{_part(c) if _on(c, date) else c.column} {c.op} {value}".strip())
    return f"({', '.join(texts)})" if len(texts) > 1 else texts[0]


def missed(snapshot: KnowledgeSnapshot, spec: QuerySpec, count: Count) -> list[Missed]:
    """The dates of tables whose rows meet none of the conditions `spec` holds parts of them to,
    where some meet one by another date of the table. A date with no other to be told of is not
    counted by, and none is where `count` gives no number."""
    tables = {t.id: t for t in snapshot.tables}
    found = []
    named = _named_beside(snapshot, spec)
    for (table_id, name), on_it in _of_dates(snapshot, spec).items():
        table, kept = tables[table_id], [on for on in on_it if on.kept]
        parts = {_part(on.condition) for on in on_it}
        if not kept or any((table_id, f"{name}.{p}") in named for p in parts):
            continue
        dates = [c for c in table.columns if all(part_of(table, f"{c.name}.{p}") for p in parts)]
        others = [c for c in dates if c.name != name][:_OTHERS]
        if not others:
            continue
        date = next(c for c in dates if c.name == name)
        groups = _groups(kept)
        by = [
            _rows(table, [[_read_of(c, {name: d.name}) for c in g] for g in groups], d.name)
            for d in (date, *others)
        ]
        every = _rows(table, [[c for c in g if not _on(c, name)] for g in groups], "rows")
        rows = count(QuerySpec(answerable=True, measures=[every, *by]))
        if not rows or len(rows[0]) != len(by) + 1:
            continue
        of, met, *rest = (int(float(v or 0)) for v in rows[0])
        met_by = tuple((d, n) for d, n in zip(others, rest, strict=True) if n)
        if not met and met_by:
            conditions = tuple(on.condition for on in on_it)
            said = tuple(_said(g, name) for g in groups)
            found.append(Missed(table, date, conditions, said, of, met_by))
    return found


# What the writer of the spec is told, no error of its call.
_TOLD = (
    "실행하기 전에 질문의 기간과 상관없이 테이블의 행을 세어 보니, 날짜의 한 부분을 견준 다음 "
    "조건은 적은 날짜로는 맞는 행이 하나도 없고 같은 테이블의 다른 날짜로는 있습니다.\n{lines}\n"
    "질문과 문서가 그 조건을 어느 날짜에 대해 말하는지 확인하고 다시 답하세요. 다른 날짜에 대한 "
    "것이면 그 조건의 column만 그 날짜로 바꾸고, 적은 날짜가 맞으면 같은 스펙을 그대로 다시 "
    "답하세요."
)


def told(found: Sequence[Missed]) -> LookAgain:
    """What the writer is told: by the date it named no row, and by which others how many."""

    def named(c: ColumnKnowledge) -> str:
        return f"{c.name} ({c.label})" if c.label and c.label != c.name else c.name

    lines = []
    for m in found:
        by = ", ".join(f"{named(d)} 기준 {n:,}행" for d, n in ((m.date, 0), *m.others))
        asked = " 또는 ".join(m.said)
        lines.append(f"- {m.table.id}: {asked}: {by} (날짜의 조건을 빼면 {m.rows:,}행)")
    return LookAgain(_TOLD.format(lines="\n".join(lines)))


def moved(
    snapshot: KnowledgeSnapshot, found: Sequence[Missed], again: QuerySpec
) -> dict[Place, str]:
    """The other date each of these dates' conditions are of in `again`, where every one of them
    stands on one that rows meet them by and none on the date they were on."""

    def asks(conditions: Sequence[Condition]) -> set[tuple[str, tuple[str, tuple[str, ...]]]]:
        return {(_part(c), _held(c)) for c in conditions}

    now = {
        place: asks([on.condition for on in on_it])
        for place, on_it in _of_dates(snapshot, again).items()
    }
    to: dict[Place, str] = {}
    for m in found:
        asked = asks(m.conditions)
        if asked & now.get((m.table.id, m.date.name), set()):
            continue
        by = [d.name for d, _ in m.others if asked <= now.get((m.table.id, d.name), set())]
        if len(by) == 1:
            to[m.table.id, m.date.name] = by[0]
    return to


def _read_of(c: Condition, dates: Mapping[str, str]) -> Condition:
    """`c`, on a part of one of these dates, read of the date given for it; any other as it is."""
    at = split(c.column)
    if at is None or at[0] not in dates:
        return c
    return c.model_copy(update={"column": f"{dates[at[0]]}.{at[1].name}"})


def dated(snapshot: KnowledgeSnapshot, spec: QuerySpec, to: Mapping[Place, str]) -> QuerySpec:
    """`spec` with each condition its writer wrote on a part of these dates that comes round again
    read of the date given for it, and the words it recorded as kept by them so recorded; all else
    as it was."""
    moving = {
        id(on.condition): {place[1]: to[place]}
        for place, on_it in _of_dates(snapshot, spec).items()
        if place in to
        for on in on_it
    }
    dates = [
        (t, c, to[t.id, c.name]) for t in snapshot.tables for c in t.columns if (t.id, c.name) in to
    ]

    def by(name: str) -> str:
        at = split(name.strip())
        of, part = (at[0], f".{at[1].name}") if at is not None else (name, "")
        moved_to = (f"{t.id}.{d}{part}" for t, c, d in dates if _named(snapshot, of, t, c))
        return next(moved_to, name)

    read: QuerySpec = _each(
        spec, lambda on: _read_of(on.condition, moving.get(id(on.condition), {}))
    )
    if not moving:
        return read
    words = [r.model_copy(update={"by": [by(name) for name in r.by]}) for r in spec.restricting]
    return read.model_copy(update={"restricting": words})


def asked(
    snapshot: KnowledgeSnapshot,
    found: Sequence[Missed],
    first: Authored,
    author: Callable[[], Authored],
) -> Asked:
    """What the writer of `first` makes of them once it is told (`author`): the date it moves its
    conditions to, and its reason, which may name the date. Nothing where its call fails: what it
    wrote first can be answered."""
    try:
        again = author()
    except Exception as error:
        log.warning("spec.other_date_failed error=%s", type(error).__name__)
        return Asked()
    to = moved(snapshot, found, again.spec) if again.spec.answerable else {}
    log.info("spec.other_date told=%d moved=%d", len(found), len(to))
    if not to:
        return Asked(tokens=again.tokens)
    spec = dated(snapshot, first.spec, to).model_copy(update={"reason": again.spec.reason})
    return Asked(replace(first, spec=spec), again.tokens)
