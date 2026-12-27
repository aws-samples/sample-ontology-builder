"""The exact median as plan/median.py wrote it until 2026-12-11, kept as a test's oracle
only (test_median_forms): every value of a group in one array, sorted, the middles read at
their places. Its answers are the definition's (definition table agg.median), held to
Athena's by the probes median_sorted.* (conformance/trino.json); the plan counts the
values instead (plan/median.median_query), because over one day of the largest table this
did not end within the 240 s a query is given."""

from sqlglot import exp

from core.sqltree import cast, fragment

_HALVES_EXACTLY = "4.450147717014403E-308"
_HALF = "CAST('0.5' AS DECIMAL(1, 1))"


def sorted_median(x: exp.Expr, of: str = "") -> exp.Expr:
    """The median of x as one aggregate: the values sorted into an array and the middles
    read at count - floor(count / 2) and floor(count / 2) + 1, only where the count is above
    0 (element_at(array, 0) is an error in Trino); their mean as plan/median._mean takes it.
    A REAL is read as a DOUBLE; `of` is x's type."""
    if of.strip().upper() in ("REAL", "FLOAT"):
        x = cast(x, "DOUBLE")
    values = fragment("array_agg(:x ORDER BY :x) FILTER (WHERE :x IS NOT NULL)", x=x)
    held = fragment("count(:x)", x=x)
    half = fragment("CAST(floor(CAST(:n AS DOUBLE) / 2) AS BIGINT)", n=held)
    return fragment(
        f"CASE WHEN :n > 0 THEN CASE WHEN :lo >= {_HALVES_EXACTLY} OR :hi <= -{_HALVES_EXACTLY}"
        f" THEN :lo * {_HALF} + :hi * {_HALF} ELSE (:lo + :hi) * {_HALF} END END",
        n=held,
        lo=fragment("element_at(:v, :n - :h)", v=values, n=held, h=half),
        hi=fragment("element_at(:v, :h + 1)", v=values, h=half),
    )
