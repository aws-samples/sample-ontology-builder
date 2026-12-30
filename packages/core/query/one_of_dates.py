"""A period on one of the dates that a figure is worked out by the choice among (definition table
date.chosen).

A document counts a delivery as on time by the day it was due: the one it was put off to where it
was, else the one it was promised for. The figure reads that day so, and the question asks of May.
Its reader has a date of the table to name, and named the promised one alone: the deliveries of May
were not those due in May (2026-12-30), and the answer said the date it took and no more. Two other
readers of the same question wrote the choice out as conditions, one on each date, which says no
period, and went to another path.

A choice among dates is a date of its table too (core/knowledge/chosen_dates.py), and its writer is
told of the one its figures are worked out by, and of its name: where it named a period, or a bucket
of time, on one of those dates and nothing on the choice (on_one_of), once, and what it writes then
is answered, the date said (period.on); and where it named none and the table has several (offered).

Not told where a figure reads that one date by itself as well, beside the choice: either may be the
day it is of.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from core.knowledge.chosen_dates import Chosen, among_of, chosen_column
from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.query.asked_words import READER
from core.query.spec import ColumnRef, Moment, QuerySpec


@dataclass(frozen=True)
class OneOf:
    """A date a reading names (`at`: where), one of those `chosen` is the choice among."""

    at: str
    table: str
    column: str
    chosen: str


def on_one_of(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[OneOf]:
    """The dates `spec` counts by that are each one of those its figures are worked out by the
    choice among; none where it counts by such a choice anywhere, nor where they are worked out by
    two of them that such a date is one of: which it would be of is not said."""
    counted = [*_counted_by(spec)]
    alone = _by_themselves(spec)
    found = []
    for (table, name), among in _worked_out_by(snapshot, spec).items():
        if (table, name) in ((x.table, x.column) for _, x in counted):
            continue
        dates = {(table, column) for column in among} - alone
        found += [
            OneOf(at, table, x.column, name) for at, x in counted if (x.table, x.column) in dates
        ]
    return found if len({(x.table, x.chosen) for x in found}) == 1 else []


def _counted_by(spec: QuerySpec) -> Iterator[tuple[str, ColumnRef]]:
    """The dates a reading states its period on, and those it buckets rows by, with where."""
    for at, level in [("", spec), *([("over.", spec.over)] if spec.over is not None else [])]:
        for name in ("period", "period_relative"):
            period = getattr(level, name, None)
            if period is not None and period.column is not None:
                yield f"{at}{name}.column", period.column
        for i, d in enumerate(level.dimensions):
            if d.time_grain:
                yield f"{at}dimensions[{i}].column", ColumnRef(table=d.table, column=d.column)


def _figures(spec: QuerySpec) -> list[BaseModel]:
    return [*spec.measures, *(spec.over.measures if spec.over is not None else [])]


def _within(node: Any) -> Iterator[Any]:
    """Every part of a piece of a spec, itself first."""
    yield node
    if isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _within(getattr(node, name))
    elif isinstance(node, list):
        for value in node:
            yield from _within(value)


def _worked_out_by(
    snapshot: KnowledgeSnapshot, spec: QuerySpec
) -> dict[tuple[str, str], tuple[str, ...]]:
    """The choices among dates of one table that the figures of a question read, each by its table
    and its name as a column, with the columns it is among."""
    tables = {t.id: t for t in snapshot.tables}
    found = {}
    for node in (x for figure in _figures(spec) for x in _within(figure)):
        if not isinstance(node, Moment):
            continue
        # A day among them, or a choice within one, is of no table.
        of = {m.column.table if m.column is not None else "" for m in node.among}
        table = tables.get(next(iter(of))) if len(of) == 1 else None
        if table is None:
            continue
        kind = "first_of" if node.first_of else "latest_of" if node.latest_of else "earliest_of"
        chosen = Chosen(kind, tuple(m.column.column for m in node.among if m.column is not None))
        if among_of(table, chosen.name) is not None:
            found[table.id, chosen.name] = chosen.among
    return found


def _by_themselves(spec: QuerySpec) -> set[tuple[str | None, str]]:
    """The columns the figures read otherwise than as one of a choice."""

    def read(node: Any) -> Iterator[tuple[str | None, str]]:
        if isinstance(node, Moment) and node.among:
            return
        if isinstance(node, BaseModel):
            if isinstance(column := getattr(node, "column", None), str):
                yield getattr(node, "table", None), column
            for name in type(node).model_fields:
                yield from read(getattr(node, name))
        elif isinstance(node, list):
            for value in node:
                yield from read(value)

    return {place for figure in _figures(spec) for place in read(figure)}


def _written(table: str, column: str) -> str:
    return json.dumps({"table": table, "column": column}, ensure_ascii=False)


def _called(snapshot: KnowledgeSnapshot, table: str, name: str) -> str:
    """A choice among dates as a person reads it."""
    found = among_of(snapshot.table(table), name)
    assert found is not None
    return chosen_column(*found, READER.get()).label


def repair(snapshot: KnowledgeSnapshot, found: list[OneOf]) -> str:
    """What the writer is told of the dates it counted by: the choice its figures read, how it is
    named, and that what it wrote may be what was asked."""
    first = found[0]
    label = labelled(snapshot, first.table, first.column)
    return (
        f"{', '.join(x.at for x in found)}에 {first.table}.{first.column}({label})을(를) 적었는데, "
        f"이 수치의 계산은 이 날짜 하나가 아니라 {_called(snapshot, first.table, first.chosen)}"
        "을(를) 읽습니다. 그것도 이 테이블의 날짜 컬럼으로 적을 수 있습니다: "
        f"{_written(first.table, first.chosen)}. 질문이나 정의가 그 날로 세라고 하면 그 자리에 이 "
        f"이름을 그대로 적으세요. {label}(으)로 세는 것이 맞으면 그대로 두세요. 나머지는 그대로 "
        "두세요."
    )


def offered(snapshot: KnowledgeSnapshot, spec: QuerySpec, table: str | None = None) -> str:
    """What the writer is told beside the dates of `table` (of any), of which it named none: the
    choices among them that its figures are worked out by; "" where there are none."""
    of = [(t, name) for t, name in _worked_out_by(snapshot, spec) if table in (None, t)]
    if not of:
        return ""
    each = "\n".join(f"- {_written(t, name)}: {_called(snapshot, t, name)}" for t, name in of)
    return (
        "이 수치의 계산이 읽는 날짜는 다음과 같고, 테이블의 날짜 컬럼처럼 적을 수 있습니다:\n"
        f"{each}\n질문이나 정의가 그 날로 세라고 하면 기간의 column에 이것을 그대로 적으세요."
    )
