"""SQL another path wrote, read to at most so many rows.

The QuerySpec's SQL reads its own limit; SQL a model or Ontop writes reads whatever it
says, up to every row a query may return. The cap goes on the query's own top level,
beside its ORDER BY: Trino drops an ORDER BY in a subquery without a LIMIT, so wrapping
the SQL in `SELECT * FROM (...) LIMIT n` would keep any n rows, not the first n."""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType

from core.sqltree import render


def at_most(sql: str, rows: int) -> str:
    """`sql` returning at most its first `rows` rows. A query that already reads no more
    is as written; one without a limit is written with `LIMIT rows` after it; one with a
    larger limit is written again with it. SQL that is not one query is as written: the
    firewall refuses it."""
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except SqlglotError:
        return sql
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        return sql
    query = statements[0]
    limit = query.args.get("limit")
    if limit is None and not _says_limit(sql):
        # Appended, the SQL otherwise exactly as written. On a line of its own: a trailing
        # comment does not swallow it.
        capped = sql.rstrip().rstrip(";").rstrip() + f"\nLIMIT {rows}"
        if limit_of(capped) == rows:
            return capped
    elif limit is not None:
        count = _count(limit)
        if count is not None and count <= rows:
            return sql
    if isinstance(limit, exp.Fetch):
        limit.set("count", exp.Literal.number(rows))
    else:
        # Set on the query itself, a set operation too: sqlglot's .limit() would wrap a
        # UNION in a subquery.
        query.set("limit", exp.Limit(expression=exp.Literal.number(rows)))
    return render(query)


def _count(limit: exp.Expression) -> int | None:
    count = limit.args.get("count") if isinstance(limit, exp.Fetch) else limit.expression
    return int(count.this) if isinstance(count, exp.Literal) and count.is_int else None


def limit_of(sql: str) -> int | None:
    """The top-level limit of `sql` when it is one query, else None."""
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except SqlglotError:
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        return None
    limit = statements[0].args.get("limit")
    return _count(limit) if limit is not None else None


def _says_limit(sql: str) -> bool:
    """Whether `sql` names a limit at its top level that sqlglot reads as none (LIMIT
    ALL): a second LIMIT after it would not run."""
    depth = 0
    for token in sqlglot.tokenize(sql, dialect="trino"):
        if token.token_type == TokenType.L_PAREN:
            depth += 1
        elif token.token_type == TokenType.R_PAREN:
            depth -= 1
        elif depth == 0 and token.token_type in {TokenType.LIMIT, TokenType.FETCH}:
            return True
    return False


def counting(sql: str, cap: int) -> str | None:
    """The query counting every row `sql` returns past its screen cap: `sql` read to its
    first `cap` rows (at_most) shows them, this one says how many there are. Its own
    limit stays when larger than the cap (it returns no more than that); a top level
    cut at the cap is taken off, its ORDER BY with it (a count reads no order). None:
    not one query, a limit not a number or within the cap (no rows beyond it), an
    OFFSET (the rows shown are not its first)."""
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except SqlglotError:
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        return None
    query = statements[0].copy()
    if query.args.get("offset") is not None:
        return None
    limit = query.args.get("limit")
    if limit is None and _says_limit(sql):
        return None
    if limit is not None:
        count = _count(limit)
        if count is None or count < cap:
            return None
        if count == cap:
            query.set("limit", None)
            query.set("order", None)
    return _counted(query)


def count_of(sql: str) -> str | None:
    """The query counting every row `sql` returns, as written: its own limit and offset
    kept (a top n returns no more than n), its order with them. None: not one query."""
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except SqlglotError:
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        return None
    query = statements[0].copy()
    if query.args.get("limit") is None and query.args.get("offset") is None:
        query.set("order", None)  # a count reads no order
    return _counted(query)


def _counted(query: exp.Query) -> str:
    # The query's WITH goes on the count: a subquery holding its own is not read by
    # every engine alike.
    ctes = query.args.get("with_")
    query.set("with_", None)
    counted = exp.select(exp.alias_(exp.Count(this=exp.Star()), "row_count")).from_(
        query.subquery("counted_rows")
    )
    if ctes is not None:
        counted.set("with_", ctes)
    return render(counted)
