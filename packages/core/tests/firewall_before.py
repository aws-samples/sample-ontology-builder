"""The firewall as it was before its table set moved onto `reads` (14c4195), kept as a
test-only oracle for one release: test_firewall_reads checks the moved one reads every
recorded query the same way. Delete it with that check in the release after."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from knoria_core.query.firewall import EVERYTHING, DataScope, Refused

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
    source_tables: Mapping[str, Iterable[str]],
    scope: DataScope = EVERYTHING,
) -> set[str]:
    """The tables `sql` reads (database.table), or Refused.

    `source_tables`: the tables of the source it runs on and their columns, as the
    knowledge holds them (`source_columns`). Names are compared the way Athena reads
    them: without regard to case, quoted or not.
    """
    statement = _parse(sql)
    known = {t.lower(): t for t in source_tables}
    columns = {t: {c.lower() for c in cs} for t, cs in source_tables.items()}
    ctes = {cte.alias_or_name.lower() for cte in statement.find_all(exp.CTE)}
    read: set[str] = set()
    for table in statement.find_all(exp.Table):
        if table.name.lower() in ctes and not table.db:
            continue
        read.add(_base(table, known, scope))
    _check_columns(statement, known, columns, scope)
    _check_bound(statement, known, columns, scope)
    _check_shadowing(statement)
    return read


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
) -> None:
    """The same question asked a second way: sqlglot binds every column to the relation
    it reads (qualify, over the knowledge's columns), and a denied one bound to a table
    is refused, as is a name it cannot bind. Each check has caught what the other let
    through; a query runs only when both find nothing."""
    schema: dict[str, dict[str, dict[str, str]]] = {}
    for table, names in columns.items():
        database, name = table.split(".", 1)
        schema.setdefault(database, {})[name] = {c: "VARCHAR" for c in names}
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
