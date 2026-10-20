"""Mandatory scan predicates, generated from the same approved rules as the compiler."""

from collections.abc import Iterator
from typing import Any, cast

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope

from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import (
    condition,
    execution_tables,
    inherited_exclusion_conditions,
    row_rules,
    rule_scope,
    with_row_rules,
)
from core.query.evaluate import read_only_tables
from core.query.execution_trace import fingerprint
from core.query.firewall import Refused, guard_sql, source_columns
from core.sqltree import Names, all_of
from core.sqltree import column as sql_column


class _CompiledSql(str):
    """An in-process capability; JSON/SQL text cannot create a compiler proof."""

    proof: str
    source_id: str


def has_row_policies(snapshot: KnowledgeSnapshot) -> bool:
    if snapshot._row_rules is not None:
        return any(r.own or r.inherited for r in snapshot._row_rules.values())
    return any(c.excludes_rows_when is not None for table in snapshot.tables for c in table.columns)


def _policy_key(snapshot: KnowledgeSnapshot, sql: str, source_id: str) -> str:
    snapshot = with_row_rules(snapshot)
    tables = {
        f"{t.database}.{t.name}".casefold(): t
        for t in execution_tables(snapshot).values()
        if t.source_id == source_id
    }

    def markings(table: TableKnowledge) -> list[Any]:
        return [
            (c.name, c.type, c.role, c.excludes_rows_when, c.exclusion_scope)
            for c in table.columns
            if c.excludes_rows_when is not None
        ]

    required = []
    for name in sorted(t.casefold() for t in read_only_tables(sql)):
        if name not in tables:
            continue
        table = tables[name]
        rules = row_rules(snapshot, table)
        required.append(
            (
                name,
                table.role,
                table.key_columns,
                [
                    (c.name, c.type, c.excludes_rows_when, c.exclusion_scope, hidden)
                    for c, hidden in rules.own
                ],
                [
                    (
                        rule.hidden,
                        [
                            (
                                j.child_table,
                                j.parent_table,
                                j.pairs,
                                j.parent_conditions,
                                j.aligned_on,
                            )
                            for j in (*rule.joins, *rule.partners)
                        ],
                        [(t.id, t.role, t.key_columns, markings(t)) for t in rule.marks],
                    )
                    for rule in rules.inherited
                ],
            )
        )
    return fingerprint([snapshot.project_id, snapshot.version, source_id, str(sql), required])


def certified_sql(snapshot: KnowledgeSnapshot, sql: str, base_table: str) -> str:
    """Only compiler-validated host paths call this, after their plan invariants pass."""
    if not has_row_policies(snapshot):
        return sql
    result = _CompiledSql(sql)
    result.source_id = snapshot.table(base_table).source_id
    result.proof = _policy_key(snapshot, sql, result.source_id)
    return result


def _parts(node: exp.Expr | None) -> list[exp.Expr]:
    if isinstance(node, exp.Paren):
        return _parts(node.this)
    if isinstance(node, exp.And):
        return [*_parts(node.this), *_parts(node.expression)]
    return [] if node is None else [node]


def _key(node: Any) -> Any:
    if isinstance(node, exp.Paren):
        return _key(node.this)
    if isinstance(node, exp.Alias) and isinstance(node.this, exp.Literal):
        return _key(node.this)
    if isinstance(node, exp.And):
        return ("and", tuple(sorted((_key(p) for p in _parts(node)), key=repr)))
    if isinstance(node, exp.Or):
        return ("or", tuple(sorted((_key(p) for p in node.flatten()), key=repr)))
    if isinstance(node, exp.EQ | exp.NEQ):
        return (node.key, tuple(sorted((_key(node.this), _key(node.expression)), key=repr)))
    if isinstance(node, exp.Expr):
        return (
            node.key,
            tuple(
                (k, _key(v))
                for k, v in sorted(node.args.items())
                if v is not None and k != "comments"
            ),
        )
    if isinstance(node, list):
        return tuple(_key(v) for v in node)
    return node


def _predicate_key(node: exp.Expr, outer: str, bare: bool) -> Any:
    node = node.copy()
    aliases = {outer.casefold(): "_row"}
    for source in node.find_all(exp.Table):
        name = source.alias_or_name.casefold()
        if name in aliases:
            return None  # do not guess through a shadowed correlation
        aliases[name] = f"_inner{len(aliases)}"
        source.set("alias", exp.TableAlias(this=exp.to_identifier(aliases[name])))
    for column in node.find_all(exp.Column):
        name = column.table.casefold()
        if name in aliases:
            column.set("table", exp.to_identifier(aliases[name]))
            column.set("db", None)
            column.set("catalog", None)
        elif not name and bare and column.find_ancestor(exp.Select) is None:
            column.set("table", exp.to_identifier("_row"))
    for identifier in node.find_all(exp.Identifier):
        identifier.set("this", identifier.name.casefold())
        identifier.set("quoted", False)
    return _key(node)


class _RuleNames(Names):
    def __init__(self, outer: str) -> None:
        super().__init__()
        self.outer = outer.casefold()

    def __call__(self, prefix: str) -> str:
        value = super().__call__(prefix)
        return super().__call__(prefix) if value.casefold() == self.outer else value


def _predicates(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str, lookup: bool = False
) -> list[exp.Expr]:
    names = _RuleNames(alias)
    if any(
        t.source_id != table.source_id
        for rule in row_rules(snapshot, table).inherited
        for t in (*rule.read, *rule.marks, rule.parent)
    ):
        raise Refused("다른 소스의 제외 규칙은 한 소스의 SQL로 적용하지 않습니다.")
    return [
        *[
            condition(table, c.name, "!=", c.excludes_rows_when, sql_column(alias, c.name), c)
            for c, _ in row_rules(snapshot, table).own
            if c.excludes_rows_when is not None and (not lookup or rule_scope(table, c) != "row")
        ],
        *inherited_exclusion_conditions(snapshot, table, alias, names),
    ]


def _scan_roles(tree: exp.Expr) -> tuple[dict[int, set[bool]], set[int], set[int]]:
    """Follow CTE/derived-table uses so a lookup stays a lookup through an identity view."""
    roles: dict[int, set[bool]] = {}
    joined_measures: set[int] = set()
    conflicts: set[int] = set()
    seen: set[tuple[int, bool, frozenset[tuple[int, bool]], frozenset[str] | None]] = set()

    def visit(
        scope: Scope,
        lookup: bool,
        assigned: dict[int, bool] | None = None,
        outputs: frozenset[str] | None = None,
    ) -> None:
        query = scope.expression
        if outputs is not None and isinstance(query, exp.SetOperation):
            # The set's ORDER/LIMIT consumes output slots independently of its
            # caller's projection. Include them before translating branch names.
            order = query.args.get("order")
            if order is not None:
                outputs |= frozenset(
                    column.name.casefold()
                    for column in order.find_all(exp.Column)
                    if column.find_ancestor(exp.Query) is query
                )
        aggregates = _local_aggregates(scope)
        reducing = bool(aggregates)
        aggregates.extend(_used_window_aggregates(scope, outputs))
        if aggregates:
            local, ambiguous, incompatible = _aggregate_roles(scope, aggregates)
            if assigned is not None and not reducing:
                # Neither consumer's row exclusion may change the other's
                # population. Record disagreements in both directions before
                # combining requirements. _missing refuses affected row-scoped
                # policies even when the SQL already contains their predicates.
                conflicts.update(
                    table
                    for table, lookup_only in assigned.items()
                    if table in local and lookup_only != local[table]
                )
                # Combining requirements is usable only when no row-scoped
                # policy is affected by a recorded stage conflict.
                assigned = {
                    table: assigned.get(table, True) and local.get(table, True)
                    for table in assigned.keys() | local.keys()
                }
            else:
                assigned = local
            joined_measures.update(ambiguous)
            conflicts.update(incompatible)
            lookup = False
        key = id(scope), lookup, frozenset((assigned or {}).items()), outputs
        if key in seen:
            return
        seen.add(key)
        if isinstance(query, exp.Select):
            root = query.args.get("from_")
            root_alias = root.this.alias_or_name if root is not None else ""
            for alias, (_, source) in scope.selected_sources.items():
                as_lookup = lookup or alias != root_alias
                if isinstance(source, Scope):
                    used = frozenset(c.name.casefold() for c in scope.columns if c.table == alias)
                    visit(source, as_lookup, assigned, used)
                elif isinstance(source, exp.Table):
                    roles.setdefault(id(source), set()).add(
                        (assigned or {}).get(id(source), bool(as_lookup))
                    )
        for child in scope.set_operation_scopes:
            branch_outputs = outputs
            if outputs is not None:
                # Set operations name their result from the first branch; other
                # branches expose the same slots under their own output names.
                if not isinstance(query, exp.Query) or not isinstance(child.expression, exp.Query):
                    raise Refused("[rows.policy_context] 집계 출력의 위치를 확인하지 못했습니다.")
                names = [name.casefold() for name in query.named_selects]
                branch_names = child.expression.named_selects
                if not outputs.issubset(names) or len(branch_names) != len(names):
                    raise Refused("[rows.policy_context] 집계 출력의 위치를 확인하지 못했습니다.")
                branch_outputs = frozenset(
                    branch_names[position].casefold()
                    for position, name in enumerate(names)
                    if name in outputs
                )
            visit(child, lookup, assigned, branch_outputs)
        for child in scope.subquery_scopes:
            visit(child, False)

    scope = build_scope(tree)
    if scope is not None:
        visit(scope, False)
    return roles, joined_measures, conflicts


def _window_aggregate(aggregate: exp.AggFunc, query: exp.Expr) -> bool:
    parent = aggregate.parent
    while parent is not None and parent is not query:
        if isinstance(parent, exp.AggFunc):
            return False  # SUM(SUM(x)) OVER: the inner SUM reduces rows
        if isinstance(parent, exp.Window):
            return True
        parent = parent.parent
    return False


def _local_aggregates(scope: Scope) -> list[exp.AggFunc]:
    return [
        a
        for a in scope.expression.find_all(exp.AggFunc)
        if a.find_ancestor(exp.Select) is scope.expression
        and not _window_aggregate(a, scope.expression)
    ]


def _used_window_aggregates(scope: Scope, outputs: frozenset[str] | None) -> list[exp.AggFunc]:
    """A window reads a population without forming a reducing boundary."""
    query = scope.expression
    if not isinstance(query, exp.Select):
        return []
    expressions = [
        p for p in query.selects if outputs is None or p.alias_or_name.casefold() in outputs
    ]
    expressions.extend(
        value for name in ("order", "qualify") if (value := query.args.get(name)) is not None
    )
    # ORDER BY may keep a SELECT alias after qualification. It consumes that
    # definition even when the caller projects only another output (ORDER/LIMIT).
    definitions = {p.alias_or_name.casefold(): p for p in query.selects}
    included = {id(expression) for expression in expressions}
    for expression in expressions:
        for column in expression.find_all(exp.Column):
            if column.table or column.find_ancestor(exp.Select) is not query:
                continue
            definition = definitions.get(column.name.casefold())
            if definition is not None and id(definition) not in included:
                expressions.append(definition)
                included.add(id(definition))
    return list(
        {
            id(a): a
            for expression in expressions
            for a in expression.find_all(exp.AggFunc)
            if a.find_ancestor(exp.Select) is query and _window_aggregate(a, query)
        }.values()
    )


def _inputs(source: Scope | exp.Table, seen: frozenset[int] = frozenset()) -> set[int]:
    if isinstance(source, exp.Table):
        return {id(source)}
    if id(source) in seen or _local_aggregates(source):
        return set()  # an already aggregated value has its own population
    seen = seen | {id(source)}
    if isinstance(source.expression, exp.SetOperation):
        return set().union(*(_inputs(s, seen) for s in source.set_operation_scopes))
    return set().union(
        *(
            _inputs(s, seen)
            for _, s in source.selected_sources.values()
            if isinstance(s, Scope | exp.Table)
        )
    )


def _origins(
    scope: Scope, column: exp.Column, trail: frozenset[tuple[int, str]] = frozenset()
) -> set[int]:
    """A bound output reference, through aliases, expressions and UNION positions."""
    at: Scope | None = scope
    while at is not None and column.table not in at.sources:
        at = at.parent
    if at is None:
        raise Refused("[rows.policy_context] 집계 컬럼의 원본을 확인하지 못했습니다.")
    source = at.sources[column.table]
    if isinstance(source, exp.Table):
        return {id(source)}
    if not isinstance(source, Scope):
        raise Refused("[rows.policy_context] 집계 컬럼의 원본을 확인하지 못했습니다.")
    return _output_origins(source, column.name, trail)


def _output_origins(scope: Scope, name: str, trail: frozenset[tuple[int, str]]) -> set[int]:
    key = id(scope), name.casefold()
    if key in trail:
        raise Refused("[rows.policy_context] 재귀 집계의 제외 범위를 확인하지 못했습니다.")
    if _local_aggregates(scope):
        return set()
    trail = trail | {key}
    query = scope.expression
    if isinstance(query, exp.SetOperation):
        names = [n.casefold() for n in query.named_selects]
        if name.casefold() not in names:
            raise Refused("[rows.policy_context] 집계 출력의 위치를 확인하지 못했습니다.")
        position = names.index(name.casefold())
        found = set()
        for branch in scope.set_operation_scopes:
            if not isinstance(branch.expression, exp.Query):
                raise Refused("[rows.policy_context] 집계 출력의 위치를 확인하지 못했습니다.")
            found.update(_output_origins(branch, branch.expression.named_selects[position], trail))
        return found
    if not isinstance(query, exp.Select):
        raise Refused("[rows.policy_context] 집계 컬럼의 원본을 확인하지 못했습니다.")
    projection = next(
        (p for p in query.selects if p.alias_or_name.casefold() == name.casefold()), None
    )
    if projection is None:
        raise Refused("[rows.policy_context] 집계 컬럼의 원본을 확인하지 못했습니다.")
    if any(isinstance(n, exp.Query) for n in projection.walk()):
        raise Refused("[rows.policy_context] 중첩 집계의 제외 범위를 확인하지 못했습니다.")
    return set().union(*(_origins(scope, c, trail) for c in projection.find_all(exp.Column)))


def _aggregate_roles(
    scope: Scope, aggregates: list[exp.AggFunc]
) -> tuple[dict[int, bool], set[int], set[int]]:
    """Each aggregate constrains this use of its input; it cannot erase another use."""
    inputs = set().union(
        *(
            _inputs(source)
            for _, source in scope.selected_sources.values()
            if isinstance(source, Scope | exp.Table)
        )
    )
    requirements: list[frozenset[int]] = []
    for aggregate in aggregates:
        measured: set[int] = set()
        for column in aggregate.find_all(exp.Column):
            measured.update(_origins(scope, column))
        # COUNT(*), COUNT(1), SUM(1), or a count of already aggregated values
        # still depends on this query's row population.
        requirements.append(frozenset(measured or inputs))
    measured = set().union(*requirements)
    names = {
        f"{t.db}.{t.name}".casefold()
        for t in scope.expression.find_all(exp.Table)
        if id(t) in measured
    }
    # CTE sources may lie outside the SELECT's expression.
    multiple = len(measured) > 1 and (len(names) != 1)
    conflict = measured - requirements[0].intersection(*requirements[1:])
    ambiguous = multiple and not _union_input(scope)
    return (
        {table: table not in measured for table in inputs},
        measured if ambiguous else set(),
        conflict,
    )


def _union_input(scope: Scope) -> bool:
    seen = set()
    while id(scope) not in seen:
        seen.add(id(scope))
        if isinstance(scope.expression, exp.SetOperation):
            return True
        if scope.expression.args.get("joins") or len(scope.selected_sources) != 1:
            return False
        source = next(iter(scope.selected_sources.values()))[1]
        if not isinstance(source, Scope):
            return False
        scope = source
    return False


def _bound_tree(snapshot: KnowledgeSnapshot, sql: str) -> exp.Expr:
    schema: dict[str, dict[str, dict[str, str]]] = {}
    for table in snapshot.tables:
        schema.setdefault(table.database, {})[table.name] = {
            c.name: "VARCHAR" for c in table.columns
        }
    try:
        return qualify(
            sqlglot.parse_one(sql, dialect="trino"),
            schema=cast(dict[str, object], schema),
            dialect="trino",
            validate_qualify_columns=True,
            expand_stars=True,
            quote_identifiers=False,
            identify=False,
        )
    except (sqlglot.errors.SqlglotError, KeyError, ValueError) as error:
        raise Refused("SQL의 컬럼 참조 범위를 확인하지 못했습니다.") from error


def _missing(
    snapshot: KnowledgeSnapshot, tree: exp.Expr
) -> Iterator[tuple[exp.Table, TableKnowledge, bool]]:
    tables = {f"{t.database}.{t.name}".casefold(): t for t in snapshot.tables}
    roles, joined_measures, conflicts = _scan_roles(tree)
    protected: set[int] = set()
    for source in tree.find_all(exp.Table):
        if id(source) in protected:
            continue
        table = tables.get(f"{source.db}.{source.name}".casefold())
        if table is None:
            continue
        rules = row_rules(snapshot, table)
        if rules.hidden:
            raise Refused("볼 수 없는 규칙이 있는 테이블은 직접 쓴 SQL로 읽지 않습니다.")
        uses = roles.get(id(source), {False})
        lookup = uses == {True}
        row_scoped = any(rule_scope(table, c) == "row" for c, _ in rules.own)
        if (id(source) in conflicts or len(uses) > 1) and row_scoped:
            raise Refused(
                "[rows.policy_context] 집계별 제외 범위를 검증하려면 질문으로 조회해 주세요."
            )
        expected = _predicates(snapshot, table, source.alias_or_name, lookup)
        if not expected:
            continue
        select = source.find_ancestor(exp.Select)
        where = select.args.get("where") if select is not None else None
        conjuncts = _parts(where.this if where is not None else None)
        bare = select is not None and not select.args.get("joins")
        observed = [(_predicate_key(part, source.alias_or_name, bare), part) for part in conjuncts]
        found = []
        for rule in expected:
            key = _predicate_key(rule, source.alias_or_name, False)
            match = next(
                (part for actual, part in observed if key is not None and actual == key), None
            )
            if match is None:
                break
            found.append(match)
        else:
            for part in found:
                protected.update(id(node) for node in part.walk())
            continue
        if id(source) in joined_measures and row_scoped:
            raise Refused(
                "[rows.policy_context] 집계별 제외 범위를 검증하려면 질문으로 조회해 주세요."
            )
        yield source, table, lookup


def require_row_policies(
    snapshot: KnowledgeSnapshot, sql: str, source_id: str | None = None
) -> None:
    if not has_row_policies(snapshot):
        return
    snapshot = with_row_rules(snapshot)
    if (
        isinstance(sql, _CompiledSql)
        and (source_id is None or source_id == sql.source_id)
        and sql.proof == _policy_key(snapshot, sql, sql.source_id)
    ):
        return
    if source_id is not None:
        snapshot = snapshot.model_copy(
            update={"tables": [t for t in snapshot.tables if t.source_id == source_id]}
        )
    if next(_missing(snapshot, _bound_tree(snapshot, sql)), None) is not None:
        raise Refused(
            "[rows.policy_missing] 필수 행 제외 규칙을 확인하지 못한 SQL은 실행하지 않습니다."
        )


def protect_row_policies(snapshot: KnowledgeSnapshot, sql: str) -> str:
    """Apply any missing rule before the table participates in joins or aggregates."""
    if not has_row_policies(snapshot):
        return sql
    snapshot = with_row_rules(snapshot)
    guard_sql(sql, source_columns(snapshot))
    tree = _bound_tree(snapshot, sql)
    missing = list(_missing(snapshot, tree))
    if not missing:
        return sql
    for source, table, lookup in missing:
        alias = "__policy_row"
        physical = source.copy()
        physical.set("alias", exp.TableAlias(this=exp.to_identifier(alias)))
        select = exp.select(*(exp.column(c.name, table=alias, quoted=True) for c in table.columns))
        select = select.from_(physical).where(all_of(_predicates(snapshot, table, alias, lookup)))
        source.replace(
            exp.Subquery(
                this=select,
                alias=exp.TableAlias(this=exp.to_identifier(source.alias_or_name, quoted=True)),
            )
        )
    result = tree.sql(dialect="trino")
    require_row_policies(snapshot, result)
    return result
