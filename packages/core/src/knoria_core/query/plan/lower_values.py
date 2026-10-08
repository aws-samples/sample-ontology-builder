"""Values and days as SQL (part of lower, COMPILER-DESIGN.md §2.6): a literal of a
column's type, a date or time column as a DATE or a TIMESTAMP however its form writes days,
the rows of a period, a time bucket, and a predicate as §2.3 reads it: the complements
(`!=`, `not in`, `not like`) keep NULL rows.
"""

from datetime import date

from sqlglot import exp

from knoria_core.query.plan.bound import BoundColumn, BoundPredicate
from knoria_core.query.plan.errors import PlanBug, Unsupported
from knoria_core.sqltree import cast, compact_day, fragment, iso_day, number, string, text_day

_NUMERIC = ("tinyint", "smallint", "int", "integer", "bigint", "float", "real", "double", "decimal")

_POSITIVE = {"!=": "=", "not in": "in", "not like": "like"}


def typed(kind: str, value: str) -> exp.Expr:
    """`value` as a literal of the column's type (resolve checked that it is one)."""
    kind = kind.lower()
    if kind.startswith(_NUMERIC):
        return number(value.strip())
    if kind.startswith("boolean"):
        return exp.Boolean(this=value.lower() == "true")
    if kind.startswith("date"):
        return cast(string(value), "DATE")
    if kind.startswith("timestamp"):
        return cast(string(value), "TIMESTAMP")
    return string(value)


def as_day(column: BoundColumn, ref: exp.Expr) -> exp.Expr:
    """A date or time column as a DATE, however its form writes days."""
    kind = column.type.lower()
    if kind.startswith("date"):
        return ref.copy()
    if kind.startswith("timestamp"):
        return cast(ref, "DATE")
    if column.form in ("iso_date", "iso_time"):
        return iso_day(ref)
    if column.form in ("compact_date", "compact_time"):
        return compact_day(ref)
    if column.form == "iso_or_compact":
        return text_day(ref)
    raise PlanBug("bug.date_form", column=column.name, use="day")


def in_period(column: BoundColumn, ref: exp.Expr, start: date, end: date) -> exp.Expr:
    """The rows whose day falls in [start, end]; a text date is compared as it writes days,
    so that a period on a dated partition prunes it."""
    kind = column.type.lower()
    if kind.startswith("date"):
        return exp.Between(
            this=ref, low=cast(string(str(start)), "DATE"), high=cast(string(str(end)), "DATE")
        )
    if kind.startswith("timestamp"):
        return fragment(
            ":r >= CAST(:s AS TIMESTAMP) AND :r < CAST(:e AS TIMESTAMP) + INTERVAL '1' DAY",
            r=ref,
            s=string(f"{start} 00:00:00"),
            e=string(f"{end} 00:00:00"),
        )
    if column.form == "iso_date":
        return exp.Between(this=ref, low=string(str(start)), high=string(str(end)))
    if column.form == "compact_date":
        return exp.Between(
            this=ref, low=string(start.strftime("%Y%m%d")), high=string(end.strftime("%Y%m%d"))
        )
    return exp.Between(
        this=as_day(column, ref),
        low=cast(string(str(start)), "DATE"),
        high=cast(string(str(end)), "DATE"),
    )


def bucket(grain: str, day: exp.Expr) -> exp.Expr:
    return fragment("date_trunc(:g, :d)", g=string(grain), d=day)


def compare(p: BoundPredicate, ref: exp.Expr) -> exp.Expr:
    """§2.3: `=`, `in`, `like` and comparisons as SQL (a NULL row is out); their
    complements keep the NULL rows; is null as is."""
    if p.op == "is null":
        return exp.Is(this=ref.copy(), expression=exp.Null())
    if p.op == "is not null":
        return exp.not_(exp.Is(this=ref.copy(), expression=exp.Null()))
    if p.op in _POSITIVE:
        positive = compare(BoundPredicate(p.column, _POSITIVE[p.op], p.values), ref)
        return exp.paren(
            exp.or_(exp.Is(this=ref.copy(), expression=exp.Null()), exp.not_(exp.paren(positive)))
        )
    kind = p.column.type
    if p.op == "between":
        low, high = (typed(kind, v) for v in p.values)
        return exp.Between(this=ref.copy(), low=low, high=high)
    if p.op == "like":
        return exp.Like(this=cast(ref, "VARCHAR"), expression=string(p.values[0]))
    if p.op == "in" or (p.op == "=" and len(p.values) > 1):
        return exp.In(this=ref.copy(), expressions=[typed(kind, v) for v in p.values])
    ops = {"=": exp.EQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    return ops[p.op](this=ref.copy(), expression=typed(kind, p.values[0]))


_UNIT_SECONDS = {"day": 86400, "hour": 3600, "minute": 60}


def _moment(column: BoundColumn, ref: exp.Expr) -> exp.Expr:
    """A date or time column as a TIMESTAMP (a day at its midnight)."""
    kind = column.type.lower()
    if kind.startswith("timestamp"):
        return ref.copy()
    if column.form in ("iso_time", "compact_time"):
        raise Unsupported("plan.unplanned", field="time.text_form")
    return cast(as_day(column, ref), "TIMESTAMP")


def _day_literal(day: date) -> exp.Expr:
    return cast(string(str(day)), "DATE")
