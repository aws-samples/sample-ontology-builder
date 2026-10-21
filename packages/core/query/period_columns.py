"""The date columns a SQL holds to a period's days: those compared with a literal of the
period's first day, its last, or the day after it (a half-open end). A later path's SQL
is checked by it against the column the QuerySpec path stated the period on, and the
answer says the column its SQL read (2026-10-22: an Ontop answer held the detail's due
date to the quarter its explanation said was the header's order date)."""

from datetime import date, timedelta

import sqlglot
from sqlglot import exp

_COMPARED = (exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.Between)


def _day(literal: exp.Literal) -> date | None:
    if not literal.is_string:
        return None
    try:
        return date.fromisoformat(literal.name[:10])
    except ValueError:
        return None


def period_columns(sql: str, start: date, end: date) -> set[str]:
    """The names (lower case) of the columns `sql` compares with the period's days."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except sqlglot.errors.ParseError:
        return set()
    days = {start, end, end + timedelta(days=1)} if end < date.max else {start, end}
    found: set[str] = set()
    for node in tree.find_all(*_COMPARED):
        literals = [_day(x) for x in node.find_all(exp.Literal)]
        if not any(d in days for d in literals if d is not None):
            continue
        found.update(c.name.lower() for c in node.find_all(exp.Column) if c.name)
    return found
