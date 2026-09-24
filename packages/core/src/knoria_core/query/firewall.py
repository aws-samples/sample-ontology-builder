"""The last check before SQL reaches a source: it only reads, and only what it may.

Whatever wrote the SQL (the compiler, Ontop, a steward's measurement), it runs only
if it is one query reading tables the knowledge holds, all of one source, none the
person is kept from, and no column the person is kept from. A refusal names why.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

from knoria_core.analysis.athena import QueryFailed

# Statements that change something, wherever they appear in the tree.
_WRITES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
)


class Refused(QueryFailed):
    """The SQL was not run; the message says why and is safe to show. A query that
    failed to run, to whoever asked for it."""


@dataclass(frozen=True)
class DataScope:
    """What one person may read. `tables` None: every table the knowledge holds."""

    tables: frozenset[str] | None = None  # database.table
    denied_columns: frozenset[str] = field(default_factory=frozenset)  # database.table.column

    def allows(self, table: str) -> bool:
        return self.tables is None or table in self.tables

    def denied_in(self, table: str) -> set[str]:
        prefix = f"{table}."
        return {c[len(prefix) :] for c in self.denied_columns if c.startswith(prefix)}


EVERYTHING = DataScope()


def _parse(sql: str) -> exp.Query:
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except sqlglot.errors.ParseError as error:
        raise Refused(f"SQL을 해석하지 못했습니다: {error}") from error
    if len(statements) != 1:
        raise Refused("SQL은 한 문장이어야 합니다.")
    [statement] = statements
    if not isinstance(statement, exp.Query) or any(statement.find_all(*_WRITES)):
        raise Refused("조회(SELECT)만 실행합니다.")
    return statement


def guard_sql(
    sql: str,
    source_tables: Iterable[str],
    scope: DataScope = EVERYTHING,
) -> set[str]:
    """The tables `sql` reads (database.table), or Refused.

    `source_tables`: the tables of the source it runs on, as the knowledge holds them.
    """
    statement = _parse(sql)
    known = set(source_tables)
    ctes = {cte.alias_or_name for cte in statement.find_all(exp.CTE)}
    aliases: dict[str, str] = {}
    read: set[str] = set()
    for table in statement.find_all(exp.Table):
        if table.name in ctes and not table.db:
            continue
        if not table.db:
            raise Refused(f"테이블 {table.name}에 데이터베이스가 없습니다.")
        name = f"{table.db}.{table.name}"
        if name not in known:
            raise Refused(f"{name}은(는) 이 소스의 지식에 없는 테이블입니다.")
        if not scope.allows(name):
            raise Refused(f"{name}을(를) 볼 권한이 없습니다.")
        read.add(name)
        aliases[table.alias_or_name] = name
    _check_columns(statement, read, aliases, scope)
    return read


def _check_columns(
    statement: exp.Query, read: set[str], aliases: dict[str, str], scope: DataScope
) -> None:
    denied = {table: scope.denied_in(table) for table in read}
    if not any(denied.values()):
        return
    # A * in what is selected reads every column; count(*) reads none.
    for select in statement.find_all(exp.Select):
        for projection in select.expressions:
            star = isinstance(projection, exp.Star) or (
                isinstance(projection, exp.Column) and isinstance(projection.this, exp.Star)
            )
            if not star:
                continue
            owner = projection.table if isinstance(projection, exp.Column) else ""
            tables = [aliases[owner]] if owner in aliases else list(read)
            if any(denied[t] for t in tables):
                raise Refused("볼 수 없는 컬럼이 있는 테이블은 *로 읽지 않습니다.")
    for column in statement.find_all(exp.Column):
        owner = column.table
        # Unqualified: it could be any table the query reads.
        tables = [aliases[owner]] if owner in aliases else list(read)
        for table in tables:
            if column.name in denied[table]:
                raise Refused(f"{table}.{column.name}을(를) 볼 권한이 없습니다.")
