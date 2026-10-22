"""The date columns a SQL holds to a period's days: those compared with a literal of the
period's first day, its last, or the day after it (a half-open end), each as the table it
is of and its name. A later path's SQL is checked by it against the column the QuerySpec
path stated the period on, and the answer says the column its SQL read (2026-10-22: an
Ontop answer held the detail's due date to the quarter its explanation said was the
header's order date). A column is told by its table, through the aliases and derived
tables the SQL reads it by: two tables' created_at are two columns (review 2c55ed332 F7).
"""

from datetime import date, timedelta

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, traverse_scope

_COMPARED = (exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.Between)


def _day(literal: exp.Literal) -> date | None:
    if not literal.is_string:
        return None
    try:
        return date.fromisoformat(literal.name[:10])
    except ValueError:
        return None


def _table_name(table: exp.Table) -> str:
    return ".".join(p for p in (table.catalog, table.db, table.name) if p).lower()


def _resolved(scope: Scope, column: exp.Column, depth: int = 0) -> set[tuple[str, str]]:
    """(table "database.table", column name) of `column` read in `scope`: followed
    through a derived table to the column it selects; ("", name) where not told."""
    name = column.name.lower()
    sources = scope.sources
    if column.table:
        source = sources.get(column.table)
    elif len(sources) == 1:
        source = next(iter(sources.values()))
    else:
        source = None
    if isinstance(source, exp.Table):
        return {(_table_name(source), name)}
    if isinstance(source, Scope) and depth < 8:
        inner = source.expression
        selects = inner.selects if isinstance(inner, exp.Select) else []
        for select in selects:
            if select.alias_or_name.lower() == name:
                found: set[tuple[str, str]] = set()
                for c in select.find_all(exp.Column):
                    found |= _resolved(source, c, depth + 1)
                return found or {("", name)}
    return {("", name)}


def period_columns(sql: str, start: date, end: date) -> set[tuple[str, str]]:
    """The columns `sql` compares with the period's days: (its table "database.table" in
    lower case, "" where the SQL does not tell it; its name in lower case)."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
        scopes = traverse_scope(tree)
    except sqlglot.errors.ParseError, sqlglot.errors.OptimizeError:
        return set()
    days = {start, end, end + timedelta(days=1)} if end < date.max else {start, end}
    found: set[tuple[str, str]] = set()
    for scope in scopes:
        for node in scope.find_all(*_COMPARED):
            literals = [_day(x) for x in node.find_all(exp.Literal)]
            if not any(d in days for d in literals if d is not None):
                continue
            for c in node.find_all(exp.Column):
                if c.name:
                    found |= _resolved(scope, c)
    return found
