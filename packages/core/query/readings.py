"""How each column of an answer reads: a share of a whole as a percentage, a difference
of two fractional percentages as percentage points, any other figure as a number. This follows
what the figure is, never its values (a share reads the same in every period).

A share is a part of a whole counted alike: a measure deriving one (share, a rate of
change), a place read as a fraction of the rows (a percent rank, a cumulative share:
0.998 is 99.8%, as a percentile is read), a ratio of two counts of one subject, the
numerator's some of the denominator's (its conditions the denominator's and more), as
the screen reads a spec's
measures (web lib/answer-values.measureReadings, now told by this), or of one column added
up twice so (the amount of one kind of order over every order's); for an answer whose
SQL another path wrote, a division of two counts of one column, the numerator's rows some
of the denominator's (ratios.shares). The average of 1 on some rows and 0 on the others is
such a part too, written as one number of each row (named_percentages.share_of_rows). Any
other ratio (events per subject, an amount per subject) is a number: 3 devices per upload is
never 300%.

But one its writer names as a percentage, as the question or a document gives it
("Occupancy (%)": the nights sold over the nights a room could be), is shown as its name
says where what it divides makes it a fraction (named_percentages): two different things to
the knowledge, its values stood as 0.76 under "(%)" (2026-12-24). A mean of a column kept in
percent is named so too, and is one already.

A figure over an inner query (spec.over) that is one of an inner figure's values or lies
among them (their average, least, most, median or percentile, a subject's first or last)
reads as that figure does: the average of monthly shares is a share (34.81%, never 0.3481
under "average monthly share"); their sum or count is a number. So does the value a figure
had in the bucket before, and its average over the last few: a rate is not 36.5% in one
column and 0.3481 in the one of the month before.

The rows keep the value as it is (0.3949); a reading only says how it is shown (39.49%),
to a person and to whoever reads the answer for them (as_shown: the review of it).
"""

import re
from collections.abc import Sequence
from typing import Literal

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.named_percentages import (
    AMONG,
    OF_ONE,
    fraction,
    named_percent,
    share_of_rows,
)
from core.query.spec import (
    Condition,
    InnerQuery,
    Measure,
    QuerySpec,
    comes_to,
)

Reading = Literal["percent", "percentage_points", "number", ""]

# One subject counted: what (a concept, else the column), on which table, under what.
_Counted = tuple[str, str, frozenset[str]]
# An outer figure taking an inner query's n-th figure (table "over", column "mN").
_INNER = re.compile(r"m(\d+)")
# Figures made of another's values in other buckets, one of them or the average of a few.
_OF_ITS_VALUES = frozenset({"previous", "moving_average"})


def _subject(snapshot: KnowledgeSnapshot, table: str, column: str) -> str:
    for concept in snapshot.concepts:
        if any(b.table == table and b.columns == [column] for b in concept.bindings):
            return f"concept:{concept.name}"
    return f"{table}.{column}"


def _condition(table: str, f: object) -> str:
    value = getattr(f, "value", None)
    via = "".join(f" via {join}" for join in getattr(f, "via", None) or [])
    return f"{table}.{getattr(f, 'column', '')} {getattr(f, 'op', '')} {value!r}{via}"


def _metric(
    snapshot: KnowledgeSnapshot, metric: MetricKnowledge | None, dividing: bool = False
) -> _Counted | None:
    if metric is None or not metric.target_column or (metric.divide_by and not dividing):
        return None
    if metric.aggregation == "count_distinct":
        subject = _subject(snapshot, metric.table, metric.target_column)
    elif metric.aggregation == "sum":
        subject = _added(metric.table, metric.target_column)
    else:
        return None
    return (
        subject,
        metric.table,
        frozenset(_condition(metric.table, f) for f in metric.filters),
    )


def _added(table: str, column: str) -> str:
    """One column's values added up: what of a part and of its whole must be one."""
    return f"added:{table}.{column}"


def _plain(measure: Measure) -> bool:
    """A figure of a table's rows under its conditions alone."""
    return not any(
        (
            measure.window,
            measure.period_shift,
            measure.overall,
            measure.gap,
            measure.between,
            measure.expression,
            measure.ranked_by,
            measure.reading,
        )
    )


def _measure(
    snapshot: KnowledgeSnapshot, measure: Measure | None, dividing: bool = False
) -> _Counted | None:
    if (
        measure is None
        or measure.derive is not None
        or measure.labels is not None
        or (measure.divide_by and not dividing)
    ):
        return None
    if measure.metric:
        metric = next((m for m in snapshot.metrics if m.id == measure.metric), None)
        base = _metric(snapshot, metric, dividing)
    elif measure.aggregation == "count" and measure.table:
        if not _plain(measure):
            return None
        # Only identical row predicates can establish a shared population. Keep paths,
        # code sets and entry/holder readings in a count's predicate identity.
        conditions = {f.model_dump_json(exclude_defaults=True) for f in measure.filters}
        conditions.update(f"rows_in {r.model_dump_json()}" for r in measure.rows_in)
        return f"row-count:{measure.column or '*'}", measure.table, frozenset(conditions)
    elif measure.aggregation == "sum" and measure.table and measure.column:
        if not _plain(measure):
            return None
        base = (_added(measure.table, measure.column), measure.table, frozenset())
    elif measure.aggregation == "count_distinct" and measure.table and measure.column:
        base = (_subject(snapshot, measure.table, measure.column), measure.table, frozenset())
    else:
        base = None
    if base is None:
        return None
    return base[0], base[1], base[2] | _conditions(measure)


def _conditions(asked: Measure | QuerySpec | InnerQuery) -> frozenset[str]:
    """What a figure, or a whole question, holds its rows to, as written: a tree of
    conditions (cond.tree) is one condition of the rows counted."""
    own = {
        _condition(f.table, f) if isinstance(f, Condition) else f"tree {f.model_dump_json()}"
        for f in asked.filters
    }
    return frozenset(own | {f"rows_in {r.model_dump_json()}" for r in asked.rows_in})


def _asked_of_all(asked: QuerySpec | InnerQuery) -> frozenset[str]:
    """The question's own conditions, those every figure of it holds its rows to, in each
    form a figure's own are written in (_measure: a count of rows keeps the whole of one)."""
    return _conditions(asked) | {f.model_dump_json(exclude_defaults=True) for f in asked.filters}


def _within(
    snapshot: KnowledgeSnapshot,
    numerator: _Counted,
    denominator: _Counted,
    of_all: frozenset[str],
) -> bool:
    """Whether the numerator's subjects are some of the denominator's: the same subjects
    under every condition the denominator has and more; or, of another table's rows, those
    of the subjects the denominator counts (its table the concept's instances) that every
    condition of it holds of too: the tickets a gate let in, over the tickets sold, both
    of those paid for (2026-12-23: read as a number, 0.5 under "attendance percentage",
    and passed on by its review for no percentage). A condition of the whole question
    (`of_all`) is one of both, whichever writes it again (2026-12-24: the paid tickets of a
    metric of them, over the scans of a question asked of paid tickets only)."""
    if numerator[0] != denominator[0] or not denominator[2] <= numerator[2] | of_all:
        return False
    if numerator[1] == denominator[1]:
        return bool(numerator[2] - denominator[2])
    whole = any(
        f"concept:{c.name}" == denominator[0]
        and any(b.table == denominator[1] and b.identity for b in c.bindings)
        for c in snapshot.concepts
    )
    return whole


def _parts(
    snapshot: KnowledgeSnapshot, measure: Measure, measures: list[Measure]
) -> tuple[_Counted | None, _Counted | None] | None:
    if measure.derive is not None:
        if measure.derive.op != "ratio":
            return None
        other = measure.derive.other
        of = measures[measure.derive.of] if 0 <= measure.derive.of < len(measures) else None
        below = measures[other] if other is not None and 0 <= other < len(measures) else None
        return _measure(snapshot, of), _measure(snapshot, below)
    metric = next((m for m in snapshot.metrics if m.id == measure.metric), None)
    divided = measure.divide_by or (metric.divide_by if metric is not None else None)
    if not divided:
        return None
    over = next((m for m in snapshot.metrics if m.id == divided), None)
    return _measure(snapshot, measure, dividing=True), _metric(snapshot, over)


def _measure_at(spec: QuerySpec, columns: list[str], index: int) -> Measure | None:
    named = next((m for m in spec.measures if m.label == columns[index]), None)
    if named is not None:
        return named
    first = len(columns) - len(spec.measures)
    return spec.measures[index - first] if index >= first else None


def _taken(measure: Measure) -> int | None:
    """The place of the inner query's figure a figure takes as it is."""
    if measure.table != "over" or measure.derive is not None:
        return None
    named = _INNER.fullmatch(measure.column or "")
    return None if named is None else int(named[1])


def _named_fraction(
    snapshot: KnowledgeSnapshot,
    measure: Measure,
    asked: QuerySpec | InnerQuery,
    inner: InnerQuery | None,
) -> bool | None:
    """Whether a figure named a percentage is a fraction by what it divides, or by what the
    inner query's figure it is one of divides; None where nothing says (named_percentages)."""
    if not named_percent(measure.label):
        return False
    if inner is None or (at := _taken(measure)) is None:
        return fraction(snapshot, measure, asked.measures, inner)
    if measure.aggregation not in AMONG or at >= len(inner.measures):
        return False
    return fraction(snapshot, inner.measures[at], inner.measures)


def percentages_unsaid(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> frozenset[int]:
    """The places of the measures named a percentage that are one figure over another of which
    nothing says whether it is a fraction: shown as they stand, 0.473 or 47.3, and in the
    places the fraction would need (plan/decimals)."""
    told = (_named_fraction(snapshot, m, spec, spec.over) for m in spec.measures)
    return frozenset(i for i, fraction_ in enumerate(told) if fraction_ is None)


def _reading(
    snapshot: KnowledgeSnapshot,
    measure: Measure,
    asked: QuerySpec | InnerQuery,
    inner: InnerQuery | None,
    *,
    allow_points: bool = True,
) -> Reading:
    """How one figure reads, among the measures of the question `asked` its derive names,
    over `inner` when it takes an inner query's figure (module docstring)."""
    op = measure.derive.op if measure.derive is not None else None
    if op in OF_ONE:
        return "percent"
    if measure.derive is not None and op == "difference":
        # Only two independently known, unscaled percentages establish points.
        # A label or the magnitude of a returned value cannot establish either unit.
        # Stop at another difference, including a cycle in a stored spec.
        sides = (measure.derive.of, measure.derive.other)
        if allow_points and all(
            i is not None
            and 0 <= i < len(asked.measures)
            and _reading(snapshot, asked.measures[i], asked, inner, allow_points=False) == "percent"
            for i in sides
        ):
            return "percentage_points"
        return "number"
    if measure.derive is not None and op in _OF_ITS_VALUES:
        of = comes_to(asked.measures, measure.derive.of, through=_OF_ITS_VALUES)
        if not of:
            return "number"
        return _reading(snapshot, asked.measures[of[0]], asked, inner, allow_points=allow_points)
    if share_of_rows(measure, inner) or _named_fraction(snapshot, measure, asked, inner):
        return "percent"
    if inner is not None and (at := _taken(measure)) is not None:
        if measure.aggregation not in AMONG or at >= len(inner.measures):
            return "number"
        return _reading(snapshot, inner.measures[at], inner, None, allow_points=allow_points)
    parts = _parts(snapshot, measure, asked.measures)
    numerator, denominator = parts if parts is not None else (None, None)
    if numerator is None or denominator is None:
        return "number"
    share = _within(snapshot, numerator, denominator, _asked_of_all(asked))
    return "percent" if share else "number"


def spec_readings(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, columns: list[str]
) -> list[Reading]:
    """Each column's display unit, or the empty string for a non-measure."""
    found: list[Reading] = []
    for index in range(len(columns)):
        measure = _measure_at(spec, columns, index)
        if measure is None:
            found.append("")
            continue
        reading = _reading(snapshot, measure, spec, spec.over)
        if reading == "percentage_points" and (
            columns[index] != measure.label
            or columns.count(measure.label) != 1
            or sum(m.label == measure.label for m in spec.measures) != 1
            or any(dim.label == measure.label for dim in spec.dimensions)
        ):
            # Positional fallback is not enough to rescale a partial projection.
            reading = "number"
        found.append(reading)
    return found


def sql_readings(sql: str, width: int) -> list[Reading]:
    """Each column of an answer of SQL another path wrote: percent where the SQL divides
    a count by a count of the same rows it narrows (ratios.shares); "" otherwise (the
    SQL alone does not say what the rest are)."""
    from core.query.ratios import shares

    found = shares(sql) if sql.strip() else set()
    return ["percent" if i in found else "" for i in range(width)]


def percent_text(value: str | None) -> str | None:
    """A share's value as a percentage to read (0.3949 -> "39.49%"; 0.000123 ->
    "0.0123%"); the value as it is when it is no number."""
    if value is None:
        return None
    try:
        number = float(value)
    except ValueError:
        return value
    shown = number * 100
    if shown == 0:
        return "0%"
    text = f"{shown:.2f}".rstrip("0").rstrip(".") if abs(shown) >= 1 else f"{shown:.3g}"
    return f"{text}%"


def _points_text(value: str) -> str:
    """A gap of two fractions in percentage points, read as a percentage is: to two places, below
    one to three digits, or in the places it was asked in, which its rounding left it (six at
    most, Measure.decimals): -0.23333333333333328 -> "-23.33 pp", -0.2333 -> "-23.33 pp",
    -0.23333 -> "-23.333 pp". The value as it is when it is no number."""
    from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

    try:
        gap = Decimal(value)
    except InvalidOperation:
        return value
    if not gap.is_finite() or not -100 <= gap.adjusted() <= 100:
        return value
    with localcontext() as context:
        context.rounding = ROUND_HALF_UP
        points = gap.normalize().scaleb(2)
        held = max(0, -int(points.as_tuple().exponent))
        places = held if held <= 6 else 2 if abs(points) >= 1 else 2 - points.adjusted()
        text = f"{points:.{places}f}"
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return f"{'0' if points.is_zero() else text} pp"


def as_shown(
    rows: Sequence[Sequence[str | None]], readings: Sequence[str]
) -> list[list[str | None]]:
    """The rows as their reader sees them: a share's value as its percentage."""
    return [
        [
            display_text(value, reading)
            if value is not None and reading in ("percent", "percentage_points")
            else value
            for value, reading in zip(row, readings, strict=True)
        ]
        for row in rows
    ]


def display_text(value: str, reading: str) -> str:
    """Render a stored cell for a textual answer while leaving numeric data unchanged."""
    if reading == "percent":
        return percent_text(value) or value
    if reading == "percentage_points":
        return _points_text(value)
    if reading == "usd":
        from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

        try:
            amount = Decimal(value)
            if amount.is_finite() and amount.adjusted() < 100:
                with localcontext() as context:
                    context.rounding = ROUND_HALF_UP
                    magnitude = f"{amount.copy_abs():,.2f}"
                    sign = "-" if amount < 0 and magnitude != "0.00" else ""
                    return f"{sign}${magnitude}"
        except InvalidOperation, ValueError:
            pass
    return value
