"""The columns of a query over an inner one, named as the inner rows have them: table
"over", column "d0"… (the inner dimensions, in order), "m0"… (its measures). A column
written otherwise (the base table's own, "over" with none, the inner's own name) is
refused before the compiler writes it, with its code and the right form, naming the
inner column it most likely means, so the second reading fixes it in one step rather
than guessing again."""

import re

from core.query.notes import Note, note
from core.query.spec import Condition, ConditionTree, Dimension, InnerQuery, QuerySpec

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


def misnamed_over_columns(spec: QuerySpec) -> list[Note]:
    """OverColumnMisnamed for the first outer column of an over query (a dimension's, a
    measure's value, order or condition, a condition's) that is not one of the inner
    rows': the columns the over query reads, and only those. A table stated beside one it
    reads is not read (a count with another table named counts the inner rows): said,
    each such field a note (over.table_ignored), never ignored in silence."""
    over = spec.over
    if over is None or not over.measures:
        return []  # an inner query of no measures is refused as such (over.measures)
    # A tree or labels is not planned on an over query (plan.unplanned): left as written,
    # for the plan to refuse by that, never read here as a column misnamed.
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
    stated = [
        *((d.label, d.table) for d in spec.dimensions),
        *(
            (m.label, m.table)
            for m in spec.measures
            if m.derive is None and m.metric is None and m.labels is None
        ),
        *((f"조건 {c.column} {c.op}", c.table) for c in conditions),
    ]
    return [
        note("over.table_ignored", what=what, table=table)
        for what, table in stated
        if table and table != "over"
    ]


def as_inner_columns(spec: QuerySpec) -> QuerySpec:
    """The outer fields of an over query on table "over": each column named by its inner position,
    and a count of no column (it counts the inner rows), whatever table is written beside it or none
    (the definition table's over.inner). Read after misnamed_over_columns, which refuses any other
    name and says each table it does not read (over.table_ignored)."""
    over = spec.over
    if over is None:
        return spec

    def own(x):
        # A tree, or a dimension of labels (no column), as written: plan.unplanned.
        if isinstance(x, ConditionTree) or not _named(over, x.column):
            return x
        return x.model_copy(update={"table": "over"})

    def counted(m):
        if m.metric is not None or m.derive is not None or m.labels is not None:
            return m
        kept = m.model_copy(update={"table": "over"}) if m.column is None else own(m)
        return kept.model_copy(update={"filters": [own(c) for c in m.filters]})

    return spec.model_copy(
        update={
            "measures": [counted(m) for m in spec.measures],
            "dimensions": [own(d) for d in spec.dimensions],
            "filters": [own(c) for c in spec.filters],
        }
    )
