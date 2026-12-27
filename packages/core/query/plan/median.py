"""Definition table agg.median, its SQL and the type it is answered in: a plan's figures and
a metric's (knowledge/sql.metric_query) are this one median, exact, never estimated.

Trino has no exact median, so the values are counted (median_query): each value once with
how many rows hold it, the running count in the values' order, and the two middles read
where the running count first reaches n - floor(n / 2) and floor(n / 2) + 1. A group holds
its values apart, never every row's value: one array of a group's values sorted
(array_agg(x ORDER BY x), read with element_at, this module's SQL until 2026-12-11) did not
end within the 240 s a query is given (core/analysis/athena.py QUERY_TIMEOUT_S) over one
day of about 10^9 rows of a BIGINT count, which counted took 6.4 s; by 35 groups 34.7 s
against 18.5 s, their medians alike; over 10^8 rows of 10^6 values apart 159-199 s against
12.3 s, and of 10^8 values apart, counted, 85.8 s (Athena, 2026-12-11, read-only).
"""

import re
from collections.abc import Callable, Mapping, Sequence

from sqlglot import exp

from core.sqltree import aliased, cast, column, fragment, number, subquery

# 2^-1021, twice the smallest normal double: a double this far from 0 or farther halves
# exactly; nearer, its half is subnormal and can lose its last bit. Of whole numbers and
# DECIMALs, 0 alone is nearer.
_HALVES_EXACTLY = "4.450147717014403E-308"
# A literal with a point is a DOUBLE in Athena (tests/conformance/trino.json): a DECIMAL
# half keeps whole numbers and DECIMALs exact, and is 0.5 itself to a DOUBLE.
_HALF = "CAST('0.5' AS DECIMAL(1, 1))"
# The median's column in median_query, beside its keys (a plan's keys are d0, d0_kind…).
MEDIAN = "median"
# How many of a group's values come before its upper middle value (floor(n / 2)).
_BELOW = "CAST(floor(CAST(:n AS DOUBLE) / 2) AS BIGINT)"


def median_query(
    rows: exp.Select,
    x: exp.Expr,
    names: Callable[[str], str],
    of: str = "",
    keys: Sequence[tuple[str, exp.Expr]] = (),
    name: str = MEDIAN,
) -> exp.Select:
    """Definition table agg.median of x over the rows `rows` reads (a SELECT of no outputs:
    its FROM, JOINs and WHERE), in each group of `keys` (a name and its value each), as a
    query of the keys and the median (`name`): the middle of the values held, a row of no
    value left out and equal values each counted; of an even count the mean of the two
    middle values. A group of no value has no row; with no keys the one row is NULL. Its
    subqueries are named by `names` (the query's own: no two relations of one scope chain
    alike, a median over another's rows too).

    Each value once, with how many rows hold it (c); the rows up to it in the values' order
    (upto) and those of its group (n); the two middles lo <= hi the smallest values whose
    rows up to them reach n - floor(n / 2) and floor(n / 2) + 1 (one value of an odd
    count). Their mean is taken so that no step overflows and a DOUBLE is rounded once
    (_mean). A REAL is read as a DOUBLE; `of` is x's type, as the knowledge or the plan
    writes it."""
    if of.strip().upper() in ("REAL", "FLOAT"):
        x = cast(x, "DOUBLE")

    def by() -> list[exp.Expr]:
        return [column(None, k) for k, _ in keys]

    counted = (
        rows.select(
            *(aliased(value, k) for k, value in keys),
            aliased(x, "x"),
            aliased(fragment("count(*)"), "c"),
        )
        .where(exp.not_(exp.Is(this=x.copy(), expression=exp.Null())))
        .group_by(*(number(place) for place in range(1, len(keys) + 2)))
    )
    upto = exp.Window(
        this=fragment("sum(:c)", c=column(None, "c")),
        partition_by=by(),
        order=exp.Order(expressions=[exp.Ordered(this=column(None, "x"))]),
        spec=exp.WindowSpec(
            kind="ROWS", start="UNBOUNDED", start_side="PRECEDING", end="CURRENT ROW"
        ),
    )
    held = exp.Window(this=fragment("sum(:c)", c=column(None, "c")), partition_by=by())
    running = exp.select(*by(), column(None, "x"), aliased(upto, "upto"), aliased(held, "n")).from_(
        subquery(counted, names("v"))
    )
    places = {"x": column(None, "x"), "u": column(None, "upto"), "n": column(None, "n")}
    middles = exp.select(
        *by(),
        aliased(fragment(f"min(:x) FILTER (WHERE :u >= :n - {_BELOW})", **places), "lo"),
        aliased(fragment(f"min(:x) FILTER (WHERE :u >= {_BELOW} + 1)", **places), "hi"),
    ).from_(subquery(running, names("s")))
    if keys:
        middles = middles.group_by(*by())
    middle = _mean(column(None, "lo"), column(None, "hi"))
    return exp.select(*by(), aliased(middle, name)).from_(subquery(middles, names("m")))


def met(
    parts: Sequence[tuple[exp.Select, Mapping[str, str]]],
    keys: Sequence[str],
    figures: Sequence[str],
    names: Callable[[str], str],
) -> tuple[exp.Expr, dict[str, exp.Expr]]:
    """Definition table agg.median: the medians and the other figures of one aggregation
    met by its groups' keys, as GROUP BY meets them. `parts` are queries of the keys and of
    some figures each (a figure's column there by its name in the part's mapping): the
    aggregation's, one row a group, and each median's (median_query), one row a group of a
    value. Their rows one after another (UNION ALL), each figure a column of its own, NULL
    in the rows of a part without it; the FROM to group by the keys, and each key's value
    there and each figure's, arbitrary(...), the one value a group holds (NULL of none).

    A group of no value of a median, or of none its own conditions keep, is the
    aggregation's row alone, its median NULL; a NULL key meets its own (as IS NOT DISTINCT
    FROM would, and a join's equalities would not); of no keys, one row. Met so rather than
    joined: a join's equalities meet no NULL key, and a join on IS NOT DISTINCT FROM alone
    Trino would not hash, as we read its planner (not measured), but compare every pair of
    groups; grouping hashes each key, a NULL one too."""
    merged: exp.Query | None = None
    for query, held in parts:
        alias = names("y")
        branch = exp.Select(
            expressions=[
                *(aliased(column(alias, k), k) for k in keys),
                *(aliased(column(alias, held[f]) if f in held else exp.Null(), f) for f in figures),
            ]
        ).from_(subquery(query, alias))
        merged = branch if merged is None else exp.union(merged, branch, distinct=False)
    assert merged is not None
    alias = names("u")
    values: dict[str, exp.Expr] = {k: column(alias, k) for k in keys}
    values |= {f: fragment("arbitrary(:v)", v=column(alias, f)) for f in figures}
    return subquery(merged, alias), values


def _mean(lo: exp.Expr, hi: exp.Expr) -> exp.Expr:
    """The mean of the two middles lo <= hi, so that no step overflows and a DOUBLE is
    rounded once: both of one sign and 2^-1021 from 0 or farther, each is halved and the
    halves added (each half exact); else, of signs apart or one of them nearer 0, the two
    are added and the sum halved (it cannot overflow, and two doubles that near 0 add
    exactly). So whole numbers and DECIMALs are exact, of one decimal place more
    (median_type: a DECIMAL(38, s) past its range fails in the engine, never rounded), a
    DOUBLE is the double nearest the mean (as C++'s std::midpoint), and of an odd count,
    or two middles alike, it is the value itself, at every boundary; of no value (lo and
    hi NULL), NULL."""
    return fragment(
        f"CASE WHEN :lo >= {_HALVES_EXACTLY} OR :hi <= -{_HALVES_EXACTLY}"
        f" THEN :lo * {_HALF} + :hi * {_HALF} ELSE (:lo + :hi) * {_HALF} END",
        lo=lo,
        hi=hi,
    )


_WHOLE_NUMBERS = frozenset({"TINYINT", "SMALLINT", "INT", "INTEGER", "BIGINT"})


def median_type(of: str) -> str | None:
    """Definition table agg.median: the type a median of values of type `of` is answered
    in. Of whole numbers or DECIMALs, a DECIMAL of one decimal place more (the mean of two
    middle values has at most one), of the widest precision, as a sum's: every median of
    whole numbers and of DECIMALs of up to 37 digits, of a DECIMAL(38, s) each one below
    10^(37 - s) (at or past it the engine's Decimal overflow fails the query: only the
    values tell); None of a DECIMAL of 38 decimal places, whose mean of two can need a
    39th that no DECIMAL has (refused: median.scale). Of a DOUBLE or a REAL, a DOUBLE."""
    kind = of.strip().upper()
    scaled = re.fullmatch(r"DECIMAL\s*\(\s*\d+\s*,\s*(\d+)\s*\)", kind)
    if scaled:
        places = int(scaled[1]) + 1
        return f"DECIMAL(38,{places})" if places <= 38 else None
    if kind in _WHOLE_NUMBERS or re.fullmatch(r"DECIMAL(?:\s*\(\s*\d+\s*\))?", kind):
        return "DECIMAL(38,1)"
    if kind in ("REAL", "FLOAT"):
        return "DOUBLE"
    return kind
