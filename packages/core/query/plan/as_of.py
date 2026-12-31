"""The state of a day (definition table cond.one_row): the last row of each thing up to the end of
the question's period, where a condition asks for that (`OneRow.as_of`) and not for the things
whose last row is in the period.

The period is written into the condition, among which the rows are picked, and asked of nothing
more: its first day is not read. With no period its end is the last day that the question's own
conditions keep of a date of those rows (day_state.last_days), and with none said every row can be
the one. It is one period with one end, so every figure of the question is of rows kept so; beside
one of other rows the period would be read in two ways. A bucket of time has an end of its own
each, and is refused as an order read in time is everywhere else (expression.apart_from_time).

What things are graded by may be such a row too, where they are counted by their grade
(graded.py). The rows after the day are then not there: a ship first surveyed in July had no survey
to be graded by at the end of June, and is no ship of no grade among those that had.
"""

from collections.abc import Iterable, Iterator
from datetime import date, timedelta

from core.knowledge.model import KnowledgeSnapshot
from core.query.day_state import last_days
from core.query.key_days import _rows_of
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.expression import value_kind
from core.query.plan.resolve_tables import _table
from core.query.spec import (
    Condition,
    ConditionTree,
    InnerQuery,
    OneRow,
    QuerySpec,
    one_rows,
    states_among,
    things_asked,
)

# What else of a question, of its inner query, of a figure and of a breakdown is read in time.
_IN_TIME = ("parts", "funnel", "during", "windows", "rows_in", "near", "top_share")
_INNER_IN_TIME = ("period", "windows", "rows_in")
_FIGURE_IN_TIME = ("rows_in", "gap", "between", "window", "moved")
_GROUP_IN_TIME = ("rows_in", "membership")


def as_of_its_end(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """`spec` with each row it keeps as of the end of its period kept among the rows up to that day,
    and no period of its own; as it is where it keeps none so. Not planned: one asked where a row
    counted need not be it (an alternative, a complement, a case, another table's rows; a label, but
    of what things are graded by: graded_by_its_state), a figure of other rows beside it, and
    anything else the period is read by."""
    states = [x for x in one_rows(spec) if x.as_of]
    if not states:
        return spec
    level = spec.over or spec
    graded = graded_by_its_state(spec)
    if not (graded or _of_every_row(level)):
        raise Unsupported("plan.unplanned", field="one_row.as_of")
    grouped = [d for q in (spec, spec.over) if q is not None for d in q.dimensions]
    inner = spec.over
    if (
        any(getattr(spec, name) for name in _IN_TIME)
        or (inner is not None and any(getattr(inner, name) for name in _INNER_IN_TIME))
        or any(getattr(m, name) for m in level.measures for name in _FIGURE_IN_TIME)
        or any(getattr(d, name) for d in grouped for name in _GROUP_IN_TIME)
        or any(True for _ in things_asked(spec))
    ):
        raise Unsupported("plan.unplanned", field="one_row.as_of")
    for x in states:
        _of_days(snapshot, x, bucketed=any(d.time_grain for d in grouped))
    end = spec.period.end if spec.period is not None else _end_said(snapshot, level, states[0])
    if end is None:
        return states_among(spec, lambda _: [])
    after = (end + timedelta(days=1)).isoformat()

    def up_to_its_end(x: OneRow) -> list[Condition]:
        assert x.by is not None
        return [Condition(table=x.table, column=x.by, op="<", value=after)]

    read = states_among(spec, up_to_its_end).model_copy(update={"period": None})
    if not graded:
        return read
    kept = [*level.filters, *up_to_its_end(states[0])]
    if spec.over is None:
        return read.model_copy(update={"filters": kept})
    assert read.over is not None
    return read.model_copy(update={"over": read.over.model_copy(update={"filters": kept})})


def _end_said(snapshot: KnowledgeSnapshot, level: QuerySpec | InnerQuery, x: OneRow) -> date | None:
    """The last day that the conditions of a question of no period keep of a date of its rows, where
    the state is of those rows; none where they say none. Not planned where it is told otherwise."""
    counted = _rows_of(snapshot, level)
    if counted is None or counted[0].id != x.table:
        return None
    last = last_days(counted[0], level)
    if last is None or len(last) > 1:
        raise Unsupported("plan.unplanned", field="one_row.as_of")
    return last[0] if last else None


def _of_every_row(level: QuerySpec | InnerQuery) -> bool:
    """Whether every row a figure of the question counts, or it lists, is one kept as of a day."""
    figures = [m for m in level.measures if m.derive is None and m.labels is None]
    of_each = [any(True for _ in _each_met(m.filters)) for m in figures]
    return any(True for _ in _each_met(level.filters)) or (bool(of_each) and all(of_each))


def graded_by_its_state(spec: QuerySpec) -> bool:
    """Whether a question asks for one such row, the same in every place, in what its rows are
    labelled by and nowhere else: what things are graded by (graded.one_row_of_each), where they
    are what is counted."""
    level = spec.over or spec
    in_labels = [x for d in level.dimensions for x in one_rows(d.labels) if x.as_of]
    states = [x for x in one_rows(spec) if x.as_of]
    same = all(x == states[0] for x in states)
    return bool(states) and same and len(in_labels) == len(states)


def _each_met(conditions: Iterable[Condition | ConditionTree]) -> Iterator[OneRow]:
    """The rows kept as of a day that every row meeting these is one of."""
    for c in conditions:
        if isinstance(c, ConditionTree):
            if c.one_row is not None and c.one_row.as_of:
                yield c.one_row
            yield from _each_met(c.all_of)


def _of_days(snapshot: KnowledgeSnapshot, x: OneRow, *, bucketed: bool) -> None:
    """Refuses a state of several days, and does not plan one put in order by no day."""
    table = _table(snapshot, x.table)
    columns = {c.name: c for c in table.columns}
    if x.by is None or (by := columns.get(x.by)) is None:
        raise ResolveError("column.unknown", table=table.id, column=x.by)
    if value_kind(by.type) not in ("date", "timestamp"):
        raise Unsupported("plan.unplanned", field="one_row.as_of")
    if bucketed:
        raise Unsupported(
            "condition.one_row_period",
            column=by.name,
            column_label=by.label or by.name,
            each=", ".join(columns[n].label or n if n in columns else n for n in x.each),
        )
