"""The columns of a query over an inner one, named as the inner rows have them: table
"over", column "d0"… (the inner dimensions, in order), "m0"… (its measures). A column
written otherwise (the base table's own, "over" with none, the inner's own name) is
refused before the compiler writes it, with its code and the right form, naming the
inner column it most likely means, so the second reading fixes it in one step rather
than guessing again."""

import re
from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel

from core.query.notes import Note, note
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    Labels,
    Measure,
    QuerySpec,
    condition_columns,
)

_OUTPUT = re.compile(r"^([dm])(\d+)$")
# What an outer query names its inner result's columns by (d0, m0): the spec's words.
INNER_NAME = _OUTPUT

SAID = (
    '{what}: 안쪽 질의(over) 위의 {kind}은(는) 안쪽 결과의 컬럼으로 씁니다: table "over", '
    'column "d0"…(안쪽 dimensions의 순서) 또는 "m0"…(안쪽 measures의 순서). 지금은 '
    "table {table}, column {column}입니다.{hint}"
)


class OverColumnMisnamed(ValueError):
    """An outer column of an over query not named by its inner position."""

    def __init__(self, code: str, what: str, kind: str, table: str, column: str, hint: str):
        self.code = code
        self.params = {
            "what": what,
            "kind": kind,
            "table": repr(table),
            "column": repr(column),
            "hint": hint,
        }
        super().__init__(SAID.format(**self.params))


def direct_dimensions(inner: InnerQuery) -> dict[str, Dimension]:
    """Inner output positions which still identify the unmodified, directly read source column."""
    return {
        f"d{i}": dim
        for i, dim in enumerate(inner.dimensions)
        if dim.column
        and not (
            dim.via
            or dim.time_grain
            or dim.bins
            or dim.labels
            or dim.membership
            or dim.rows_in
            or dim.fill
        )
    }


def _named(over: InnerQuery, column: str | None) -> bool:
    found = _OUTPUT.match(column or "")
    if not found:
        return False
    size = len(over.dimensions) if found[1] == "d" else len(over.measures)
    return int(found[2]) < size


def _meant(over: InnerQuery, table: str | None, column: str | None, label: str) -> str:
    """The inner column the outer one most likely is: the inner dimension of its table
    and column, or of its column, or of its label; exactly, never by likeness."""
    for test in (
        lambda d: (d.table, d.column) == (table, column),
        lambda d: column and d.column == column,
        lambda d: bool(label) and d.label == label,
    ):
        for i, d in enumerate(over.dimensions):
            if test(d):
                return f' {d.label}은(는) 안쪽 d{i}입니다: table "over", column "d{i}".'
    return ""


def _in_labels(labels: Labels | None) -> list[tuple[str, str]]:
    """(table, column) of each column the conditions of a breakdown's labels read."""
    return [c for b in (labels.branches if labels else []) for c in condition_columns(b.when)]


def _computed(m: Measure) -> list[tuple[str, str]]:
    """(table, column) of each column an outer measure reads but its own `column` and its
    conditions on one: those of its trees and of the number it computes on each row."""
    found = [c for f in m.filters if isinstance(f, ConditionTree) for c in condition_columns(f)]
    return found + (m.expression.columns() if m.expression else [])


def _nested_columns(spec: QuerySpec) -> Iterator[tuple[str, str, str, tuple[str, str]]]:
    """Every column an outer question reads inside a tree, labels or a number of the row:
    (code, what, kind, its table and column)."""
    for d in spec.dimensions:
        for column in _in_labels(d.labels):
            yield "spec.over_dimension", d.label, "기준", column
    for m in spec.measures:
        for column in _computed(m):
            yield "spec.over_measure", m.label, "측정값", column
    for c in spec.filters:
        for column in condition_columns(c) if isinstance(c, ConditionTree) else []:
            yield "spec.over_measure", f"조건 {column[1]}", "조건", column


def misnamed_over_columns(spec: QuerySpec) -> list[Note]:
    """OverColumnMisnamed for the first outer column of an over query (a dimension's, a
    measure's value, order or condition, a condition's, or one a tree, labels or a number
    of the row reads) that is not one of the inner
    rows': the columns the over query reads, and only those. A table stated beside one it
    reads is not read (a count with another table named counts the inner rows): said,
    each such field a note (over.table_ignored), never ignored in silence."""
    over = spec.over
    if over is None or not over.measures:
        return []  # an inner query of no measures is refused as such (over.measures)
    for d in spec.dimensions:
        if d.labels is None and not _named(over, d.column):
            hint = _meant(over, d.table, d.column, d.label)
            raise OverColumnMisnamed(
                "spec.over_dimension", d.label, "기준", d.table or "", d.column or "", hint
            )
    for m in spec.measures:
        if m.derive is not None or m.metric is not None or m.labels is not None:
            continue
        read = [x for x in (m.column, m.by) if x]
        read += [c.column for c in m.filters if isinstance(c, Condition)]
        for column in read:
            if not _named(over, column):
                hint = _meant(over, m.table, column, "")
                raise OverColumnMisnamed(
                    "spec.over_measure", m.label, "측정값", m.table or "", column, hint
                )
    conditions = [c for c in spec.filters if isinstance(c, Condition)]
    for c in conditions:
        if not _named(over, c.column):
            what = f"조건 {c.column} {c.op}"
            hint = _meant(over, c.table, c.column, "")
            raise OverColumnMisnamed(
                "spec.over_measure", what, "조건", c.table or "", c.column or "", hint
            )
    nested = list(_nested_columns(spec))
    for code, what, kind, (table, column) in nested:
        if not _named(over, column):
            hint = _meant(over, table, column, "")
            raise OverColumnMisnamed(code, what, kind, table, column, hint)
    stated = [
        *((d.label, d.table) for d in spec.dimensions if d.labels is None),
        *(
            (m.label, m.table)
            for m in spec.measures
            if m.derive is None and m.metric is None and m.labels is None
        ),
        *((f"조건 {c.column} {c.op}", c.table) for c in conditions),
        *dict.fromkeys((what, table) for _, what, _, (table, _) in nested),
    ]
    return [
        note("over.table_ignored", what=what, table=table)
        for what, table in stated
        if table and table != "over"
    ]


def _nested_on_inner[M: BaseModel](over: InnerQuery, x: M) -> M:
    """A tree, labels or a number of the row with every column it names by an inner position
    read on "over", whatever table is written beside it."""

    def read(value: Any) -> Any:
        if isinstance(value, list):
            return [read(v) for v in value]
        if not isinstance(value, dict):
            return value
        found = {k: read(v) for k, v in value.items()}
        column = found.get("column")
        named = isinstance(column, str) and "table" in found and _named(over, column)
        return {**found, "table": "over"} if named else found

    return type(x).model_validate(read(x.model_dump()))


def as_inner_columns(spec: QuerySpec) -> QuerySpec:
    """The outer fields of an over query on table "over": each column named by its inner position,
    and a count of no column (it counts the inner rows), whatever table is written beside it or none
    (the definition table's over.inner). Read after misnamed_over_columns, which refuses any other
    name and says each table it does not read (over.table_ignored)."""
    over = spec.over
    if over is None:
        return spec

    def own(x):
        if isinstance(x, ConditionTree):
            return _nested_on_inner(over, x)
        if isinstance(x, Dimension) and x.labels is not None:
            labels = _nested_on_inner(over, x.labels)
            return x.model_copy(update={"table": "over", "labels": labels})
        return x.model_copy(update={"table": "over"}) if _named(over, x.column) else x

    def counted(m):
        if m.metric is not None or m.derive is not None or m.labels is not None:
            return m
        kept = m.model_copy(update={"table": "over"}) if m.column is None else own(m)
        number = _nested_on_inner(over, m.expression) if m.expression is not None else None
        filters = [own(c) for c in m.filters]
        return kept.model_copy(update={"filters": filters, "expression": number})

    return spec.model_copy(
        update={
            "measures": [counted(m) for m in spec.measures],
            "dimensions": [own(d) for d in spec.dimensions],
            "filters": [own(c) for c in spec.filters],
        }
    )
