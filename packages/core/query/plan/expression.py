"""A number computed on each row (definition table measure.expression), bound: its columns
reached from the counted row (its own, or N:1), each a number; a mapped column's values each
one the column was measured to hold; a number chosen by conditions on the row
(expression.case); the time from one of its moments to another (expression.elapsed); a number
brought to a multiple of a unit (expression.rounded); a function of one (expression.applied);
and the SQL type the computation has, as Trino types it (exact but for a division, whose
quotient is a DOUBLE, and a function's result).

A condition on the row (definition table cond.tree) is bound here too, the two reading each
other: a case chooses by conditions, and a condition compares numbers computed on the row.

The numbers are exact as the writer wrote them (a model's JSON number read back as its
shortest decimal: 0.2 is 0.2, never the binary double nearest it).
"""

import math
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import replace
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_UP,
    ROUND_UP,
    Decimal,
    InvalidOperation,
    localcontext,
)
from typing import Literal

from core.knowledge.assemble import MAX_DOMAIN_VALUES
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.sql import is_number
from core.query.plan.bound import (
    BoundApplied,
    BoundArithmetic,
    BoundCase,
    BoundChosen,
    BoundColumn,
    BoundCompared,
    BoundCondition,
    BoundDay,
    BoundElapsed,
    BoundExpression,
    BoundGiven,
    BoundMapped,
    BoundMeasure,
    BoundMoment,
    BoundNumber,
    BoundOneRow,
    BoundPredicate,
    BoundRounded,
    BoundSquareRoot,
    BoundThingRows,
    BoundTree,
)
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.resolve_tables import (
    _condition,
    _reached,
    _table,
    _typed_check,
    known_column,
    table_rules,
)
from core.query.spec import (
    CONDITION_DEPTH,
    CONDITION_NODES,
    COUNTED_BY_DATE,
    SPREADS,
    ColumnsCompared,
    Condition,
    ConditionTree,
    ElapsedTime,
    Expression,
    Mapped,
    Moment,
    OneRow,
    RoundWay,
    RowFunction,
    RowsIn,
    tree_shape,
)
from core.query.stored_values import stored_forms

# What a number on each row is aggregated by: an adding or ordering figure of numbers, the middle
# of them, or how far apart they lie.
EXPRESSION_AGGREGATIONS = frozenset({"sum", "avg", "min", "max", "median"}) | SPREADS
# The most digits after the point an exact number of Trino's holds (DECIMAL(38, s)).
MOST_SCALE = 38
# What a number rounded on its row is read as first: the digits a DECIMAL holds, this many of
# them after the point (definition table expression.rounded).
ROUNDED_DIGITS, ROUNDED_PLACES = 38, 12
# The most times a number is multiplied by itself where a formula writes a whole power of it.
MOST_POWER = 4
# The held values said in a refusal, at most.
_HELD_SAID = 20

Kind = Literal["integer", "decimal", "double"]

# What binds a condition that asks of the thing a row is of (definition table cond.thing_rows),
# where one is planned: the rows it asks, and the field they are written in.
type Things = Callable[[RowsIn, str], BoundThingRows]


def exact(number: float) -> Decimal:
    """A written number as the decimal it was written as (its shortest repr), of no digit
    it does not need: 30.0 is 30, 0.50 is 0.5, -0.0 is 0."""
    value = Decimal(repr(number))
    if value == value.to_integral_value():
        return Decimal(int(value))
    return value.normalize()


def bound_expression(
    snapshot: KnowledgeSnapshot, counted: str, e: Expression, measure: str, field: str
) -> BoundExpression:
    """`e` read from a row of `counted`; refused where a column is no number, a mapped value
    is not one its column holds, or the knowledge cannot tell which values it holds."""
    if e.column is not None:
        column = _reached(
            snapshot, counted, e.column.table, e.column.column, via=e.column.via, field=field
        )
        if not is_number(column.type):
            raise ResolveError(
                "expression.not_number",
                measure=measure,
                column=column.name,
                column_label=column.label,
            )
        return column
    if e.sqrt is not None:
        return BoundSquareRoot(
            bound_expression(snapshot, counted, e.sqrt, measure, f"{field}.sqrt")
        )
    if e.applied is not None:
        a, at = e.applied, f"{field}.applied"
        return BoundApplied(
            a.name,
            bound_expression(snapshot, counted, a.of, measure, f"{at}.of"),
            bound_expression(snapshot, counted, a.by, measure, f"{at}.by")
            if a.by is not None
            else None,
        )
    if e.rounded is not None:
        value = bound_expression(snapshot, counted, e.rounded.of, measure, f"{field}.rounded.of")
        return BoundRounded(value, e.rounded.way, exact(e.rounded.unit))
    if e.number is not None:
        return BoundNumber(exact(e.number))
    if e.mapped is not None:
        return _mapped(snapshot, counted, e.mapped, measure, field)
    if e.elapsed is not None:
        return _elapsed(snapshot, counted, e.elapsed, measure, field)
    if e.case is not None:
        return BoundCase(
            tuple(
                (
                    bound_condition(snapshot, counted, b.when, measure, f"{field}.case.{i}.when"),
                    bound_expression(snapshot, counted, b.then, measure, f"{field}.case.{i}.then"),
                )
                for i, b in enumerate(e.case.branches)
            ),
            bound_expression(snapshot, counted, e.case.otherwise, measure, f"{field}.case.else")
            if e.case.otherwise is not None
            else None,
        )
    assert e.op is not None and e.left is not None and e.right is not None
    return BoundArithmetic(
        e.op,
        bound_expression(snapshot, counted, e.left, measure, f"{field}.left"),
        bound_expression(snapshot, counted, e.right, measure, f"{field}.right"),
    )


def bound_condition(
    snapshot: KnowledgeSnapshot,
    counted: str,
    c: Condition | ConditionTree,
    measure: str,
    field: str,
    things: Things | None = None,
) -> BoundCondition:
    """A condition on each row of `counted` (definition table cond.tree): a column's, as a
    filter reads it; a number computed on the row compared; or a group of them. Refused past
    CONDITION_DEPTH groups nested or CONDITION_NODES nodes, and where it compares a group's
    figure (a group's labels only: plan/conditions.py). What it asks of the thing the row is of
    is bound by `things`: not planned where there is none (another table's rows, a case)."""
    nodes, depth = tree_shape(c)
    if depth > CONDITION_DEPTH:
        raise ResolveError("condition.too_deep", field=field, depth=CONDITION_DEPTH)
    if nodes > CONDITION_NODES:
        raise ResolveError("condition.too_many", field=field, nodes=CONDITION_NODES)
    return _bound_condition(snapshot, counted, c, measure, field, things)


def _bound_condition(
    snapshot: KnowledgeSnapshot,
    counted: str,
    c: Condition | ConditionTree,
    measure: str,
    field: str,
    things: Things | None,
) -> BoundCondition:
    if isinstance(c, Condition):
        return _condition(snapshot, counted, c, field=field)
    if c.figure is not None:
        raise ResolveError("condition.grain", field=field)
    if c.compared is not None:
        x = c.compared
        left = bound_expression(snapshot, counted, x.expression, measure, f"{field}.compared")
        right: BoundExpression = (
            BoundNumber(exact(x.value))
            if x.value is not None
            else bound_expression(
                snapshot, counted, _other(x.other), measure, f"{field}.compared.other"
            )
        )
        kind_of(left, measure)  # refused here when past what a decimal holds
        kind_of(right, measure)
        return BoundCompared(left, x.op, right)
    if c.columns is not None:
        return columns_compared(snapshot, counted, c.columns, f"{field}.columns")
    if c.one_row is not None:
        return _one_row(snapshot, counted, c.one_row, measure, f"{field}.one_row")
    if c.thing_rows is not None:
        if things is None:
            raise Unsupported("plan.unplanned", field=f"{field}.thing_rows")
        return things(c.thing_rows, f"{field}.thing_rows")
    kind: Literal["all_of", "any_of", "none_of"] = (
        "all_of" if c.all_of else "any_of" if c.any_of else "none_of"
    )
    return BoundTree(
        kind,
        tuple(
            _bound_condition(snapshot, counted, inner, measure, f"{field}.{kind}.{i}", things)
            for i, inner in enumerate(c.items)
        ),
    )


# The kinds of values rows are told apart and put in order by (value_kind).
IN_ORDER = frozenset({"number", "text", "date", "timestamp", "boolean"})


def _one_row(
    snapshot: KnowledgeSnapshot, counted: str, x: OneRow, measure: str, field: str
) -> BoundOneRow:
    """Definition table cond.one_row: the row kept of each thing, picked among its table's rows
    as they are counted. Rows alike in every column said are told apart by the columns the
    analysis counted one row of each of, the way of the first said; where none is said the least
    of them, or none is picked (any_row). Not planned: a table of dated partitions (which of its
    days the thing's rows are of), an inner query's rows, a condition the rows are picked among on
    another table's column or on a row kept so."""
    table = _table(snapshot, x.table)
    if table.id == "over" or table.temporal_partition_keys:
        raise Unsupported("plan.unplanned", field=field)

    def read(name: str) -> BoundColumn:
        column = _reached(snapshot, counted, x.table, name, via=x.via, field=field)
        if value_kind(column.type) not in IN_ORDER:
            raise Unsupported("plan.unplanned", field=field)
        return column

    key = table.key_columns if table.key_verified else next(iter(table.unique_sets), [])
    keyed = bool(key) and set(key) <= {c.name for c in table.columns}
    each = tuple(read(name) for name in x.each)
    said = [(read(name), least) for name, least in x.order()]
    rest = [(read(name), x.earliest or x.by is None) for name in (key if keyed else [])]
    among = []
    for i, c in enumerate(x.among):
        found = bound_condition(snapshot, x.table, c, measure, f"{field}.among.{i}")
        if any(column.via for column in condition_columns(found)) or any(one_rows_in(found)):
            raise Unsupported("plan.unplanned", field=f"{field}.among.{i}")
        among.append(found)
    return BoundOneRow(
        each=each,
        order=(*said, *(k for k in rest if k[0] not in {c for c, _ in said})),
        said=len(said),
        keyed=keyed,
        among=tuple(among),
        rules=table_rules(snapshot, table),
    )


def one_rows_in(c: BoundCondition) -> Iterator[BoundOneRow]:
    """The rows kept one of each thing a condition asks (in a case it compares too)."""
    if isinstance(c, BoundOneRow):
        yield c
    elif isinstance(c, BoundCompared):
        for e in (c.left, c.right):
            yield from expression_one_rows(e)
    elif isinstance(c, BoundTree):
        for inner in c.items:
            yield from one_rows_in(inner)


def things_in(c: BoundCondition) -> Iterator[BoundThingRows]:
    """What a condition asks of the thing the row is of (in no case it compares: not planned)."""
    if isinstance(c, BoundThingRows):
        yield c
    elif isinstance(c, BoundTree):
        for inner in c.items:
            yield from things_in(inner)


def expression_one_rows(e: BoundExpression) -> Iterator[BoundOneRow]:
    """The same of the conditions a case of an expression chooses by."""
    for when in cases_of(e):
        yield from one_rows_in(when)


def cases_of(e: BoundExpression) -> Iterator[BoundCondition]:
    """The conditions a case of an expression chooses by."""
    if isinstance(e, BoundCase):
        yield from (when for when, _ in e.branches)
    for inner in _inside(e):
        yield from cases_of(inner)


def apart_from_time(asked: Iterable[BoundOneRow], spans: Iterable[BoundColumn]) -> None:
    """Definition table cond.one_row: rows read in time (`spans`: the dates a period, a bucket, a
    window or a range of days reads them by) along a column they are put in order by have two
    readings, the last row up to the span's end and the last row where it is in the span: refused,
    never counted as one of them."""
    dates = {(c.table.id, c.name) for c in spans}
    for x in asked:
        for column, _ in x.order[: x.said]:
            if (column.table.id, column.name) in dates:
                raise Unsupported(
                    "condition.one_row_period",
                    column=column.name,
                    column_label=column.label,
                    each=", ".join(c.label for c in x.each),
                )


def columns_compared(
    snapshot: KnowledgeSnapshot, counted: str, x: ColumnsCompared, field: str
) -> BoundCompared:
    """Two columns of a row of `counted` compared (definition table cond.columns), each
    reached as a filter's column is (its own table, or one an N:1 join reaches), as stored
    where both are of one kind (value_kind) and by their days where they hold days written
    apart (compared_by_day): Trino compares no text with a number nor a date with a text
    (TYPE_MISMATCH), so any other pair is refused as a figure of another kind is."""
    left = _reached(
        snapshot, counted, x.column.table, x.column.column, via=x.column.via, field=field
    )
    right = _reached(snapshot, counted, x.other.table, x.other.column, via=x.other.via, field=field)
    if not _written_alike(left, right) and not _by_day(left, right):
        raise ResolveError(
            "compare.unlike",
            measure=left.label or left.name,
            kind=left.type.lower(),
            other=right.label or right.name,
        )
    return BoundCompared(left, x.op, right, written="columns")


def _written_alike(a: BoundColumn, b: BoundColumn) -> bool:
    """Whether two columns' stored values compare as they are: of one kind, and two text
    dates of one form ('20260704' and '2026-07-04' are not)."""
    forms = {a.form, b.form} - {None}
    return value_kind(a.type) == value_kind(b.type) and len(forms) < 2


def _moment(c: BoundColumn) -> str | None:
    """What a column's values are of time: a "date" or a "timestamp", a text date by the
    form it writes (one not measured is read as days, as a bucket of it is); None: neither."""
    if (kind := value_kind(c.type)) in ("date", "timestamp"):
        return kind
    if c.form is None:
        return None
    return "timestamp" if c.form in ("iso_time", "compact_time") else "date"


def _by_day(a: BoundColumn, b: BoundColumn) -> bool:
    moments = {_moment(a), _moment(b)}
    if moments == {"date", "timestamp"}:
        return True
    return moments == {"date"} and not _written_alike(a, b)


def compared_by_day(c: BoundCompared) -> bool:
    """Whether two columns compared are read by their days (definition table cond.columns):
    a time and a day, or two days written in two ways. A parcel due on the 4th and handed
    over that day at 21:00 is in time; compared as the stored values the day is its first
    instant, and every hour of it would be late."""
    if c.written != "columns":
        return False
    assert isinstance(c.left, BoundColumn) and isinstance(c.right, BoundColumn)
    return _by_day(c.left, c.right)


def time_by_day(c: BoundCompared) -> tuple[BoundColumn, BoundColumn] | None:
    """The time and the day of two columns compared by their days, the time first; None
    where neither holds a time of day the other has not."""
    if not compared_by_day(c):
        return None
    a, b = c.left, c.right
    assert isinstance(a, BoundColumn) and isinstance(b, BoundColumn)
    if _moment(a) == _moment(b):
        return None
    return (a, b) if _moment(a) == "timestamp" else (b, a)


def value_kind(type_: str) -> str:
    """The kind of a column's values two columns compared must share: a number (of any
    numeric type), a text, a date, a timestamp, a truth value; another type its own."""
    kind = type_.lower().replace(" ", "")
    if is_number(kind):
        return "number"
    for name, prefixes in (
        ("text", ("varchar", "char", "string")),
        ("timestamp", ("timestamp",)),
        ("date", ("date",)),
        ("boolean", ("boolean",)),
    ):
        if kind.startswith(prefixes):
            return name
    return kind


def _other(e: Expression | None) -> Expression:
    assert e is not None  # a compared holds a value or another (its validator)
    return e


def condition_columns(c: BoundCondition) -> Iterator[BoundColumn]:
    """The columns a condition on the row reads, its numbers' too, in order: of what is asked of
    the thing it is of, those that say which thing, and the row's own date."""
    if isinstance(c, BoundPredicate):
        yield c.column
    elif isinstance(c, BoundCompared):
        yield from columns_of(c.left)
        yield from columns_of(c.right)
    elif isinstance(c, BoundOneRow):
        yield from c.each
        yield from (column for column, _ in c.order)
        for inner in c.among:
            for column in condition_columns(inner):
                yield replace(column, via=c.via, via_selected=c.each[0].via_selected)
    elif isinstance(c, BoundThingRows):
        yield from c.rows.mine
        if c.rows.later is not None:
            yield c.rows.later.of
    elif isinstance(c, BoundTree):
        for inner in c.items:
            yield from condition_columns(inner)


def predicates_in(c: BoundCondition) -> Iterator[BoundPredicate]:
    """The conditions on a column anywhere in a condition (in a case it compares too), in
    order."""
    if isinstance(c, BoundPredicate):
        yield c
    elif isinstance(c, BoundCompared):
        for e in (c.left, c.right):
            yield from expression_predicates(e)
    elif isinstance(c, BoundTree | BoundOneRow):
        for inner in c.items if isinstance(c, BoundTree) else c.among:
            yield from predicates_in(inner)


def expression_predicates(e: BoundExpression) -> Iterator[BoundPredicate]:
    """The conditions on a column a case of an expression chooses by, in order."""
    if isinstance(e, BoundCase):
        for when, _ in e.branches:
            yield from predicates_in(when)
    for inner in _inside(e):
        yield from expression_predicates(inner)


def compared_in(c: BoundCondition) -> Iterator[BoundCompared]:
    """The numbers compared in a condition (not inside a case one of them holds)."""
    if isinstance(c, BoundCompared):
        yield c
    elif isinstance(c, BoundTree | BoundOneRow):
        for inner in c.items if isinstance(c, BoundTree) else c.among:
            yield from compared_in(inner)


def _elapsed(
    snapshot: KnowledgeSnapshot, counted: str, e: ElapsedTime, measure: str, field: str
) -> BoundElapsed:
    """Definition table expression.elapsed: each of its two ends a day or a time of the row."""

    def bound(m: Moment, at: str) -> BoundMoment:
        if m.column is not None:
            c = _reached(
                snapshot, counted, m.column.table, m.column.column, via=m.column.via, field=at
            )
            _measurable(c, e, measure)
            return c
        if m.day is not None:
            if e.unit not in COUNTED_BY_DATE:
                raise ResolveError(
                    "elapsed.only_days", measure=measure, column_label=str(m.day), unit=e.unit
                )
            return BoundDay(m.day)
        assert m.among, "the day a question is asked of is written before it is bound (on_day)"
        kind: Literal["first_of", "latest_of", "earliest_of"] = (
            "first_of" if m.first_of else "latest_of" if m.latest_of else "earliest_of"
        )
        return BoundChosen(kind, tuple(bound(x, f"{at}.{kind}.{i}") for i, x in enumerate(m.among)))

    start, end = bound(e.start, f"{field}.elapsed.start"), bound(e.end, f"{field}.elapsed.end")
    if start == end:
        raise ResolveError("elapsed.same", measure=measure)
    return BoundElapsed(start, end, e.unit, whole=e.whole or e.unit in COUNTED_BY_DATE)


def _measurable(c: BoundColumn, e: ElapsedTime, measure: str) -> None:
    """A column whose values tell the unit asked: a day or a time by days or more; by hours or
    less a time stored as one (a day's hours are not its midnight's, and a text's are not
    read)."""
    kind = _moment(c)
    if kind is None:
        raise ResolveError(
            "elapsed.not_time", measure=measure, column=c.name, column_label=c.label or c.name
        )
    if e.unit in COUNTED_BY_DATE or value_kind(c.type) == "timestamp":
        return
    if kind == "timestamp" or c.form == "iso_or_compact":
        raise Unsupported("plan.unplanned", field="elapsed.text_time")
    raise ResolveError(
        "elapsed.only_days", measure=measure, column_label=c.label or c.name, unit=e.unit
    )


def moment_columns(m: BoundMoment) -> Iterator[BoundColumn]:
    """The columns a moment of the row is read from, in order."""
    if isinstance(m, BoundColumn):
        yield m
    elif isinstance(m, BoundChosen):
        for inner in m.among:
            yield from moment_columns(inner)


def _mapped(
    snapshot: KnowledgeSnapshot, counted: str, m: Mapped, measure: str, field: str
) -> BoundMapped:
    column = _reached(snapshot, counted, m.table, m.column, via=m.via, field=field)
    held = held_values(snapshot, column)
    if held is None:
        raise ResolveError(
            "expression.values_unmeasured",
            measure=measure,
            column=column.name,
            column_label=column.label,
        )
    known = known_column(column)
    numbers: dict[str, Decimal] = {}
    for n in m.numbers:
        _typed_check(column, n.value)  # a value of the column's type (filter.value_type)
        # Each value as the column stores it (definition table cond.stored_value).
        forms = stored_forms(known, n.value)
        if not any(_holds(column, held, v) for v in forms):
            raise ResolveError(
                "expression.value_unheld",
                measure=measure,
                column=column.name,
                column_label=column.label,
                value=n.value,
                held=", ".join(held[:_HELD_SAID]),
            )
        for v in forms:
            numbers.setdefault(v, exact(n.number))  # the first value naming it, as CASE reads
    return BoundMapped(
        column,
        tuple(numbers.items()),
        exact(m.otherwise) if m.otherwise is not None else None,
    )


def held_values(snapshot: KnowledgeSnapshot, column: BoundColumn) -> list[str] | None:
    """The values a column was measured to hold: every value of its profile when it held
    few (ColumnKnowledge.values, listed only when complete), and the codes of the code list
    it is read through, when the list is whole. None: neither was measured."""
    known = next(c for c in column.table.knowledge.columns if c.name == column.name)
    found = list(known.values)
    domain = next((d for d in snapshot.code_domains if d.id == known.code_domain), None)
    if domain is not None and len(domain.values) < MAX_DOMAIN_VALUES:
        found += [v for v in domain.values if v not in found]
    return found or None


def _holds(column: BoundColumn, held: list[str], value: str) -> bool:
    kind = column.type.lower()
    if is_number(kind):
        return any(_same_number(v, value) for v in held)
    if kind.startswith("boolean"):
        return value.lower() in {v.lower() for v in held}
    return value in held


def _same_number(a: str, b: str) -> bool:
    try:
        return Decimal(a.strip()) == Decimal(b.strip())
    except ArithmeticError:
        return False


def columns_of(e: BoundExpression) -> Iterator[BoundColumn]:
    """The columns an expression reads, a moment's and a case's conditions' too, in order."""
    if isinstance(e, BoundColumn):
        yield e
    elif isinstance(e, BoundMapped):
        yield e.column
    elif isinstance(e, BoundElapsed):
        yield from moment_columns(e.start)
        yield from moment_columns(e.end)
    elif isinstance(e, BoundSquareRoot | BoundRounded):
        yield from columns_of(e.value)
    elif isinstance(e, BoundApplied):
        for number in e.numbers():
            yield from columns_of(number)
    elif isinstance(e, BoundArithmetic):
        yield from columns_of(e.left)
        yield from columns_of(e.right)
    elif isinstance(e, BoundCase):
        for when, then in e.branches:
            yield from condition_columns(when)
            yield from columns_of(then)
        if e.otherwise is not None:
            yield from columns_of(e.otherwise)


def _inside(e: BoundExpression) -> Iterator[BoundExpression]:
    """The expressions directly inside one: an operation's two; a function's; a case's numbers
    and those its conditions compare."""
    if isinstance(e, BoundSquareRoot | BoundRounded):
        yield e.value
    elif isinstance(e, BoundApplied):
        yield from e.numbers()
    elif isinstance(e, BoundArithmetic):
        yield from (e.left, e.right)
    elif isinstance(e, BoundCase):
        for when, then in e.branches:
            for compared in compared_in(when):
                yield from (compared.left, compared.right)
            yield then
        if e.otherwise is not None:
            yield e.otherwise


def mapped_of(e: BoundExpression) -> Iterator[BoundMapped]:
    if isinstance(e, BoundMapped):
        yield e
    for inner in _inside(e):
        yield from mapped_of(inner)


def functions_of(e: BoundExpression) -> list[BoundApplied]:
    """The functions a number of the row is put through that may come to no number, those of
    its cases' conditions too: all but the one that drops its sign (abs)."""
    own = [e] if isinstance(e, BoundApplied) and e.name != "abs" else []
    return own + [f for inner in _inside(e) for f in functions_of(inner)]


def divides(e: BoundExpression) -> bool:
    return (isinstance(e, BoundArithmetic) and e.op == "/") or any(
        divides(inner) for inner in _inside(e)
    )


def scale_of(value: Decimal) -> int:
    """The digits after the point a number needs (0.50 needs 1, 20 none)."""
    exponent = value.normalize().as_tuple().exponent
    assert isinstance(exponent, int)
    return max(0, -exponent)


def digits_of(value: Decimal) -> int:
    """The digits a number is written with, its whole part and its fraction."""
    return len(str(abs(int(value)))) + scale_of(value)  # a fraction's whole part is one 0


def brought_to(value: Decimal, way: RoundWay, unit: Decimal) -> Decimal:
    """A number brought to a multiple of `unit` (definition table expression.rounded): toward
    zero, away from it, or to the nearer, half of one away from zero."""
    how = {"down": ROUND_DOWN, "up": ROUND_UP, "nearest": ROUND_HALF_UP}[way]
    with localcontext(prec=ROUNDED_DIGITS * 2):
        return (value / unit).quantize(Decimal(1), rounding=how) * unit


def as_written(value: float) -> Decimal | None:
    """A DOUBLE as the decimal it is rounded as: its 15 significant digits (56.99999999999999
    is 57), to ROUNDED_PLACES after the point; None where it holds no number."""
    if not math.isfinite(value):
        return None
    with localcontext(prec=ROUNDED_DIGITS):
        written = Decimal(format(value, ".14e"))
        try:
            return written.quantize(Decimal(1).scaleb(-ROUNDED_PLACES), rounding=ROUND_HALF_UP)
        except InvalidOperation:  # more digits than a DECIMAL holds
            return None


_FUNCTIONS: dict[RowFunction, Callable[..., float]] = {
    "ln": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "exp": math.exp,
    "abs": abs,
    "power": math.pow,
}


def function_of(name: RowFunction, of: Sequence[float | None]) -> float | None:
    """A function of a row's numbers (definition table expression.applied): none where one of
    them is none, or it comes to no finite number."""
    try:
        made = _FUNCTIONS[name](*of)
    except TypeError, ValueError, OverflowError:
        return None
    return made if math.isfinite(made) else None


def number_of(m: BoundMeasure) -> BoundExpression | None:
    """The number computed on each row that a figure aggregates, None for one of a column as it is
    kept (or of no number of the row): its expression, or its column, with every column of them
    said to be read in the unit it is given in so read (definition table measure.given_in)."""
    value = m.expression if m.expression is not None else m.target
    return as_given(value, m.given) if m.given and value is not None else m.expression


def as_given(e: BoundExpression, given: Sequence[BoundGiven]) -> BoundExpression:
    """`e` with the columns `given` names read each in the unit it is given in, wherever the
    number is made of one. A condition of a case compares its columns as they are kept."""
    if isinstance(e, BoundColumn):
        turn = next((g for g in given if (g.table, g.column) == (e.table.id, e.name)), None)
        return e if turn is None else _turned(e, turn)
    if isinstance(e, BoundArithmetic):
        return replace(e, left=as_given(e.left, given), right=as_given(e.right, given))
    if isinstance(e, BoundCase):
        return replace(
            e,
            branches=tuple((when, as_given(then, given)) for when, then in e.branches),
            otherwise=None if e.otherwise is None else as_given(e.otherwise, given),
        )
    if isinstance(e, BoundApplied | BoundRounded | BoundSquareRoot):
        return replace(e, value=as_given(e.value, given))
    return e


def numbers_read(e: BoundExpression) -> Iterator[BoundColumn]:
    """The columns whose own values a number is made of (as_given): none of those its cases choose
    by, or read as other numbers."""
    if isinstance(e, BoundColumn):
        yield e
    elif isinstance(e, BoundArithmetic):
        yield from (*numbers_read(e.left), *numbers_read(e.right))
    elif isinstance(e, BoundCase):
        for number in (*(then for _, then in e.branches), e.otherwise):
            yield from numbers_read(number) if number is not None else ()
    elif isinstance(e, BoundApplied | BoundRounded | BoundSquareRoot):
        yield from numbers_read(e.value)


def _turned(column: BoundColumn, turn: BoundGiven) -> BoundExpression:
    """A column's value in the unit it is given in: exact where the column's is and the one unit
    is a power of ten of the other, as a DECIMAL holds it (one place left for the mean of two of
    them, agg.median), else a DOUBLE quotient."""
    if turn.op == "*":
        return BoundArithmetic("*", column, BoundNumber(Decimal(turn.by)))
    (kind, scale), places = column_kind(column.type), len(str(turn.by)) - 1
    if kind != "double" and turn.by == 10**places and scale + places < MOST_SCALE:
        return BoundArithmetic("*", column, BoundNumber(Decimal(1).scaleb(-places)))
    return BoundArithmetic("/", column, BoundNumber(Decimal(turn.by)))


def column_kind(type_: str) -> tuple[Kind, int]:
    kind = type_.lower().replace(" ", "")
    if kind.startswith("decimal"):
        inside = kind[len("decimal") :].strip("()").split(",")
        return "decimal", int(inside[1]) if len(inside) == 2 and inside[1] else 0
    if kind.startswith(("double", "float", "real")):
        return "double", 0
    return "integer", 0


def numbers_kind(values: list[Decimal]) -> tuple[Kind, int]:
    """Numbers written alike, as Trino types them together: integers, else decimals of
    the most digits after the point any of them has."""
    scale = max((scale_of(v) for v in values), default=0)
    return ("integer", 0) if scale == 0 else ("decimal", scale)


def kind_of(e: BoundExpression, measure: str) -> tuple[Kind, int]:
    """The computation's type (Trino's): exact integers and decimals while it adds,
    subtracts and multiplies them (a sum's scale the larger, a product's the two added), a
    DOUBLE once a DOUBLE or a quotient is in it. Refused past what a decimal holds."""
    if isinstance(e, BoundColumn):
        return column_kind(e.type)
    if isinstance(e, BoundNumber | BoundMapped):
        values = (
            [e.value]
            if isinstance(e, BoundNumber)
            else [n for _, n in e.numbers] + ([e.otherwise] if e.otherwise is not None else [])
        )
        if any(digits_of(v) > MOST_SCALE for v in values):
            raise ResolveError("expression.too_precise", measure=measure, scale=str(MOST_SCALE))
        return numbers_kind(values)
    if isinstance(e, BoundSquareRoot):
        kind_of(e.value, measure)
        return "double", 0
    if isinstance(e, BoundApplied):
        kinds = [kind_of(number, measure) for number in e.numbers()]
        return kinds[0] if e.name == "abs" else ("double", 0)
    if isinstance(e, BoundRounded):
        kind_of(e.value, measure)
        return "decimal", scale_of(e.unit)
    if isinstance(e, BoundElapsed):
        return "integer" if e.whole else "double", 0
    if isinstance(e, BoundCase):
        return case_kind(e, measure)
    if e.op == "/":
        return "double", 0
    left, right = kind_of(e.left, measure), kind_of(e.right, measure)
    if "double" in (left[0], right[0]):
        return "double", 0
    if left[0] == right[0] == "integer":
        return "integer", 0
    scale = left[1] + right[1] if e.op == "*" else max(left[1], right[1])
    if scale > MOST_SCALE:
        raise ResolveError("expression.too_precise", measure=measure, scale=str(scale))
    return "decimal", scale


def case_kind(e: BoundCase, measure: str) -> tuple[Kind, int]:
    """A case's numbers typed together as Trino types a CASE's results (their common
    supertype): integers while all are, decimals of the most digits after the point any
    has once one is, a DOUBLE once one is (each is cast to it: lower_values). The numbers
    its conditions compare are typed too (refused past what a decimal holds), not with it."""
    for when, _ in e.branches:
        for compared in compared_in(when):
            kind_of(compared.left, measure)
            kind_of(compared.right, measure)
    kinds = [kind_of(then, measure) for _, then in e.branches]
    kinds += [kind_of(e.otherwise, measure)] if e.otherwise is not None else []
    if any(k == "double" for k, _ in kinds):
        return "double", 0
    if all(k == "integer" for k, _ in kinds):
        return "integer", 0
    return "decimal", max(scale for _, scale in kinds)


def sql_type_of(e: BoundExpression, measure: str) -> str:
    """The type the figures of an expression are declared as (I14): a total of integers a
    BIGINT, of decimals one of their scale and the most digits, else a DOUBLE."""
    kind, scale = kind_of(e, measure)
    if kind == "integer":
        return "BIGINT"
    if kind == "decimal":
        return f"DECIMAL(38,{scale})"
    return "DOUBLE"
