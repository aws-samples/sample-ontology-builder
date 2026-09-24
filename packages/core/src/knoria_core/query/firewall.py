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
from knoria_core.knowledge.model import KnowledgeSnapshot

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


def visible(snapshot: KnowledgeSnapshot, scope: DataScope) -> KnowledgeSnapshot:
    """The knowledge as one person may see it: without the tables and columns their
    scope keeps them from, and everything built on them (joins, metrics, dictionaries,
    concept bindings, what terms point at). What they are asked is planned on this, so
    no answer is written over what they cannot read; guard_sql still checks the SQL."""
    if scope == EVERYTHING:
        return snapshot
    shown = {t.id for t in snapshot.tables if scope.allows(t.id)}

    def ok(table: str | None, *columns: str | None) -> bool:
        if table is None:
            return True
        denied = scope.denied_in(table)
        return table in shown and not any(c in denied for c in columns if c)

    domains = [
        d
        for d in snapshot.code_domains
        if ok(d.table, d.code_column, d.label_column, *(c for c, _ in d.conditions))
    ]
    domain_ids = {d.id for d in domains}
    tables = []
    for table in snapshot.tables:
        if table.id not in shown:
            continue
        denied = scope.denied_in(table.id)
        columns = [
            c.model_copy(
                update={"code_domain": c.code_domain if c.code_domain in domain_ids else None}
            )
            for c in table.columns
            if c.name not in denied
        ]
        keyed = not denied & set(table.key_columns)
        tables.append(
            table.model_copy(
                update={
                    "columns": columns,
                    "grain_columns": [c for c in table.grain_columns if c not in denied],
                    "key_columns": table.key_columns if keyed else [],
                    "key_verified": table.key_verified and keyed,
                    "unique_sets": [s for s in table.unique_sets if not denied & set(s)],
                }
            )
        )
    joins = [
        j
        for j in snapshot.joins
        if ok(j.child_table, *(c for c, _ in j.pairs), *(j.aligned_on or ()))
        and ok(j.parent_table, *(p for _, p in j.pairs), *(c for c, _ in j.parent_conditions))
    ]
    metrics = [
        m
        for m in snapshot.metrics
        if ok(m.table, m.target_column, m.time_column, *(f.column for f in m.filters))
    ]
    metric_ids = {m.id for m in metrics}
    metrics = [m for m in metrics if m.divide_by is None or m.divide_by in metric_ids]
    concepts = []
    for concept in snapshot.concepts:
        bindings = [b for b in concept.bindings if ok(b.table, *b.columns)]
        if concept.bindings and not bindings:
            continue
        concepts.append(concept.model_copy(update={"bindings": bindings}))
    names = {c.name for c in concepts}
    relations = [
        r
        for r in snapshot.concept_relations
        if ok(r.table, *r.columns) and r.subject in names and r.object in names
    ]
    terms = []
    for term in snapshot.terms:
        refers = [r for r in term.refers if ok(r.table, r.column)]
        if term.refers and not refers:
            continue
        terms.append(term.model_copy(update={"refers": refers}))
    return snapshot.model_copy(
        update={
            "tables": tables,
            "joins": joins,
            "code_domains": domains,
            "concepts": concepts,
            "concept_relations": relations,
            "metrics": metrics,
            "terms": terms,
        }
    )
