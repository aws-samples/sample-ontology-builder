"""The parts of a date a spec names (definition table date.part): the view of the knowledge that
holds them, what each is compared with, its SQL, and what asking one of the days of a table says
of the days it is read on.

A part is a column of the view (core/knowledge/date_parts.py), so everything that reads a column
reads it. What is more than a column's is here: a part that tells days apart, asked of a table
read on its newest partition alone, is asked of all its days (asks_days), and of a daily
snapshot's count, says which day the one it counts may be (day_conditions).
"""

import operator
from calendar import monthrange
from collections.abc import Collection, Iterable, Iterator
from dataclasses import fields, is_dataclass, replace
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel
from sqlglot import exp

from core.knowledge.date_parts import DatePart, part_of, says_zone, split, with_parts
from core.knowledge.model import KnowledgeSnapshot
from core.query.asked_words import READER
from core.query.plan.bound import (
    BoundCase,
    BoundColumn,
    BoundComing,
    BoundCondition,
    BoundDimension,
    BoundExpression,
    BoundHaving,
    BoundMeasure,
    BoundPredicate,
    BoundSpec,
    BoundTable,
    BoundTree,
)
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.expression import _inside, condition_columns
from core.query.plan.lower_values import as_day, compare
from core.query.plan.nodes import Plan
from core.query.plan.periods import EVERY_DAY, Days
from core.query.plan.resolve_tables import _is_time, bound_column
from core.query.spec import Condition
from core.sqltree import all_of, any_of, cast, fragment, string

_ANY_VALUE = frozenset({"is null", "is not null", "like", "not like"})


def _within(node: Any) -> Iterator[Any]:
    """Everything a spec holds, itself first."""
    yield node
    if isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _within(getattr(node, name))
    elif isinstance(node, dict):
        for value in node.values():
            yield from _within(value)
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _within(value)


def names_in(node: Any) -> set[str]:
    """The parts of dates named anywhere in a spec or a piece of one, `<column>.<part>`."""
    return {x for x in _within(node) if isinstance(x, str) and split(x) is not None}


def with_parts_of(snapshot: KnowledgeSnapshot, spec: BaseModel) -> KnowledgeSnapshot:
    """The knowledge with the parts of dates `spec` names as columns of their tables, each
    compared with what it can be: a value no row could hold (an hour 24, a day of the week 0, a
    month written 2026-3), or a range whose end is before its start (22 to 6), would keep no row
    and say nothing."""
    names = names_in(spec)
    view = with_parts(snapshot, names, READER.get())
    if view is snapshot and not names:
        return snapshot
    tables = {t.id: t for t in view.tables}
    for c in _within(spec):
        if not isinstance(c, Condition) or c.table not in tables:
            continue
        if (found := part_of(tables[c.table], c.column)) is not None:
            label = next(x.label for x in tables[c.table].columns if x.name == c.column)
            _refuse_no_part(c, label, found[1])
    for t in view.tables:
        for name in names:
            if (at := part_of(t, name)) is not None and at[1].of_time and says_zone(t, at[0]):
                # The hour written is the zone's, not the one people there say.
                raise Unsupported("plan.unplanned", field=f"{t.id}.{name}")
    return view


def _refuse_no_part(c: Condition, label: str, part: DatePart) -> None:
    if c.op in _ANY_VALUE or c.code_set is not None:
        return
    values = [str(v) for v in (c.value if isinstance(c.value, list) else [c.value])]
    for v in values:
        if not part.holds(v):
            raise ResolveError(
                "filter.value_type", value=v, column=f"{c.table}.{c.column}", type=part.can_be
            )
    if c.op == "between" and len(values) == 2:
        low, high = values
        if (float(low) > float(high)) if part.number else low > high:
            raise ResolveError(
                "filter.between_order",
                column=f"{c.table}.{c.column}",
                column_label=label,
                first=low,
                second=high,
            )


# ======================================================================================
# Its SQL
# ======================================================================================


def part_expr(column: BoundColumn, part: DatePart, ref: exp.Expr) -> exp.Expr:
    """The part of a date read from its own column `column`, `ref` as SQL reads that one."""
    if part.of_time:
        moment = _time(column, ref)
        if part.name == "hour_of_day":
            return fragment("hour(:m)", m=moment)
        return fragment("date_format(:m, '%H:%i')", m=moment)
    return _of_day(part, as_day(column, ref))


def _of_day(part: DatePart, day: exp.Expr) -> exp.Expr:
    if part.name == "date":
        return cast(day, "VARCHAR")
    if part.name == "year_month":
        return fragment("substr(CAST(:d AS VARCHAR), 1, 7)", d=day)
    if part.name == "days_left_in_month":
        return fragment("date_diff('day', :d, last_day_of_month(:e))", d=day, e=day.copy())
    of = {
        "year": "year",
        "quarter_of_year": "quarter",
        "month_of_year": "month",
        "day_of_month": "day",
        "day_of_week": "day_of_week",
    }[part.name]
    return fragment(f"{of}(:d)", d=day)


# The texts that write a time of day, by their form, and what of each is read. An ISO one is read
# to its minute: to the millisecond, 23:59:59.9996 is the next day's midnight. A day alone, a day
# with a zone or anything else after it, and a time that says its zone write none, though the
# engine reads the first two as midnight and the last as if it said no zone.
_WRITES_TIME = {
    "iso_time": r"^\s*([0-9]{4}-[0-9]{2}-[0-9]{2}[ T]([01][0-9]|2[0-3]):[0-5][0-9])"
    r"(:[0-5][0-9](\.[0-9]+)?)?\s*$",
    "compact_time": r"^\s*([0-9]{14})\s*$",
}


def _time(column: BoundColumn, ref: exp.Expr) -> exp.Expr:
    """A time as a TIMESTAMP, a text's where it writes a time of day."""
    if (form := _WRITES_TIME.get(column.form or "")) is None:
        return ref.copy()
    text = fragment("regexp_extract(CAST(:r AS VARCHAR), :form, 1)", r=ref, form=string(form))
    if column.form == "iso_time":
        return fragment("try(CAST(replace(:t, 'T', ' ') AS TIMESTAMP(3)))", t=text)
    return fragment("try(date_parse(:t, '%Y%m%d%H%i%s'))", t=text)


def read_as(column: BoundColumn) -> tuple[BoundColumn, DatePart] | None:
    """The date's column a bound part is read from, of the same rows, and which part it is; None
    of any other column."""
    found = part_of(column.table.knowledge, column.name) if "." in column.name else None
    if found is None:
        return None
    own = bound_column(column.table.knowledge, found[0].name)
    return replace(own, table=column.table, via=column.via), found[1]


# ======================================================================================
# The days a table is read on
# ======================================================================================


def _told(column: BoundColumn) -> str | None:
    """The date whose days `column` tells apart, as a part of it; None: it is no such part."""
    found = part_of(column.table.knowledge, column.name) if "." in column.name else None
    return found[0].name if found is not None and not found[1].of_time else None


def _dates_of(table: BoundTable) -> frozenset[str]:
    """The dates the days a table's partitions hold are told by: a daily snapshot's day; of an
    event table any date of its own; none of a table of no dated partition."""
    if not table.partition_keys:
        return frozenset()
    if table.day_key is not None:
        return frozenset({table.day_key})
    own = {c.name for c in table.knowledge.columns if _is_time(c)}
    return frozenset({table.partition_keys[0], *own})


def _leaves(c: BoundCondition) -> Iterator[BoundCondition]:
    """The conditions a condition is made of, its groups opened."""
    if isinstance(c, BoundTree):
        for inner in c.items:
            yield from _leaves(inner)
    else:
        yield c


def _asks_day(c: BoundCondition, table: BoundTable, dates: Collection[str]) -> bool:
    """Whether a condition, no group, asks which day: it compares parts of one of `dates` that
    tell its days apart with what is written. One that compares them with another date of the row,
    or a number of it, says something of the row and asks no day."""
    read = list(condition_columns(c))
    of = {_told(x) or x.name for x in read}
    own = all(x.table.id == table.id and not x.via for x in read)
    return own and len(of) == 1 and of <= set(dates) and any(_told(x) for x in read)


def _asks_a_day(c: BoundCondition, table: BoundTable, dates: Collection[str]) -> bool:
    """Whether a condition, or one in it, asks which day."""
    return any(_asks_day(x, table, dates) for x in _leaves(c))


def _of_days(c: BoundCondition, table: BoundTable, dates: Collection[str]) -> bool:
    """Whether a condition is one of the days of `table` alone: it asks which, and reads nothing
    else of the row but those dates."""
    return _asks_a_day(c, table, dates) and all(
        x.table.id == table.id and not x.via and (x.name in dates or _told(x) in dates)
        for x in condition_columns(c)
    )


def by_part(d: BoundDimension, table: BoundTable, dates: Collection[str]) -> bool:
    """Whether a breakdown is by a part of one of `dates` that tells its days apart."""
    if d.rows_in is not None:
        return False
    if d.labels is not None:
        return any(_asks_a_day(c, table, dates) for c, _ in d.labels.branches)
    return _is_part(d.column, table, dates)


def _is_part(x: BoundColumn | None, table: BoundTable, dates: Collection[str]) -> bool:
    return x is not None and x.table.id == table.id and not x.via and _told(x) in dates


def _conditions_of(m: BoundMeasure) -> tuple[BoundCondition, ...]:
    return (*m.metric_filters, *m.filters)


def _figure_asks(m: BoundMeasure, table: BoundTable, dates: Collection[str]) -> bool:
    """Whether a figure asks of the days: how many different ones there are, or by a condition of
    its own or one its number is chosen by."""
    if m.agg == "count_distinct" and _is_part(m.target, table, dates):
        return True
    asked = [*_conditions_of(m), *(_chosen_by(m.expression) if m.expression is not None else ())]
    return any(_asks_a_day(c, table, dates) for c in asked)


def _chosen_by(e: BoundExpression) -> Iterator[BoundCondition]:
    """The conditions the cases of a number are chosen by."""
    if isinstance(e, BoundCase):
        yield from (when for when, _ in e.branches)
    for inner in _inside(e):
        yield from _chosen_by(inner)


def _asked_of(spec: BoundSpec) -> tuple[bool, bool]:
    """Whether a question asks anything of the days of its table by a part of them, and whether
    all it counts is of the days it asks (a snapshot's figures are each day's again)."""
    if not spec.tables or spec.inner is not None:
        return False, False
    table = spec.tables[0]
    if not (dates := _dates_of(table)):
        return False, False
    figures = [x for m in spec.measures for x in (m, m.divided_by) if x is not None]
    asking = [_figure_asks(m, table, dates) for m in figures]
    # A row shown with a part of its day beside it asks no day.
    broken = bool(figures) and any(by_part(d, table, dates) for d in spec.dimensions)
    kept = [c for _, c in spec.filters]
    return (
        broken or any(asking) or any(_asks_a_day(c, table, dates) for c in kept),
        broken or (bool(asking) and all(asking)) or any(_of_days(c, table, dates) for c in kept),
    )


def asks_days(spec: BoundSpec) -> bool:
    """Whether a question of no period asks its rows of the days of their table (definition table
    date.part): it is read on every partition then, never on the newest alone, which is one day and
    mostly none of those asked. A daily snapshot holds the same things again each day, so that its
    other figures would be added up over them: read so only where all it counts is of those days."""
    asked, wholly = _asked_of(spec)
    if asked and not wholly and spec.tables[0].day_key is not None:
        raise Unsupported("plan.unplanned", field=f"{spec.tables[0].id}.{spec.tables[0].day_key}")
    return asked


def elsewhere_asks_days(rows: BoundSpec, comes_to: BoundHaving | BoundComing | None) -> bool:
    """Whether rows elsewhere (`rows`: their table and the conditions they are kept by) are asked
    of the days of their table: by such a condition, or by what they come to for each subject
    (three different days)."""
    table = rows.tables[0]
    dates = _dates_of(table)
    if isinstance(comes_to, BoundComing):
        counted = any(_figure_asks(m, table, dates) for m in comes_to.figures)
    else:
        counted = comes_to is not None and comes_to.agg == "count_distinct"
        counted = counted and _is_part(comes_to.column if comes_to else None, table, dates)
    return counted or asks_days(rows)


def day_conditions(
    spec: BoundSpec, m: BoundMeasure, *, daily: bool = False
) -> tuple[BoundCondition, ...]:
    """The conditions on the parts of a snapshot's day that its count's one day is chosen under
    (definition table date.part): the newest day taken of those that hold them, the question's and
    the figure's own. One that asks the day or something else of the row, or a breakdown by a part
    of it, says no one day (`daily`: each bucket is a day already)."""
    table = m.table
    if table.day_key is None:
        return ()
    day = {table.day_key}
    kept: list[BoundCondition] = []
    for c in (*(c for _, c in spec.filters), *_conditions_of(m)):
        if _of_days(c, table, day):
            # What it asks, wherever the spec writes it: two figures' alike are one.
            kept.append(c if isinstance(c, BoundPredicate) else replace(c, source=""))
        elif not daily and _asks_a_day(c, table, day):
            raise Unsupported("plan.unplanned", field=f"{m.source}.filters")
    for d in spec.dimensions:
        if not daily and by_part(d, table, day):
            raise Unsupported("plan.unplanned", field=f"dimensions[{d.index}]")
    return tuple(kept)


def asks_a_day_of(conditions: Iterable[BoundCondition], axes: Collection[tuple[str, str]]) -> bool:
    """Whether a condition asks which day of the bucketed date (`axes`): it may keep none of the
    days of a bucket."""
    dates = {date for _, date in axes}
    return any(
        _asks_day(x, x.column.table, dates) and (x.column.table.id, _told(x.column)) in axes
        for c in conditions
        for x in _leaves(c)
        if isinstance(x, BoundPredicate)
    )


def of_parts(c: BoundCondition, axes: Collection[tuple[str, str]]) -> bool:
    """Whether a condition reads nothing but parts of the bucketed date (`axes`) that tell its days
    apart, each compared with what is written: it is as true of a day as of a row of that day."""
    return all(
        isinstance(x, BoundPredicate)
        and not x.column.via
        and (x.column.table.id, _told(x.column)) in axes
        for x in _leaves(c)
    )


def on_day(c: BoundCondition, day: exp.Expr) -> exp.Expr:
    """Such a condition (of_parts) as SQL, of a day there is (a DATE): one of a calendar."""
    if isinstance(c, BoundTree):
        items = [on_day(x, day) for x in c.items]
        if c.kind == "all_of":
            kept = all_of(items)
            assert kept is not None
            return exp.paren(kept, copy=False)
        either = exp.paren(any_of(items), copy=False)
        return either if c.kind == "any_of" else exp.not_(either)
    assert isinstance(c, BoundPredicate)
    part = split(c.column.name)
    assert part is not None
    return compare(c, _of_day(part[1], day))


def _columns_in(node: Any) -> Iterator[BoundColumn]:
    """Every column a plan, or a piece of one, reads."""
    if isinstance(node, BoundColumn):
        yield node
    elif isinstance(node, tuple | list | frozenset):
        for value in node:
            yield from _columns_in(value)
    elif is_dataclass(node) and not isinstance(node, BoundTable):
        for f in fields(node):
            yield from _columns_in(getattr(node, f.name))


def check_days_read(plan: Plan) -> None:
    """A parent of dated partitions met on its newest is of one day: a part of that day says
    nothing of the rows it is read beside. Refused, never answered as one day's."""
    for column in set(_columns_in(plan)):
        parent = column.via[-1] if column.via else None
        if parent is None or parent.aligned_on is not None:
            continue
        if (told := _told(column)) is not None and told in column.table.partition_keys:
            raise Unsupported("plan.unplanned", field=f"{column.table.id}.{column.name}")


# ======================================================================================
# The days of a calendar
# ======================================================================================


# Every pattern of days a calendar has, a century with no leap year among them: what leaves no
# bucket of these years out leaves none of any.
EVERY_YEAR = (date(1997, 1, 1), date(2104, 12, 1))


def days_kept_by(
    p: BoundPredicate, axes: Collection[tuple[str, str]], start: date | None, end: date | None
) -> Days | None:
    """The days from `start` to `end` that hold a condition on a part of the bucketed date
    (`axes`), as intervals; None: it is on no such part. With no ends to look between, every day
    may be one."""
    table = p.column.table
    told = _told(p.column) if not p.column.via else None
    if told is None or (table.id, told) not in axes:
        return None
    if start is None or end is None:
        return EVERY_DAY
    part = split(p.column.name)
    assert part is not None
    found: list[tuple[date, date]] = []
    day = start
    while day <= end:
        if _holds(p, _of_a_day(part[1].name, day)):
            if found and found[-1][1] + _ONE == day:
                found[-1] = (found[-1][0], day)
            else:
                found.append((day, day))
        day += _ONE
    return tuple(found)


_ONE = timedelta(days=1)


def _of_a_day(part: str, day: date) -> int | str:
    """The part of a day, as its SQL reads it."""
    if part == "date":
        return day.isoformat()
    if part == "year_month":
        return day.isoformat()[:7]
    if part == "days_left_in_month":
        return monthrange(day.year, day.month)[1] - day.day
    return {
        "year": day.year,
        "quarter_of_year": (day.month - 1) // 3 + 1,
        "month_of_year": day.month,
        "day_of_month": day.day,
        "day_of_week": day.isoweekday(),
    }[part]


def _holds(p: BoundPredicate, value: int | str) -> bool:
    """Whether a condition holds of a part's value, one there is."""
    if p.op == "is null":
        return False
    if p.op == "is not null":
        return True
    if p.op in ("like", "not like"):
        return True  # it says no set of days: every one may be kept
    written = [float(v) if isinstance(value, int) else v for v in p.values]
    of: Any = float(value) if isinstance(value, int) else value
    if p.op in ("=", "in"):
        return of in written
    if p.op in ("!=", "not in"):
        return of not in written
    if p.op == "between":
        return bool(written[0] <= of <= written[1])
    return bool(_ORDER[p.op](of, written[0]))


_ORDER = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
