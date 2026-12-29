"""The last check before SQL reaches a source: it only reads, and only what it may.

Whatever wrote the SQL (the compiler, Ontop, a steward's measurement), it runs only
if it is one query reading tables the knowledge holds, all of one source, none the
person is kept from, and no column the person is kept from. A refusal names why.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import sqlglot
from pydantic import BaseModel
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope
from sqlglot.tokens import TokenType

from core.analysis.athena import QueryFailed
from core.knowledge.concept_roles import roles_as_seen
from core.knowledge.concepts import relations_as_seen
from core.knowledge.days import clock_column
from core.knowledge.document_definitions import ColumnsKept, columns_kept, documents_in
from core.knowledge.identifiers import binding_key, column_parts
from core.knowledge.json_columns import field_name, own_columns
from core.knowledge.metric_names import metrics_decided
from core.knowledge.model import (
    DefinitionStructure,
    KnowledgeSnapshot,
    Meaning,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.name_collisions import figure_names
from core.knowledge.scope_coverage import scoped_by
from core.knowledge.sql import Inherited, TableRules, entity_rules, row_rules, with_row_rules
from core.knowledge.term_labels import labelled_as_seen
from core.knowledge.wording import Words, target_of, unread, without
from core.query.recursive_with import named_by_list
from core.query.row_scope import RowScope, row_view
from core.query.row_values import (
    individual_kept,
    join_values_kept,
    knowing,
    metric_kept,
    rows_kept,
    terms_kept,
    values_kept,
)
from core.query.sql_reads import Condition, Range, conditions_of, joins_of, ranges_of
from core.query.withheld_defaults import withheld
from core.sqltree import made_by_with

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
    # Tables read by name, never by *: known here only in part (what a rule reads).
    no_star: frozenset[str] = field(default_factory=frozenset)
    # The rows they may read (core.query.row_scope): none, every row of what they read.
    rows: tuple[RowScope, ...] = ()
    # The documents they may read, granted beside their tables and apart from them
    # (application.projects.document_access): document:<id>, collection:<id>. Never set for a
    # person of all of the data, who reads every document. None granted is what a scope says
    # until it is told: a path that does not ask leaves the documents out.
    documents: frozenset[str] = field(default_factory=frozenset)
    # The collection each document of those granted is of, as it holds them now: what
    # `documents` means, no part of what was granted.
    collected: Mapping[str, str] = field(default_factory=dict, compare=False)

    def allows(self, table: str) -> bool:
        return self.tables is None or table in self.tables

    def reads_document(self, document_id: str) -> bool:
        """Whether they may read the document: reading the tables it is about is no leave to."""
        return (
            self == EVERYTHING
            or f"document:{document_id}" in self.documents
            or self.collected.get(document_id, "") in self.documents
        )

    def reads_source(self, source: str) -> bool:
        """Whether knowledge taken from `source` (where an item of the knowledge says it was
        first defined) is theirs to read: a document's or a collection's, where they may read
        it; what several documents say together (document-links), which names none of them,
        never; anything else, no document's, always."""
        if self == EVERYTHING:
            return True
        kind, _, named = source.partition(":")
        if kind == "document":
            return self.reads_document(named.partition("#")[0])
        if kind == "collection":
            return f"collection:{named.partition(':')[0]}" in self.documents
        return source != DOCUMENT_LINKS

    def documents_read(self) -> list[Any]:
        """What tells the documents one person reads from another's, for a key of what is
        made for them and kept: nothing for a person of all of the data."""
        if self == EVERYTHING:
            return []
        return [["documents", sorted(self.documents), sorted(self.collected)]]

    def denied_in(self, table: str) -> set[str]:
        prefix = f"{table}."
        return {c[len(prefix) :] for c in self.denied_columns if c.startswith(prefix)}

    def translated(self, aliases: Mapping[str, str]) -> DataScope:
        if not aliases:
            return self
        # Column names/paths can contain dots. Preserve every matching original deny,
        # including ambiguous legacy prefixes; a migration may never widen permission.
        denied = set(self.denied_columns)
        for column in self.denied_columns:
            parts = column.split(".")
            for index in range(1, len(parts)):
                if new := aliases.get(".".join(parts[:index])):
                    denied.add(f"{new}.{'.'.join(parts[index:])}")
        return replace(
            self,
            tables=None
            if self.tables is None
            else frozenset(aliases.get(t, t) for t in self.tables),
            denied_columns=frozenset(denied),
            no_star=frozenset(aliases.get(t, t) for t in self.no_star),
            rows=tuple(
                replace(r, table=aliases.get(r.table, r.table)) if r.table else r for r in self.rows
            ),
        )


EVERYTHING = DataScope()
# Where a term several documents name together says it comes from (application.knowledge.
# link_clusters): its meaning is one of the documents' words, and it names none of them.
DOCUMENT_LINKS = "document-links"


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
    # What a recursive part reads of its own query is named by that query's column list.
    named_by_list(statement)
    return statement


class SourceColumns(dict[str, set[str]]):
    """Logical table IDs with the physical names this source can actually execute."""

    def __init__(
        self,
        columns: Mapping[str, set[str]],
        locations: Mapping[str, tuple[str, str]],
        aliases: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(columns)
        self.locations = dict(locations)
        self.aliases = dict(aliases or {})


def source_columns(snapshot: KnowledgeSnapshot, source_id: str | None = None) -> SourceColumns:
    """The tables of one source (every source: None) and the columns the knowledge
    holds for each: what guard_sql lets a query read. A JSON column's field columns (the
    spec path's, knowledge/json_columns.py) are none: SQL reads a field from its column."""
    tables = [t for t in snapshot.tables if source_id is None or t.source_id == source_id]
    return SourceColumns(
        {t.id: set(own_columns(t)) for t in tables},
        {t.id: (t.database, t.name) for t in tables},
        snapshot.table_aliases,
    )


@dataclass(frozen=True)
class Reads:
    """What a query guard_sql lets run reads: its tables (database.table) and the
    equalities its rows are matched on, each side a table's column (database.table.column,
    as the knowledge names it). `joins_complete` False: an equality reads a column a
    subquery or a CTE computes, and is not among `joins`."""

    tables: frozenset[str]
    joins: tuple[tuple[str, str], ...] = ()
    joins_complete: bool = True
    # The range each column asked for (`ranged`) is read within (sql_reads.ranges_of).
    ranges: Mapping[str, Range] = field(default_factory=dict)
    # The conditions its rows are kept by, when asked (`conditioned`, sql_reads).
    conditions: tuple[Condition, ...] = ()


# A plan of a query, which runs none of it: what a metric's verification asks of the
# engine (verify._verify), and only it (guard_sql's `plan`).
_TRINO = Dialect.get_or_raise("trino")


def _planned(sql: str) -> str | None:
    """The query a plain plan (`EXPLAIN <query>`) plans; None for anything else, one
    that runs the query (ANALYZE) or names options or plans a plan included. Read by
    the engine's tokens, so a comment before ANALYZE hides nothing: Trino's EXPLAIN is
    a command whose rest is one string, and that string's first token starts a query."""
    try:
        tokens = _TRINO.tokenize(sql)
        if (
            len(tokens) != 2
            or tokens[0].token_type is not TokenType.COMMAND
            or tokens[0].text.upper() != "EXPLAIN"
        ):
            return None
        query = tokens[1].text
        first = [t.token_type for t in _TRINO.tokenize(query)[:1]]
    except SqlglotError:
        return None
    return query if first in ([TokenType.SELECT], [TokenType.WITH]) else None


def guard_sql(
    sql: str,
    source_tables: Mapping[str, Iterable[str]],
    scope: DataScope = EVERYTHING,
    *,
    plan: bool = False,
) -> set[str]:
    """The tables `sql` reads (database.table), or Refused.

    `source_tables`: the tables of the source it runs on and their columns, as the
    knowledge holds them (`source_columns`). Names are compared the way Athena reads
    them: without regard to case, quoted or not. With `plan` (a verification's caller
    alone), a plain plan of a query (`EXPLAIN <query>`) is let through too, held to
    every check its query is; SQL anything else wrote is a query or refused.
    """
    planned = _planned(sql) if plan else None
    return set(reads(planned or sql, source_tables, scope).tables)


def reads(
    sql: str,
    source_tables: Mapping[str, Iterable[str]],
    scope: DataScope = EVERYTHING,
    *,
    ranged: Iterable[str] = (),
    conditioned: bool = False,
) -> Reads:
    """What `sql` reads, or Refused: guard_sql's check, and what an answer says it read;
    `ranged`, the columns (database.table.column) whose range read it says too."""
    statement = _parse(sql)
    if isinstance(source_tables, SourceColumns):
        scope = scope.translated(source_tables.aliases)
    locations = (
        source_tables.locations
        if isinstance(source_tables, SourceColumns)
        else {t: tuple(t.split(".", 1)) for t in source_tables}
    )
    alternatives: dict[str, list[str]] = {}
    for table, location in locations.items():
        alternatives.setdefault(".".join(location).lower(), []).append(table)
    # An unqualified source cannot guess between two physical public.users tables.
    known = {physical: ids[0] for physical, ids in alternatives.items() if len(ids) == 1}
    columns = {t: {c.lower() for c in cs} for t, cs in source_tables.items()}
    read = {
        _base(table, known, scope)
        for table in statement.find_all(exp.Table)
        if table.db or not made_by_with(table)
    }
    _check_columns(statement, known, columns, scope)
    levels = _check_bound(statement, known, columns, scope)
    _check_shadowing(statement)
    joins, complete = joins_of(levels, known)
    ranges = ranges_of(levels, known, set(ranged)) if ranged else {}
    conditions = conditions_of(levels, known) if conditioned else ()
    return Reads(frozenset(read), joins, complete, ranges, conditions)


def _check_shadowing(statement: exp.Expression) -> None:
    """Refused if a subquery names a relation as a level around it does and reads a
    column through that name: the reader cannot tell which rows it meant, and a rule
    written for the outer rows would compare the inner ones with themselves. Only a
    subquery in an expression sees the level around it; a CTE or a derived table does not."""
    for at in traverse_scope(statement):
        own = {name.lower() for name in at.selected_sources}
        around: set[str] = set()
        inner = at
        while inner.is_subquery and inner.parent is not None:
            inner = inner.parent
            around |= {name.lower() for name in inner.selected_sources}
        shared = own & around
        for column in at.columns:
            if column.table and column.table.lower() in shared:
                raise Refused(
                    f"{column.table}이(가) 바깥 쿼리와 안쪽 쿼리에서 같은 이름으로 쓰였습니다. "
                    "안쪽 테이블의 별칭을 다른 이름으로 바꿔 주세요."
                )


def _base(table: exp.Table, known: dict[str, str], scope: DataScope) -> str:
    """The knowledge's id of a table the query names, or Refused."""
    if table.catalog:
        # The source's catalog is where the query runs; naming another reads elsewhere.
        raise Refused(f"카탈로그를 지정한 테이블({table.sql(dialect='trino')})은 읽지 않습니다.")
    if not table.db:
        raise Refused(f"테이블 {table.name}에 데이터베이스가 없습니다.")
    name = known.get(f"{table.db}.{table.name}".lower())
    if name is None:
        raise Refused(f"{table.db}.{table.name}은(는) 이 소스의 지식에 없는 테이블입니다.")
    if not scope.allows(name):
        raise Refused(f"{name}을(를) 볼 권한이 없습니다.")
    return name


@dataclass
class _Level:
    """What one query level can name: its tables by alias, and what it made itself (a
    derived table's, a CTE's, an UNNEST's columns, its own output aliases)."""

    tables: dict[str, str]  # alias -> knowledge table id
    by_name: dict[tuple[str, str], str]  # (database, table) -> knowledge table id
    # Alias -> the columns it makes, of what is not a table: subqueries, CTEs, UNNEST,
    # VALUES. A column it does not make is not read through it.
    derived: dict[str, set[str]]
    made: set[str]  # column names those produce
    outputs: set[str]  # this level's own aliases (AS), for its ORDER BY and HAVING


def _level(at: Scope, known: dict[str, str], columns: dict[str, set[str]]) -> _Level:
    tables: dict[str, str] = {}
    by_name: dict[tuple[str, str], str] = {}
    derived: dict[str, set[str]] = {}
    # What the level selects: a CTE it defines and never names in its FROM is not one.
    for alias, (_, source) in at.selected_sources.items():
        if isinstance(source, exp.Table):
            name = known.get(f"{source.db}.{source.name}".lower())
            if name is not None:
                tables[alias.lower()] = name
                by_name[(source.db.lower(), source.name.lower())] = name
            continue
        derived[alias.lower()] = _made_by(source, known, columns)
    # Only the relations this level selects (FROM, JOIN, LATERAL, UNNEST, VALUES), each
    # with its own column list: an alias a deeper level defines, or a CTE defined here
    # and never selected, stands for nothing here.
    root = at.expression
    selected = (
        [root.args.get("from_"), *(root.args.get("joins") or [])]
        if isinstance(root, exp.Select)
        else []
    )
    for relation in (r.this for r in selected if r is not None):
        alias = relation.args.get("alias")
        if not isinstance(alias, exp.TableAlias) or not alias.name:
            continue
        name = alias.name.lower()
        if name in tables:
            continue
        # A column list written on the relation names what it makes (with an UNNEST's
        # ordinality column).
        listed = {c.name.lower() for c in alias.columns}
        ordinality = relation.args.get("offset") if isinstance(relation, exp.Unnest) else None
        if listed and isinstance(ordinality, exp.Identifier):
            listed.add(ordinality.name.lower())
        derived[name] = listed or derived.get(name, set())
    made = set().union(*derived.values())
    outputs: set[str] = set()
    if isinstance(at.expression, exp.Select):
        outputs = {p.alias.lower() for p in at.expression.expressions if isinstance(p, exp.Alias)}
    elif isinstance(at.expression, exp.SetOperation):
        outputs = {n.lower() for n in at.expression.named_selects}
    return _Level(tables, by_name, derived, made, outputs)


def _made_by(source: object, known: dict[str, str], columns: dict[str, set[str]]) -> set[str]:
    """The columns a selected relation that is not a table makes: a CTE's column list, or
    its query's output names, a * standing for the columns of what it selects; nothing
    known, nothing made."""
    query = source.expression if isinstance(source, Scope) else None
    if query is None:
        return set()
    # A column list written on the relation (AS d(a), WITH ORDINALITY AS t(x, n)) names
    # what it makes, whatever its query calls them.
    holder = query.parent if isinstance(query.parent, exp.Subquery) else query
    written = holder.args.get("alias")
    if isinstance(written, exp.TableAlias) and written.columns:
        listed = {c.name.lower() for c in written.columns}
        ordinality = query.args.get("offset") if isinstance(query, exp.Unnest) else None
        if isinstance(ordinality, exp.Identifier):
            listed.add(ordinality.name.lower())
        return listed
    cte = query.parent
    if isinstance(cte, exp.CTE) and isinstance(cte.args.get("alias"), exp.TableAlias):
        listed = {c.name.lower() for c in cte.args["alias"].columns}
        if listed:
            return listed
    if isinstance(query, exp.Select):
        made: set[str] = set()
        inner = {a.lower(): s for a, (_, s) in source.selected_sources.items()}

        def of(relation: object) -> set[str]:
            if isinstance(relation, exp.Table):
                table = known.get(f"{relation.db}.{relation.name}".lower())
                return set(columns[table]) if table else set()
            return _made_by(relation, known, columns)

        for projection in query.expressions:
            if isinstance(projection, exp.Star):
                made |= set().union(set(), *(of(r) for r in inner.values()))
            elif isinstance(projection, exp.Column) and isinstance(projection.this, exp.Star):
                relation = inner.get(projection.table.lower())
                made |= of(relation) if relation is not None else set()
            elif projection.alias_or_name:
                made.add(projection.alias_or_name.lower())
        return made
    if isinstance(query, exp.Query):
        return {n.lower() for n in query.named_selects}
    alias = query.args.get("alias")
    return {c.name.lower() for c in alias.columns} if isinstance(alias, exp.TableAlias) else set()


def _in_projection(node: exp.Expression, root: exp.Expression) -> bool:
    """Whether `node` sits in `root`'s select list, where its own aliases do not reach."""
    at = node
    while at.parent is not None and at.parent is not root:
        at = at.parent
    return isinstance(root, exp.Select) and any(at is p for p in root.expressions)


def _owned(node: exp.Expression, root: exp.Expression) -> bool:
    """Whether `node` belongs to the query level `root` and not to one nested in it."""
    at = node.parent
    while at is not None and not isinstance(at, (exp.Select, exp.SetOperation)):
        at = at.parent
    return at is root


def _check_columns(
    statement: exp.Query,
    known: dict[str, str],
    columns: dict[str, set[str]],
    scope: DataScope,
) -> None:
    """Every column read from a table is one the knowledge holds and the person may see,
    wherever in its query level it is named (the select list, WHERE, HAVING, a join's
    ON or USING, ORDER BY), and a name that nothing in reach holds is refused.

    A column belongs to the table its own query level names by that alias, or failing
    that an enclosing level (a correlated subquery): an alias reused inside a subquery
    does not stand for the outer table. A column read from a subquery or a CTE was
    checked where that subquery read it. A field of a row column is that column.
    """
    denied = {t: {c.lower() for c in scope.denied_in(t)} for t in known.values()}
    try:
        scopes = list(traverse_scope(statement))
    except OptimizeError as error:
        raise Refused(f"SQL의 구조를 읽지 못했습니다: {error}") from error

    def column_of(table: str, name: str) -> None:
        if name not in columns[table]:
            raise Refused(f"{table}.{name}은(는) 지식에 없는 컬럼입니다.")
        if name in denied[table]:
            raise Refused(f"{table}.{name}을(를) 볼 권한이 없습니다.")

    def whole_row(table: str) -> None:
        if denied[table] or table in scope.no_star:
            raise Refused(f"{table}의 행 전체는 읽지 않습니다.")

    read: set[int] = set()
    for level in scopes:
        chain: list[_Level] = []
        at: Scope | None = level
        while at is not None:
            chain.append(_level(at, known, columns))
            at = at.parent
        here = chain[0]
        root = level.expression
        if isinstance(root, exp.Select):
            for projection in root.expressions:
                star = isinstance(projection, exp.Star) or (
                    isinstance(projection, exp.Column) and isinstance(projection.this, exp.Star)
                )
                if not star:
                    continue
                owner = projection.table.lower() if isinstance(projection, exp.Column) else ""
                tables = (
                    [here.tables[owner]] if owner in here.tables else list(here.tables.values())
                )
                if any(denied[t] or t in scope.no_star for t in tables):
                    raise Refused("볼 수 없는 컬럼이 있는 테이블은 *로 읽지 않습니다.")
            for join in root.args.get("joins") or []:
                if join.args.get("method", "").upper() == "NATURAL":
                    raise Refused("NATURAL JOIN은 읽지 않습니다: 어떤 컬럼으로 잇는지 적어 주세요.")
                for name in (i.name.lower() for i in join.args.get("using") or []):
                    holders = [t for t in here.tables.values() if name in columns[t]]
                    if not holders:
                        raise Refused(f"USING ({name})의 컬럼이 이 쿼리의 테이블에 없습니다.")
                    for table in holders:
                        column_of(table, name)
        for column in root.find_all(exp.Column):
            if not _owned(column, root) or id(column) in read:
                continue
            read.add(id(column))
            if isinstance(column.this, exp.Star):
                continue
            parts = [p.name.lower() for p in column.parts]
            if any(p.startswith("$") for p in parts):
                raise Refused("파일의 숨은 컬럼($path 등)은 읽지 않습니다.")
            aliases = set() if _in_projection(column, root) else here.outputs
            _resolve(parts, chain, aliases, columns, column_of, whole_row)
    # Every column of the statement was read by exactly one of its levels: one no level
    # reads (inside a construct the scopes do not reach) is not let through unchecked.
    if any(id(c) not in read for c in statement.find_all(exp.Column)):
        raise Refused("SQL의 일부 컬럼이 어느 쿼리 단계에 속하는지 읽지 못했습니다.")


def _resolve(parts, chain, aliases, columns, column_of, whole_row) -> None:
    """Checks what `parts` (a.b.c as written) names, the way Trino resolves it: a table
    by database and name, a table by alias, something the query made, else a column."""
    if len(parts) >= 2:
        for lv in chain:
            table = lv.by_name.get((parts[0], parts[1]))
            if table is not None:
                # dw.users.email: that table's column; dw.users alone: its whole row.
                return column_of(table, parts[2]) if len(parts) >= 3 else whole_row(table)
        for lv in chain:
            if parts[0] in lv.tables:
                return column_of(lv.tables[parts[0]], parts[1])
            if parts[0] in lv.derived:
                if parts[1] in lv.derived[parts[0]]:
                    return None  # a subquery's or CTE's column, checked where it was read
                # Not one it makes: the engine would look further out for it.
                raise Refused(f"{parts[0]}에는 {parts[1]} 컬럼이 없습니다.")
    # Unqualified (or a row column's field): the tables in reach holding the name.
    name = parts[0]
    if (
        len(parts) == 1
        and name in aliases
        and not any(name in columns[t] for t in chain[0].tables.values())
    ):
        return None  # this level's own output, ordered or filtered by
    for lv in chain:
        if len(parts) == 1 and name in lv.tables:
            return whole_row(lv.tables[name])
        holders = [t for t in lv.tables.values() if name in columns[t]]
        for table in holders:
            column_of(table, name)
        if holders or name in lv.made:
            return None
    raise Refused(f"{'.'.join(parts)}이(가) 무엇인지 이 쿼리에서 찾지 못했습니다.")


def _check_bound(
    statement: exp.Query,
    known: dict[str, str],
    columns: dict[str, set[str]],
    scope: DataScope,
) -> list[Scope]:
    """The same question asked a second way: sqlglot binds every column to the relation
    it reads (qualify, over the knowledge's columns), and a denied one bound to a table
    is refused, as is a name it cannot bind. Each check has caught what the other let
    through; a query runs only when both find nothing. The bound query's levels."""
    schema: dict[str, dict[str, dict[str, str]]] = {}
    for physical, table in known.items():
        database, name = physical.split(".", 1)
        schema.setdefault(database, {})[name] = {c: "VARCHAR" for c in columns[table]}
    try:
        bound = qualify(
            statement.copy(),
            schema=schema,
            dialect="trino",
            validate_qualify_columns=True,
            expand_stars=True,
            quote_identifiers=False,
            identify=False,
        )
        levels = list(traverse_scope(bound))
    except (SqlglotError, KeyError, ValueError) as error:
        raise Refused(f"SQL의 이름을 모두 풀지 못했습니다: {str(error)[:200]}") from error
    for level in levels:
        for column in level.columns:
            source = level.sources.get(column.table)
            if not isinstance(source, exp.Table):
                continue
            table = known.get(f"{source.db}.{source.name}".lower())
            if table and column.name.lower() in {c.lower() for c in scope.denied_in(table)}:
                raise Refused(f"{table}.{column.name}을(를) 볼 권한이 없습니다.")
    return levels


def _terms_read(structure: DefinitionStructure) -> list[str]:
    """The concepts defined a definition reads: those it is made of, is a kind of, and is
    related to (a relation's target)."""
    return [
        *structure.uses,
        *structure.broader,
        *(r.target for r in structure.relations if r.target_kind == "term"),
    ]


def _defined_seen(
    terms: list[TermKnowledge],
    ok: Callable[..., bool],
    every: set[str],
    unseen: Mapping[str, Collection[str]] | None = None,
    untold: Collection[str] = (),
) -> list[TermKnowledge]:
    """The concepts people defined a person may see: only those whose definition reads
    nothing kept from them, the concepts they are made of followed (a definition of a hidden
    one is hidden too). Never one shown in part: a definition with a part left out would be
    counted, and read, as another (core.query.defined_concepts). `unseen`: the names kept from
    them of each kind of thing a definition relates to (a relation's target_kind; "relation":
    the relations themselves). `untold`: the concepts shown to them without the rule they are
    defined by, which one made of them reads."""
    hidden = unseen or {}

    def reads_seen(structure: DefinitionStructure) -> bool:
        conditions = [
            *structure.conditions,
            *(c for r in structure.related_rows for c in r.conditions),
            # A relation's target said by conditions on its table (defined_near).
            *(c for r in structure.relations for c in r.conditions),
        ]
        return (
            (structure.table is None or ok(structure.table))
            # Related to a concept kept from them (review E10), or to a thing or by a relation
            # a document they may not read introduced: its name is theirs not to read.
            and not any(
                r.target in hidden.get(r.target_kind, ())
                or r.relation in hidden.get("relation", ())
                for r in structure.relations
            )
            and all(ok(c.table, c.column) for c in conditions)
            and all(
                ok(r.table, *([r.time_column] if r.time_column else []))
                for r in structure.related_rows
            )
        )

    # `every`: the knowledge's terms before any was kept from them (one hidden by its refers
    # too), so one made of a hidden one is told from one made of a concept never defined.
    kept = [t for t in terms if t.structure is None or reads_seen(t.structure)]
    while True:
        names = {t.term for t in kept if t.term not in untold}
        # Made of one kept from them: hidden too. One no definition says is the definition's
        # own (refused when asked, defined_concepts), not a hidden one's.
        held = [
            t
            for t in kept
            if t.structure is None
            or all(u in names or u not in every for u in _terms_read(t.structure))
        ]
        if len(held) == len(kept):
            return held
        kept = held


def visible(
    snapshot: KnowledgeSnapshot,
    scope: DataScope,
    *,
    words: Words | None = None,
    own: Collection[str] = (),
    for_display: bool = False,
) -> KnowledgeSnapshot:
    """The knowledge as one person may see it: without the tables and columns their
    scope keeps them from, and everything built on them (joins, metrics and what was
    proposed or declined for them, dictionaries, names beside keys, shared breakdowns
    and subjects, concept bindings and the relations between what is left, what terms
    point at); and without what a document says that they may not read, whatever tables
    it is about: the words it defined, the figures defined as it says, the kinds of
    thing it introduced. Every field is decided here, none passed through: the log of
    edits, which describes any table in words of its own, is not shown. What they are
    asked is planned on this, so no answer is written over what they cannot read;
    guard_sql still checks the SQL. A view for display also omits joins whose
    parent conditions name values kept from the reader. Row restrictions still
    come from the full set of relationships, including those joins.

    Whose what it says is, the version's evidence tells (application.knowledge.evidence).
    `words`: which documents each text a document put in an item is of (core.knowledge.
    wording), whoever the item is by: those of documents they may not read are left out of
    it, and the item with them where they are what it is (a term's meaning, a part of what a
    figure computes). A name a program made of others (a relation's of its columns', a role's,
    a code's of a term) is made again of those they see. `own`: the items a person has defined
    since, by their names there: the document one was first taken from, which it still names
    as its source, keeps it from nobody. `words` None: nothing tells whose they are, and any
    item not of `own` is its source's."""
    scope = scope.translated(snapshot.table_aliases)
    if scope == EVERYTHING:
        return snapshot

    def readable(kind: str, id_: str, source: str) -> bool:
        """Whether the item is theirs to read by where it was first defined."""
        return scope.reads_source(source) or target_of(kind, id_) in own

    def worded(kind: str, id_: str, item: Any) -> Any:
        """The item in the words that are theirs to read; None where it is no more than words
        that are not."""
        return without(kind, item, unread(words or {}, target_of(kind, id_), scope.reads_source))

    def told(term: TermKnowledge) -> TermKnowledge | None:
        """The term as far as documents go. Whose its meaning is, `words` say; without them,
        where it was first defined does, and each document it was kept from. A document they
        may not read is not named beside a meaning that is theirs."""
        if term.assumption is not None or term.held is not None:
            # A conversation's alone, and never of the knowledge (TermKnowledge.assumption).
            term = term.model_copy(update={"assumption": None, "held": None})
        source = scope.reads_source(term.source)
        documents = all(map(scope.reads_source, documents_in(term)))
        if words is None and target_of("term", term.term) not in own and not (source and documents):
            return None
        theirs: TermKnowledge | None = worded("term", term.term, term)
        if theirs is None or (source and documents):
            return theirs
        return theirs.model_copy(
            update={
                "source": term.source if source else "",
                **({} if documents else {"documents": [], "document_definition": None}),
            }
        )

    # A table whose partition key is denied is kept out whole: its newest data is found
    # by that key (a scope is refused this when set; one set before is read so).
    shown = {
        t.id
        for t in snapshot.tables
        if scope.allows(t.id)
        and not scope.denied_in(t.id)
        & {*t.temporal_partition_keys, *(c.name for c in t.columns if c.partition_key)}
    }
    # Of a row scope: a table it cannot say whose rows are is out (row_scope.restrictions).
    held = row_view(snapshot, scope.rows)
    if held is not None:
        shown -= held.fenced

    kept_from = {t.id: scope.denied_in(t.id) for t in snapshot.tables}
    physical = {t.id: {c.name for c in t.columns} for t in snapshot.tables if kept_from[t.id]}

    def ok(table: str | None, *columns: str | None) -> bool:
        if table is None:
            return True
        if table not in shown:
            return False
        if not (denied := kept_from[table]):
            return True
        named = [c for c in columns if c]
        # A field of a JSON column is read of that column, by its name and the field's
        # (json_columns.field_name): kept from the column, they are kept from its fields.
        fields = [c for c in named if c not in physical[table]]
        within = tuple(f"{column}{opens}" for column in denied for opens in ".[")
        return denied.isdisjoint(named) and not any(f.startswith(within) for f in fields)

    domains = [
        d
        for d in snapshot.code_domains
        if ok(d.table, d.code_column, d.label_column, *(c for c, _ in d.conditions))
        # Its id and the columns referring to it also name the filter. Redacting only
        # the values or dropping the condition would give the column a different dictionary.
        and (held is None or all(values_kept(held.names, d.table, c, [v]) for c, v in d.conditions))
    ]
    domain_ids = {d.id for d in domains}
    joins = [
        # What it met under a scope is said by the scope's own column (scope_coverage.scope_key).
        j.model_copy(
            update={
                "scope_coverage": {k: v for k, v in j.scope_coverage.items() if ok(*scoped_by(k))}
            }
        )
        for j in snapshot.joins
        if ok(j.child_table, *(c for c, _ in j.pairs), *(j.aligned_on or ()))
        and ok(j.parent_table, *(p for _, p in j.pairs), *(c for c, _ in j.parent_conditions))
        and (not for_display or join_values_kept(held, j))
    ]
    join_ids = {j.id for j in joins}

    def through(item: Any) -> Any:
        """A concept's binding or a relation without the join it was found through, where that is
        not theirs to see: its id is its tables' names and its columns'."""
        kept = item.join is None or item.join in join_ids
        return item if kept else item.model_copy(update={"join": None})

    tables = []
    hidden_clocks = set(held.found) if held is not None else set()
    for table in snapshot.tables:
        if table.id not in shown:
            continue
        denied = kept_from[table.id]
        if (
            denied
            and not table.temporal_partition_keys
            and clock_column(snapshot.metrics, table) in denied
        ):
            hidden_clocks.add(table.id)
        columns = [
            worded("column", f"{table.id}.{c.name}", c).model_copy(
                update={
                    "code_domain": c.code_domain if c.code_domain in domain_ids else None,
                    # A denied physical name can also spell a JSON path. Dropping the
                    # physical column must not expose a different operand under its name.
                    "json_fields": [f for f in c.json_fields if field_name(c, f) not in denied],
                    "value_decisions": [
                        decision.model_copy(
                            update={
                                "members": [
                                    member
                                    for member in decision.members
                                    if "." in member and ok(*column_parts(member))
                                ],
                                # Shown where it is what the data's source says of it.
                                "evidence": decision.evidence
                                if decision.evidence == c.source_description
                                else "",
                            }
                        )
                        for decision in c.value_decisions
                    ],
                    # What was measured of it by another column names that one, as does who a
                    # row is where it holds no value.
                    "no_value_groups": {
                        name: held for name, held in c.no_value_groups.items() if ok(table.id, name)
                    },
                    "value_fills": {
                        value: seen
                        for value, fill in c.value_fills.items()
                        if (seen := fill.of(lambda name, at=table.id: ok(at, name)))
                    },
                    "value_resolutions": [
                        r
                        if ok(table.id, r.substitute_identifier)
                        else r.model_copy(update={"substitute_identifier": None})
                        for r in c.value_resolutions
                    ],
                }
            )
            for c in table.columns
            if c.name not in denied
        ]
        # What the last analysis could not count: the table's own (verify.py), and by its columns
        # and joins those of theirs; why, the engine said in words that may name any it read.
        parts = {"key", "unique_sets", "partition_lag", *(f"join:{i}" for i in join_ids)}
        parts |= {f"exclusion:{c.name}" for c in columns}
        keyed = not denied & set(table.key_columns)
        tables.append(
            worded("table", table.id, table).model_copy(
                update={
                    "columns": columns,
                    "proposed_row_identities": [
                        identity
                        for identity in table.proposed_row_identities
                        if ok(table.id, identity.column, identity.instead, *identity.groups)
                    ],
                    # One that says who a row is by an identifier kept from them stays, without its
                    # name: who those rows are is then said to be withheld (row_identity.withheld),
                    # where nothing said of them would count them all as one.
                    "row_identities": [
                        i.model_copy(
                            update={
                                "instead": i.instead if ok(table.id, i.instead) else "",
                                "groups": {k: v for k, v in i.groups.items() if ok(table.id, k)},
                            }
                        )
                        for i in table.row_identities
                        if ok(table.id, i.column)
                    ],
                    "column_bytes": {
                        name: size
                        for name, size in table.column_bytes.items()
                        if ok(table.id, name)
                    },
                    "scope_values": [v for v in table.scope_values if ok(v.table, v.column)],
                    "unverified": {
                        part: "" if denied else why
                        for part, why in table.unverified.items()
                        if part in parts
                    },
                    "grain_columns": [c for c in table.grain_columns if ok(table.id, c)],
                    "key_columns": table.key_columns if keyed else [],
                    "key_verified": table.key_verified and keyed,
                    "unique_sets": [s for s in table.unique_sets if ok(table.id, *s)],
                    "counted_not_unique": [s for s in table.counted_not_unique if ok(table.id, *s)],
                    "names": {
                        k: n
                        for k, n in table.names.items()
                        if ok(table.id, k, n) and n not in table._name_declarations
                    },
                    "repeated_names": {},
                    "partition_lag": {
                        k: lag for k, lag in table.partition_lag.items() if ok(table.id, k)
                    },
                    # Its coordinates, while both columns are theirs to read.
                    "geo": table.geo
                    if table.geo and not denied & {table.geo.lat, table.geo.lng}
                    else None,
                }
            )
        )
        tables[-1]._name_declarations = {}
        tables[-1]._display_references = {}
    located = {t.id for t in tables if t.geo is not None}

    # Relationships that reach one row do so by the joins they see, and by no table on the way
    # whose rows are kept from them: one may then lose the row the other still meets. How many
    # rows were read is of rows that may not be theirs.
    parents = {j.id: j.parent_table for j in joins}
    partly = set(held.found) if held is not None else set()

    def followed(path: list[str]) -> bool:
        return all(i in parents for i in path) and partly.isdisjoint(parents[i] for i in path[:-1])

    same_rows = [
        fact.model_copy(update={"rows": 0, "met": 0, "held": ""})
        for f in snapshot.same_rows
        if (fact := f.of_paths(followed)) is not None
    ]

    def computes(m) -> bool:
        return ok(m.table, m.target_column, m.time_column, *(f.column for f in m.filters))

    metrics = [
        theirs
        for m in snapshot.metrics
        if computes(m) and (theirs := worded("metric", m.id, m)) is not None
    ]
    if held is not None:
        metrics = [theirs for m in metrics if (theirs := metric_kept(held.names, m))]
    metric_ids = {m.id for m in metrics}

    def divides(m) -> bool:
        return m.divide_by is None or m.divide_by in metric_ids

    # One divided by a metric left out is, and so is one divided by that.
    while left_out := {m.id for m in metrics if not divides(m)} & metric_ids:
        metric_ids -= left_out

    def proposes(m) -> bool:
        return m.proposed is not None and computes(m.proposed) and divides(m.proposed)

    metrics = [
        m.model_copy(
            update={
                "proposed": m.proposed if proposes(m) else None,
                "proposed_by": m.proposed_by if proposes(m) else None,
                "declined": [
                    d
                    for d in m.declined
                    if ok(m.table, d.target_column, d.time_column, *(f.column for f in d.filters))
                    and divides(d)
                ],
            }
        )
        for m in metrics
        if m.id in metric_ids
    ]
    concepts = []
    for concept in snapshot.concepts:
        bindings = [through(b) for b in concept.bindings if ok(b.table, *b.columns)]
        if concept.bindings and not bindings:
            continue
        # A role's bindings in columns the person may see only (concept_roles).
        roles = [b for b in concept.role_bindings if ok(b.table, b.column)]
        if not concept.bindings and concept.role_bindings and not roles:
            continue
        # What was found wrong with it is said of every binding it had.
        kept: dict[str, Any] = {
            "identifiers": [i for i in concept.identifiers if ok(*column_parts(i))],
            "bindings": bindings,
            "role_bindings": roles,
            "problems": [],
        }
        if not readable("concept", concept.name, concept.source):
            if not bindings and not roles:
                continue
            # Introduced by a document they may not read, and found in their tables too: the
            # columns that hold it are theirs, the document's words for it are not (`worded`:
            # what a person calls it since is), nor what it says it is a kind of.
            kept |= {"broader": [], "source": ""}
            if words is None:
                kept |= {
                    "label": concept.name,
                    "description": "",
                    "synonyms": [],
                    "i18n": {},
                    "unknown_forms": {},
                }
        concepts.append(worded("concept", concept.name, concept).model_copy(update=kept))
    names = {c.name for c in concepts}
    # A kind of a concept kept from them is a kind of what is left alone: never its name.
    concepts = [
        c.model_copy(update={"broader": [b for b in c.broader if b in names]}) if c.broader else c
        for c in concepts
    ]
    relations = [
        worded("relation", r.id, through(r))
        for r in snapshot.concept_relations
        if ok(r.table, *r.columns) and r.subject in names and r.object in names
    ]
    terms = []
    # The terms shown without the rule a document gives them, or a part of it.
    untold = set()
    for term in snapshot.terms:
        if term.source.startswith("source-context:") and (
            not term.refers
            or any(r.column and ok(r.table) and not ok(r.table, r.column) for r in term.refers)
        ):
            # Unavailable inventory is whole-data information. A field-dependent
            # declaration is not shown with only part of its evidence visible.
            continue
        refers = [r for r in term.refers if ok(r.table, r.column)]
        if term.refers and not refers:
            continue
        if (theirs := told(term)) is not None:
            if (theirs.refers, theirs.structure) != (term.refers, term.structure):
                untold.add(term.term)
            refers = [r for r in refers if r in theirs.refers]
            terms.append(theirs.model_copy(update={"refers": refers}))
    # What a definition can be related to or by, that is not theirs to read the name of.
    unseen = {
        "concept": {c.name for c in snapshot.concepts} - names,
        "individual": {i.name for i in snapshot.individuals if not scope.reads_source(i.source)},
        "relation": {
            r.name
            for r in snapshot.relation_types
            if not readable("relation_type", r.name, r.source)
        },
    }

    def made_of_seen(some: list[TermKnowledge]) -> list[TermKnowledge]:
        return _defined_seen(some, ok, {t.term for t in snapshot.terms}, unseen, untold)

    if held is None:
        terms = made_of_seen(terms)
    else:
        beside = knowing(held.names, tables, metrics)
        terms, beside = terms_kept(beside, terms, made_of_seen)
        held = replace(held, names=beside)
    # A named thing said one of a concept or a concept defined kept from them is said one of
    # none to them (review E10): the thing is theirs, the hidden one's name is not.
    hidden = ({c.name for c in snapshot.concepts} - names) | (
        {t.term for t in snapshot.terms} - {t.term for t in terms}
    )
    individuals = [
        i.model_copy(update={"kind_of": None}) if i.kind_of in hidden else i
        for i in (worded("individual", i.name, i) for i in snapshot.individuals)
        if scope.reads_source(i.source) and (held is None or individual_kept(held.names, i))
    ]
    # A business meaning is theirs by an item of it they see, never by its name alone.
    linked = {x.meaning_id for x in (*metrics, *terms, *concepts) if x.meaning_id}
    members = {
        *(f"metric:{m.id}" for m in metrics),
        *(f"term:{t.term}" for t in terms),
        *(f"concept:{c.name}" for c in concepts),
    }

    def both(axis) -> bool:
        return ok(axis.table, axis.column) and ok(axis.other_table, axis.other_column)

    visible_bindings = {
        binding_key(c.name, b.table, b.columns) for c in concepts for b in c.bindings
    }
    seen = snapshot.model_copy(
        update={
            "tables": tables,
            "joins": joins,
            "same_rows": same_rows,
            "same_rows_read": {},
            "shared_axes": [a for a in snapshot.shared_axes if both(a)],
            "shared_domains": [a for a in snapshot.shared_domains if both(a)],
            "unconfirmed_pairs": [a for a in snapshot.unconfirmed_pairs if both(a)],
            "code_domains": domains,
            "code_sets": [
                s.model_copy(update={"columns": [c for c in s.columns if ok(*column_parts(c))]})
                for s in snapshot.code_sets
                if ok(s.table, s.code_column, *(c for c, _ in s.key), *(s.valid or ()))
            ],
            "concepts": concepts,
            "concept_relations": relations,
            # An end not said ("") is any concept (edit.py RelationTypeAdd).
            "relation_types": [
                # Realized between tables they read, each of coordinates they read.
                worded("relation_type", r.name, r).model_copy(
                    update={
                        "realizations": [
                            z for z in r.realizations if {z.domain_table, z.range_table} <= located
                        ]
                    }
                )
                for r in snapshot.relation_types
                if r.domain in {*names, ""}
                and r.range in {*names, ""}
                and readable("relation_type", r.name, r.source)
            ],
            "metrics": metrics,
            # A pair one of whose metrics this person may not see is no pair to them.
            "definition_pairs": [
                # Counted against the other's rows by a column of theirs to see, or not said so.
                p
                if p.summary is None or ok(*column_parts(p.summary.column))
                else p.model_copy(update={"summary": None})
                for p in snapshot.definition_pairs
                if set(p.metrics) <= {m.id for m in metrics}
            ],
            "terms": terms,
            "meanings": [
                _meaning_seen(worded("meaning", m.id, m), scope, linked, members)
                for m in snapshot.meanings
                if m.id in linked
            ],
            "individuals": individuals,
            # A family combined only where every member and its identity key is seen: one
            # a member of which is kept from them is another family to them (and asked).
            "partitioned_families": [
                # Cut by a date kept from them, its members are all read (plan/combined.py).
                p
                if all(ok(member, p.ranged_by) for member in p.members)
                else p.model_copy(update={"ranges": {}, "ranged_by": ""})
                for p in snapshot.partitioned_families
                if all(ok(member, p.key) for member in p.members)
            ],
            "edits": [],
            "reference_reviews": [],
            "table_aliases": {
                old: new for old, new in snapshot.table_aliases.items() if new in shown
            },
            "identity_scopes": {
                key: scope
                for key, scope in snapshot.identity_scopes.items()
                if key in visible_bindings
            },
            "source_context": {
                source: revision
                for source, revision in snapshot.source_context.items()
                if source in {table.source_id for table in tables}
            },
        }
    )
    # What publishing wrote on other items of a name: a code's of a term, the service a role's
    # column is of and what the role is called, a relation's of its columns.
    seen = relations_as_seen(roles_as_seen(labelled_as_seen(seen)))
    # A field a newer release wrote is kept for those who read everything; here it is
    # not decided, so it is not shown.
    seen = _known_only(seen)
    kept_names = columns_kept(snapshot, seen)
    seen = _choices_seen(_called_as_seen(seen, kept_names))
    if held is not None:
        seen = rows_kept(seen, held)
    for table in seen.tables:
        table._month_clock_hidden = table.id in hidden_clocks
    seen._source_context = None
    seen._row_rules = _rules_seen(snapshot, {t.id: t for t in tables})
    seen._row_view = held
    seen._columns_kept = kept_names
    seen._metrics_decided = metrics_decided(snapshot)
    if not for_display:
        seen._withheld_defaults = withheld(snapshot, seen)
    # One person's view: nothing measured on it is shared (value_probe's kept answers).
    seen._scoped = True
    return seen


def _meaning_seen(
    meaning: Meaning, scope: DataScope, linked: Collection[str], members: Collection[str]
) -> Meaning:
    """The meaning without the broader one they see no item of, without the items of it that
    are not among `members`, and without where a document they may not read says what it was
    decided on (document:<id>#...). Decided on such a document, beside anything else, its words
    may be the document's: it links their items still, in none of them."""
    decided_on = meaning.decision.evidence
    evidence = [e for e in decided_on if scope.reads_source(e)]
    decided = {k: v for k, v in meaning.decision.definitions.items() if k in members}
    words = {"labels": {}, "alt_labels": {}, "definition": "", "scope_note": "", "services": []}
    return meaning.model_copy(
        update={
            **({} if len(evidence) == len(decided_on) else words),
            "broader": meaning.broader if meaning.broader in linked else None,
            "decision": meaning.decision.model_copy(
                update={"evidence": evidence, "definitions": decided}
            ),
        }
    )


def _called_as_seen(seen: KnowledgeSnapshot, kept: ColumnsKept) -> KnowledgeSnapshot:
    """The view without the other names of its items that are what a column kept from the person
    is called (ColumnsKept.names_one). An item keeps the rest of its names, and what a sentence
    says of it is left as it is."""
    if not kept.names and not kept.fields:
        return seen

    def theirs(names: list[str]) -> list[str]:
        return [name for name in names if not kept.names_one(name)]

    def called[T: BaseModel](item: T) -> T:
        told: dict[str, Any] = {}
        if names := getattr(item, "synonyms", None):
            told["synonyms"] = theirs(names)
        if aliases := getattr(item, "alt_labels", None):
            told["alt_labels"] = {language: theirs(names) for language, names in aliases.items()}
        if forms := getattr(item, "i18n", None):
            told["i18n"] = {language: called(form) for language, form in forms.items()}
        same = all(getattr(item, name) == now for name, now in told.items())
        return item if same else item.model_copy(update=told)

    named = ("metrics", "concepts", "terms", "meanings", "individuals")
    update: dict[str, Any] = {name: [*map(called, getattr(seen, name))] for name in named}
    update["tables"] = [
        called(t).model_copy(update={"columns": [*map(called, t.columns)]}) for t in seen.tables
    ]
    return seen.model_copy(update=update)


def _choices_seen(seen: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The view with each word that names several metrics as it is one to the person: a choice
    between those it names in the words they see. One left of them is no choice to ask about."""
    if not seen.name_collisions:
        return seen
    by_id = {t.id: t for t in seen.tables}
    called = {m.id: figure_names(m, by_id) for m in seen.metrics}
    choices = [
        c.model_copy(update={"metrics": theirs})
        for c in seen.name_collisions
        if len(theirs := [i for i in c.metrics if i in called and c.word in called[i]]) > 1
    ]
    return seen.model_copy(update={"name_collisions": choices})


def _known_only(value):
    """`value` without the fields its models do not know, however deep."""
    if isinstance(value, list):
        return [_known_only(v) for v in value]
    if not isinstance(value, BaseModel):
        return value
    return type(value).model_construct(
        _fields_set=value.model_fields_set & set(type(value).model_fields),
        **{name: _known_only(getattr(value, name)) for name in type(value).model_fields},
    )


def _rules_seen(whole: KnowledgeSnapshot, seen: dict[str, TableKnowledge]) -> dict[str, TableRules]:
    """Each table's row rules, worked out on the whole knowledge: a rule stays a rule
    for a person kept from its column or its parent table, and says it is hidden."""

    def shows(table_id: str, *columns: str) -> bool:
        table = seen.get(table_id)
        return table is not None and set(columns) <= {c.name for c in table.columns}

    def marked(i: Inherited) -> Inherited:
        """Hidden when any table, key or marking the check reads is kept from them."""
        read = True
        for join in (*i.joins, *i.partners):
            aligned = list(join.aligned_on or ())
            child = [c for c, _ in join.pairs] + aligned[:1]
            parent = [p for _, p in join.pairs] + [c for c, _ in join.parent_conditions]
            parent += aligned[1:]
            read = read and shows(join.child_table, *child) and shows(join.parent_table, *parent)
        for t in i.marks:
            read = read and shows(t.id, *(c.name for c in entity_rules(t)))
        return replace(i, hidden=not read)

    found = {}
    # Every table's rules over one entity graph, not one graph a table.
    ruled = with_row_rules(whole)
    for table in whole.tables:
        if table.id not in seen:
            continue
        rules = row_rules(ruled, table)
        own = tuple((c, not shows(table.id, c.name)) for c, _ in rules.own)
        inherited = tuple(marked(i) for i in rules.inherited)
        found[table.id] = TableRules(own, inherited)
    return found
