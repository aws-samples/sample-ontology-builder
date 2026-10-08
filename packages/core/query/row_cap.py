"""SQL another path wrote, read to at most so many rows.

The QuerySpec's SQL reads its own limit; SQL a model or Ontop writes reads whatever it
says, up to every row a query may return. The cap goes on the query's own top level,
beside its ORDER BY: Trino drops an ORDER BY in a subquery without a LIMIT, so wrapping
the SQL in `SELECT * FROM (...) LIMIT n` would keep any n rows, not the first n."""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType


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
        if _limit(capped) == rows:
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
    return query.sql(dialect="trino")


def _count(limit: exp.Expression) -> int | None:
    count = limit.args.get("count") if isinstance(limit, exp.Fetch) else limit.expression
    return int(count.this) if isinstance(count, exp.Literal) and count.is_int else None


def _limit(sql: str) -> int | None:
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
