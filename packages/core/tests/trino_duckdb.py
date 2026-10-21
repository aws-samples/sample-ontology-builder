"""Our Trino SQL run on DuckDB as Trino runs it: the tests' and the oracle's executor.

sqlglot transpiles the dialect; it does not make the engines agree. Where they differ on
SQL our compilers write, the difference is closed here, by the DuckDB form that computes
what Trino does (each pinned by a recorded Athena answer: conformance/trino.json, held by
test_trino_conformance.py):

- MIN_BY/MAX_BY keep a NULL value at the smallest (largest) key: DuckDB's arg_min skips
  it, arg_min_null does not.
- DATE_DIFF in days, hours, minutes, seconds counts complete units (a day of timestamps
  too): DuckDB's date_diff counts the boundaries crossed, datesub complete units. Months
  and longer, date_diff answers as Trino does.
- An integer cast of a computed number rounds half away from zero: DuckDB's cast rounds
  half to even, its ROUND away from zero.
- SEQUENCE holds at most 10,000 entries on Trino (INVALID_FUNCTION_ARGUMENT past it);
  DuckDB's GENERATE_SERIES has no such bound: past it, the query fails here too.
- APPROX_PERCENTILE on the few values a test holds is the value at rank floor(p * n) of
  the sorted values (what Athena answers on them); DuckDB's approx_quantile interpolates.

Differences our SQL does not reach (integer division: every division has a DOUBLE
operand; a month SEQUENCE from a month's end: calendars start on a bucket's first day;
a sum, average or percentile of a date, a boolean or text, which Trino has none of and
DuckDB answers some of: the compiler refuses it, measure.not_number) are recorded in
the conformance set too, so that reaching one fails a test, not an answer.
"""

import sqlglot
from sqlglot import exp

SEQUENCE_MOST = 10_000  # Trino's (lower_calendar.SEQUENCE_MOST)
_COMPLETE_UNITS = {"DAY", "HOUR", "MINUTE", "SECOND"}
_COMPUTED = (exp.AggFunc, exp.Binary, exp.Case, exp.If, exp.Paren, exp.Neg)


def _rewrite(node: exp.Expression) -> exp.Expression:
    if isinstance(node, exp.ArgMin | exp.ArgMax):
        name = "ARG_MIN_NULL" if isinstance(node, exp.ArgMin) else "ARG_MAX_NULL"
        return exp.Anonymous(this=name, expressions=[node.this, node.expression])
    if isinstance(node, exp.DateDiff):
        unit = (node.text("unit") or "DAY").upper()
        if unit in _COMPLETE_UNITS:
            # DateDiff(this=end, expression=start): datesub(part, start, end).
            return exp.Anonymous(
                this="DATESUB",
                expressions=[exp.Literal.string(unit.lower()), node.expression, node.this],
            )
    integer = (exp.DataType.Type.BIGINT, exp.DataType.Type.INT)
    if (
        isinstance(node, exp.Cast)
        and node.to.this in integer
        and isinstance(node.this, _COMPUTED)
        and not isinstance(node.this, exp.Count)
    ):
        return exp.Cast(this=exp.Round(this=node.this), to=node.to)
    if isinstance(node, exp.GenerateSeries):
        series = node.sql("duckdb")
        return sqlglot.parse_one(
            f"CASE WHEN len({series}) > {SEQUENCE_MOST} THEN error('result of sequence "
            f"function must not have more than {SEQUENCE_MOST} entries') ELSE {series} END",
            read="duckdb",
        )
    if isinstance(node, exp.ApproxQuantile):
        value, quantile = node.this.sql("duckdb"), node.args["quantile"].sql("duckdb")
        # The value at 0-based rank floor(p * n), never past the last.
        kept = f"LIST({value} ORDER BY {value}) FILTER (WHERE {value} IS NOT NULL)"
        count = f"COUNT({value})"
        rank = f"LEAST(CAST(FLOOR({quantile} * {count}) AS BIGINT), {count} - 1) + 1"
        return sqlglot.parse_one(f"LIST_EXTRACT({kept}, {rank})", read="duckdb")
    return node


def to_duckdb(sql: str) -> str:
    """`sql` (Trino) as DuckDB runs it the way Trino would. Each node is rewritten after
    the nodes under it, so a rewrite that wraps a node's children (a cast's rounding) keeps
    their own (a percentile in it): one translation of a construct, whatever surrounds it."""
    tree = sqlglot.parse_one(sql, read="trino")
    # Reversed depth-first order: every node after all of its descendants.
    for node in reversed(list(tree.walk(bfs=False))):
        rewritten = _rewrite(node)
        if rewritten is node:
            continue
        if node is tree:
            tree = rewritten
        else:
            node.replace(rewritten)
    return tree.sql("duckdb")
