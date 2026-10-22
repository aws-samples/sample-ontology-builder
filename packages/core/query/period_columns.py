"""The date columns a SQL holds to a period's days: those compared with a literal of the
period's first day, its last, or the day after it (a half-open end), each as the table it
is of and its name. A later path's SQL is checked by it against the column the QuerySpec
path stated the period on, and the answer says the column its SQL read (2026-10-22: an
Ontop answer held the detail's due date to the quarter its explanation said was the
header's order date). A column is told by its table, through the aliases and derived
tables the SQL reads it by: two tables' created_at are two columns (review 2c55ed332 F7).
"""

from collections.abc import Collection, Mapping
from datetime import date, timedelta

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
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


def _branches(scope: Scope) -> list[tuple[Scope, list[exp.Expr]]]:
    """Each SELECT a scope's rows come of, with its select list: one, or every branch of
    a UNION (its columns by position)."""
    if isinstance(scope.expression, exp.SetOperation):
        return [b for inner in scope.set_operation_scopes for b in _branches(inner)]
    inner = scope.expression
    return [(scope, list(inner.selects))] if isinstance(inner, exp.Select) else []


def _resolved(scope: Scope, column: exp.Column, depth: int = 0) -> set[tuple[str, str]]:
    """(table "database.table", column name) of `column` read in `scope`: followed
    through a derived table (or a UNION, every branch's) to the columns it selects;
    ("", name) where not told."""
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
        branches = _branches(source)
        # A UNION's columns are named by its first branch and read by position in each.
        named = [s.alias_or_name.lower() for s in branches[0][1]] if branches else []
        if name in named:
            at = named.index(name)
            found: set[tuple[str, str]] = set()
            for branch, selects in branches:
                if at >= len(selects):
                    return {("", name)}
                columns = list(selects[at].find_all(exp.Column))
                if not columns:
                    found.add(("", name))
                for c in columns:
                    found |= _resolved(branch, c, depth + 1)
            return found
    return {("", name)}


def _qualified(tree: exp.Expr, tables: Mapping[str, Mapping[str, Collection[str]]]) -> exp.Expr:
    """`tree` with its stars expanded and its columns told by their tables, as far as the
    tables' columns (database -> table -> column names) tell them: `SELECT *` of a derived
    table and a column named bare beside a join are read as the table they are of."""
    schema = {
        db.lower(): {
            t.lower(): dict.fromkeys((c.lower() for c in cs), "varchar") for t, cs in ts.items()
        }
        for db, ts in tables.items()
    }
    try:
        return qualify(
            tree.copy(),
            schema=schema,
            dialect="trino",
            validate_qualify_columns=False,
            quote_identifiers=False,
            identify=False,
        )
    except sqlglot.errors.SqlglotError:
        return tree


def period_columns(
    sql: str,
    start: date,
    end: date,
    tables: Mapping[str, Mapping[str, Collection[str]]] | None = None,
) -> set[tuple[str, str]]:
    """The columns `sql` compares with the period's days: (its table "database.table" in
    lower case, "" where the SQL does not tell it; its name in lower case). `tables`
    (database -> table -> its columns) tells a star's columns and a bare column's table."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
        if tables:
            tree = _qualified(tree, tables)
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
