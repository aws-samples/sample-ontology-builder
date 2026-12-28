"""The state of a day (definition table cond.one_row): the last row of each thing up to the end of
the question's period, where a condition asks for that (`OneRow.as_of`) and not for the things
whose last row is in the period.

The period is written into the condition, among which the rows are picked, and asked of nothing
more: its first day is not read, and with no period every row can be the one. It is one period with
one end, so every figure of the question is of rows kept so; beside one of other rows the period
would be read in two ways. A bucket of time has an end of its own each, and is refused as an order
read in time is everywhere else (expression.apart_from_time)."""

from collections.abc import Iterable, Iterator
from datetime import timedelta

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.expression import value_kind
from core.query.plan.resolve_tables import _table
from core.query.spec import (
    Condition,
    ConditionTree,
    OneRow,
    QuerySpec,
    one_rows,
    states_among,
    things_asked,
)

# What else of a question, of its inner query, of a figure and of a breakdown is read in time.
_IN_TIME = ("parts", "funnel", "during", "windows", "rows_in", "near", "top_share")
_INNER_IN_TIME = ("period", "windows", "rows_in")
_FIGURE_IN_TIME = ("rows_in", "gap", "between", "window", "period_shift")
_GROUP_IN_TIME = ("rows_in", "membership")


def as_of_its_end(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """`spec` with each row it keeps as of the end of its period kept among the rows up to that day,
    and no period of its own; as it is where it keeps none so. Not planned: one asked where a row
    counted need not be it (an alternative, a complement, a label, a case, another table's rows),
    a figure of other rows beside it, and anything else the period is read by."""
    states = [x for x in one_rows(spec) if x.as_of]
    if not states:
        return spec
    level = spec.over or spec
    figures = [m for m in level.measures if m.derive is None and m.labels is None]
    of_all = list(_each_met(level.filters))
    of_each = [list(_each_met(m.filters)) for m in figures]
    if not (of_all or (of_each and all(of_each))) or len(states) != len(of_all) + sum(
        map(len, of_each)
    ):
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
    if spec.period is None:
        return states_among(spec, lambda _: [])
    after = (spec.period.end + timedelta(days=1)).isoformat()

    def up_to_its_end(x: OneRow) -> list[Condition]:
        assert x.by is not None
        return [Condition(table=x.table, column=x.by, op="<", value=after)]

    return states_among(spec, up_to_its_end).model_copy(update={"period": None})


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
