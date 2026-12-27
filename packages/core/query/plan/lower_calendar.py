"""Calendars (part of lower): every bucket of a grain laid for each group with the rows'
figures aligned on it (D9), the groups only a lookback's buckets hold (LOOKBACK_ONLY), the
buckets a snapshot was taken in, and whether the data covers a bucket (§2.3).
"""

from datetime import date
from typing import Any

from sqlglot import exp

from core.query.plan.date_parts import on_day
from core.query.plan.lower_relations import (
    HAD,
    LOOKBACK_ONLY,
    ROWS_FIRST,
    _extended,
    _Lowering,
    _named,
    _over,
    _Rel,
    _where,
)
from core.query.plan.lower_rows import on_own_rows
from core.query.plan.lower_values import _day_literal, as_day, bucket, in_period
from core.query.plan.nodes import Coverage, SpineFigure, TimeSpine
from core.query.plan.periods import bucket_start, shifted_bucket
from core.query.snapshot_taken import held_days, taken_counts, taken_flag
from core.sqltree import aliased, all_of, any_of, cast, fragment, number, string, subquery
from core.sqltree import column as col
from core.sqltree import table as table_ref

_STEPS = {
    "day": "INTERVAL '1' DAY",
    "week": "INTERVAL '7' DAY",
    "month": "INTERVAL '1' MONTH",
    "year": "INTERVAL '1' YEAR",
}


# The most entries one Trino sequence() holds: past it the query fails
# (INVALID_FUNCTION_ARGUMENT: result of sequence function must not have more than 10000
# entries), as on definition pairs of tables whose rows' dates span decades.
SEQUENCE_MOST = 10_000
# The most runs written out between days known when compiled; past it they are counted by
# the query as between days the rows say (a calendar of centuries of days).
RUNS_WRITTEN = 50


def _sequence(spine: TimeSpine, low: exp.Expr, high: exp.Expr) -> exp.Expr:
    """Every bucket of the grain from `low` to `high`, however many: in runs of at most
    SEQUENCE_MOST, one after another. Between two days known when compiled, one sequence
    while it fits, else the runs written out; between two the rows say, the runs counted
    by the query (a sequence of runs, each its own sequence, flattened)."""
    step = _STEPS[spine.grain]
    lo, hi = _known_day(low), _known_day(high)
    starts = [lo] if lo is not None and hi is not None else []
    while starts and len(starts) <= RUNS_WRITTEN:
        # None past the last day a date holds: a calendar ending on a 9999-12-31 sentinel
        # starts no run after it (held at date.max, the run after never passed it and the
        # loop never ended).
        after = _shifted(starts[-1], spine.grain, SEQUENCE_MOST)
        if after is None or hi is None or after > hi:
            break
        starts.append(after)
    if starts and len(starts) <= RUNS_WRITTEN:
        assert hi is not None
        runs = [
            fragment(
                f"sequence(:lo, :hi, {step})",
                lo=_day_literal(a),
                hi=_day_literal(min(hi, _after(a, spine.grain, SEQUENCE_MOST - 1))),
            )
            for a in starts
        ]
        return runs[0] if len(runs) == 1 else exp.Anonymous(this="concat", expressions=runs)
    unit = string("day" if spine.grain == "week" else spine.grain)
    span = number(SEQUENCE_MOST * 7 if spine.grain == "week" else SEQUENCE_MOST)
    return fragment(
        "flatten(transform("
        "sequence(0, CAST(floor(date_diff(:u, :lo, :hi) / CAST(:n AS DOUBLE)) AS BIGINT)), "
        f"k -> sequence(date_add(:u, k * :n, :lo), "
        f"least(:hi, date_add(:u, k * :n + :n - :w, :lo)), {step})))",
        u=unit,
        lo=low,
        hi=high,
        n=span,
        w=number(7 if spine.grain == "week" else 1),
    )


def _after(day: date, grain: str, n: int) -> date:
    """The bucket `n` after `day`'s, held at the last day a date holds."""
    return _shifted(day, grain, n) or date.max


def _shifted(day: date, grain: str, n: int) -> date | None:
    """The bucket `n` after `day`'s; None past the last day a date holds."""
    try:
        return shifted_bucket(day, grain, n)
    except OverflowError, ValueError:
        return None


def _known_day(node: exp.Expr) -> date | None:
    """The day a DATE literal (_day_literal) names; None for anything else."""
    if isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal) and node.this.is_string:
        try:
            return date.fromisoformat(node.this.name)
        except ValueError:
            return None
    return None


def _calendar(ctx: _Lowering, spine: TimeSpine) -> exp.Query:
    """Every bucket of the grain from the first to the last: one row `d` (a DATE) each."""
    assert spine.start is not None and spine.end is not None
    unnested = ctx.names("u")
    days = fragment(
        f"SELECT {unnested}.d FROM UNNEST(:s) AS {unnested}(d)",
        s=_sequence(spine, _day_literal(spine.start), _day_literal(spine.end)),
    )
    assert isinstance(days, exp.Select)
    laid = _laid(spine, col(unnested, "d"))
    return days if laid is None else days.where(laid)


def _laid(spine: TimeSpine, day: exp.Expr) -> exp.Expr | None:
    """A bucket of the calendar in none of its runs left off (TimeSpine.off), a day that holds
    what its days are asked (TimeSpine.days); None: every one is laid."""
    return all_of(
        [
            *(
                exp.not_(exp.Between(this=day.copy(), low=_day_literal(a), high=_day_literal(b)))
                for a, b in spine.off
            ),
            *(on_day(c, cast(day, "DATE")) for c in spine.days),
        ]
    )


def _rows_on_calendar(ctx: _Lowering, spine: TimeSpine, rows: _Rel) -> _Rel:
    """A calendar of one group: every bucket, its row of the figures joined. A row outside
    the calendar (a bucket past the cover the calendar is bounded by: a date other than
    the one the cover is of, oracle seed 1359) or of no date keeps its own bucket: the
    calendar adds buckets, it never takes a row away (D9)."""
    periods, r = ctx.names("c"), ctx.names("r")
    axis = spine.axis
    own = cast(col(r, axis), "DATE")
    on = exp.EQ(this=own.copy(), expression=col(periods, "d"))
    source = (
        exp.Select()
        .from_(subquery(_calendar(ctx, spine), periods))
        .join(subquery(rows.query, r), on=on, join_type="FULL OUTER")
    )
    # No row: a bucket of the calendar the rows do not hold.
    none = exp.and_(
        exp.not_(exp.Is(this=col(periods, "d"), expression=exp.Null())),
        exp.Is(this=col(r, axis), expression=exp.Null()),
    )
    had = exp.Case(ifs=[exp.If(this=none, true=number(0))], default=number(1))
    items = [
        aliased(exp.Coalesce(this=col(periods, "d"), expressions=[own.copy()]), c)
        if c == axis
        else aliased(col(r, c), c)
        for c in rows.columns
    ]
    query = source.select(*items, aliased(had, HAD))
    return _Rel(query, (*rows.columns, HAD))


def _asked(ctx: _Lowering, spine: TimeSpine, below: _Rel) -> _Rel:
    """Over a lookback, the groups the question's buckets hold (`asked`), and the first
    three the buckets read back alone hold, by name, and how many those are
    (LOOKBACK_ONLY): what the answer leaves out, said beside it. Windows over the rows,
    no second reading of them."""
    assert spine.question_start is not None
    groups = list(spine.groups)
    by = _named(groups)
    start = _day_literal(spine.question_start)
    asked = exp.Window(
        this=fragment(
            "max(CASE WHEN :t IS NULL OR CAST(:t AS DATE) >= :s THEN 1 ELSE 0 END)",
            t=col(None, spine.axis),
            s=start,
        ),
        partition_by=by,
    )
    flagged = _extended(ctx, below, [("asked", asked)])
    shown = [f"{d}_name" if f"{d}_name" in groups else d for d in groups if not d.endswith("_name")]
    labels: list[exp.Expr] = [
        exp.Coalesce(this=cast(col(None, d), "VARCHAR"), expressions=[string("NULL")])
        for d in shown
    ]
    label = labels[0] if len(labels) == 1 else exp.ConcatWs(expressions=[string(" / "), *labels])
    rank = exp.Window(
        this=exp.Anonymous(this="dense_rank", expressions=[]),
        partition_by=[col(None, "asked")],
        order=exp.Order(
            expressions=[exp.Ordered(this=label.copy()), *(exp.Ordered(this=g) for g in by)]
        ),
    )
    ranked = _extended(ctx, flagged, [("g", label), ("rk", rank)])
    *first, many = LOOKBACK_ONLY
    named = [
        (
            c,
            exp.Window(
                this=fragment("max(CASE WHEN asked = 0 AND rk = :n THEN g END)", n=number(n + 1))
            ),
        )
        for n, c in enumerate(first)
    ]
    counted = exp.Coalesce(
        this=exp.Window(this=fragment("max(CASE WHEN asked = 0 THEN rk END)")),
        expressions=[number(0)],
    )
    said = _extended(ctx, ranked, [*named, (many, counted)])
    kept = _where(ctx, said, exp.EQ(this=col(None, "asked"), expression=number(1)))
    columns = tuple(c for c in kept.columns if c not in ("asked", "g", "rk"))
    _, source = _over(ctx, kept)
    return _Rel(exp.Select(expressions=_named(columns)).from_(source), columns)


def _exploded(ctx: _Lowering, spine: TimeSpine, rows: _Rel) -> tuple[_Rel, tuple[str, ...]]:
    """Every bucket for every group of the rows, read in one pass over them: each group's
    first row carries the calendar, every row its own bucket, and the rows are grouped
    back by group and bucket (a row of no date stays one, off the calendar)."""
    axis = spine.axis
    below = rows
    carried: tuple[str, ...] = ()
    if spine.question_start is not None and spine.groups:
        below = _asked(ctx, spine, rows)
        carried = LOOKBACK_ONLY
    r, unnested = ctx.names("r"), ctx.names("x")
    if spine.start is not None and spine.end is not None:
        low, high = _day_literal(spine.start), _day_literal(spine.end)
    else:
        # No period: from the rows' first bucket to their last.
        whole: list[tuple[str, exp.Expr]] = [
            ("lo", exp.Window(this=fragment("min(CAST(:d AS DATE))", d=col(None, axis)))),
            ("hi", exp.Window(this=fragment("max(CAST(:d AS DATE))", d=col(None, axis)))),
        ]
        below = _extended(ctx, below, whole)
        low, high = col(r, "lo"), col(r, "hi")
        if spine.back_from_rows:
            # The buckets before the rows' first, which a window reads back (cut by Trim).
            low = fragment(
                "date_add(:g, :n, :d)",
                g=string(spine.grain),
                n=number(-spine.back_from_rows),
                d=low,
            )
    first = exp.Window(
        this=exp.RowNumber(),
        partition_by=_named(spine.groups),
        order=exp.Order(expressions=[exp.Ordered(this=col(None, axis))]),
    )
    numbered = _extended(ctx, below, [("rn", first)])
    own = exp.Array(expressions=[col(r, axis)])
    # With no period, a group of rows of no date has no calendar (no first bucket).
    first_row: exp.Expr = exp.EQ(this=col(r, "rn"), expression=number(1))
    if spine.start is None:
        first_row = exp.and_(first_row, exp.not_(exp.Is(this=low.copy(), expression=exp.Null())))
    calendar = fragment(
        "CASE WHEN :first THEN concat(:s, :own) ELSE :own END",
        first=first_row,
        s=_sequence(spine, low, high),
        own=own,
    )
    day = col(unnested, "d")
    matched = exp.NullSafeEQ(this=day.copy(), expression=col(r, axis))
    figures = [c for c in rows.columns if c != axis and c not in spine.groups]
    items: list[exp.Expr] = [
        aliased(cast(day, "DATE"), axis),
        *(aliased(col(r, g), g) for g in spine.groups),
        *(
            aliased(exp.Max(this=exp.Case(ifs=[exp.If(this=matched.copy(), true=col(r, f))])), f)
            for f in figures
        ),
        aliased(
            exp.Max(
                this=exp.Case(ifs=[exp.If(this=matched.copy(), true=number(1))], default=number(0))
            ),
            HAD,
        ),
        *(aliased(exp.Max(this=col(r, c)), c) for c in carried),
    ]
    first_bucket: tuple[str, ...] = ()
    if spine.start is None and spine.back_from_rows:
        items.append(aliased(exp.Max(this=col(r, "lo")), ROWS_FIRST))
        first_bucket = (ROWS_FIRST,)
    unnest = fragment(f"SELECT 1 FROM UNNEST(:a) AS {unnested}(d)", a=calendar).args["from_"].this
    query = (
        exp.Select(expressions=items)
        .from_(subquery(numbered.query, r))
        .join(unnest, join_type="CROSS")
        .group_by(*(number(p) for p in range(1, len(spine.groups) + 2)))
    )
    if (laid := _laid(spine, day)) is not None:
        # A row of no date keeps its own, off the calendar.
        no_day = exp.Is(this=day.copy(), expression=exp.Null())
        query = query.where(exp.or_(no_day, laid))
    columns = (axis, *spine.groups, *figures, HAD, *carried, *first_bucket)
    return _Rel(query, columns), (*carried, *first_bucket)


def _taken(ctx: _Lowering, grain: str, coverage: Coverage) -> exp.Query:
    """The buckets a snapshot was taken in (its days), within the days read, on one its conditions
    on the parts of the day keep (Coverage.kept)."""
    day = coverage.taken
    assert day is not None
    table = day.table
    ctx.reads.add(table.id)
    ref = col(None, day.name)
    bucketed = cast(bucket(grain, as_day(day, ref)), "DATE")
    taken = (
        exp.select(aliased(bucketed, "d")).distinct().from_(table_ref(table.database, table.name))
    )
    ranges = [in_period(day, ref, start, end) for start, end in coverage.days]
    if ranges:
        taken = taken.where(any_of(ranges) if len(ranges) > 1 else ranges[0])
    return taken.where(*on_own_rows(ctx.names, coverage.kept)) if coverage.kept else taken


def _taken_counts(
    spine: TimeSpine, a: str, aliases: list[str], names: tuple[str, ...]
) -> list[exp.Expr]:
    """Over every bucket read (those read back too) of each group, for each snapshot: of
    the buckets within its data, how many it was taken in, how many there are, the first
    and the last (snapshot_taken). A row of no date is no bucket."""
    whole: dict[str, Any] = {"partition_by": [col(a, g) for g in spine.groups]}
    day = col(a, spine.axis)
    counts: list[exp.Expr] = []
    for table, k in zip(spine.taken, aliases, strict=True):
        first, last = held_days(table.knowledge)
        flag: exp.Expr = taken_flag(
            day,
            col(k, "d"),
            bucket_start(first, spine.grain) if first else None,
            bucket_start(last, spine.grain) if last else None,
        )
        flag = exp.Case(
            ifs=[exp.If(this=exp.Is(this=day.copy(), expression=exp.Null()), true=exp.Null())],
            default=flag,
        )
        counts += [exp.Window(this=c, **whole) for c in taken_counts(flag, day)]
    return [aliased(c, n) for c, n in zip(counts, names, strict=True)]


def _covered_from(
    spine: TimeSpine, f: SpineFigure, bucket_day: exp.Expr, taken: dict[str, str], a: str
) -> exp.Expr | None:
    """`_covered` on the calendar; a figure whose data's first day is not known does not
    cover the buckets laid before the rows (back_from_rows): before them is not known."""
    covered = _covered(f, bucket_day, taken, spine.grain)
    if not spine.back_from_rows or f.coverage.since is not None or f.coverage.taken is not None:
        return covered
    from_rows = exp.GTE(this=bucket_day.copy(), expression=col(a, ROWS_FIRST))
    return from_rows if covered is None else exp.and_(covered, from_rows)


def _covered(
    f: SpineFigure | Coverage, bucket_day: exp.Expr, taken: dict[str, str], grain: str
) -> exp.Expr | None:
    """Whether the data covers the bucket (None: every bucket)."""
    coverage = f.coverage if isinstance(f, SpineFigure) else f
    if coverage.taken is not None:
        alias = taken[coverage.taken.table.id]
        return exp.not_(exp.Is(this=col(alias, "d"), expression=exp.Null()))
    kept: list[exp.Expr] = []
    if coverage.until is not None:
        kept.append(exp.LTE(this=bucket_day.copy(), expression=_day_literal(coverage.until)))
    if coverage.since is not None:
        first = bucket_start(coverage.since, grain)
        kept.append(exp.GTE(this=bucket_day.copy(), expression=_day_literal(first)))
    return all_of(kept)
