"""A figure of an entity counted at another grain than the entity's: read off the SQL the
model wrote by the tables' measured keys and the listed joins, never by the question's
words. Three shapes, each sent back to the writer once (direct.answer_directly):

- `repeating`: rows grouped by a column of a table that was counted, as a candidate of
  its identity, to repeat across its rows (counted_not_unique), is none of its keys, and
  carries no listed join to a unique key, while a listed join reaches a unique key that
  does identify them (a code several records share grouped as if it were the robot's id).
  Only where the column is the entity's identifier the answer shows (its asked output
  says an id was asked) or is shown not at all: a breakdown by an attribute the question
  asks to see (a country, a category) is never this, and was never counted as an identity.
- `repeated`: a sum or an average of one table's own values in a query level that joins
  rows the listed joins repeat each of its rows by (a child of its own, a child of its
  parent) and no group key holds still: each row counted once per row of the other.
- `elsewhere`: a figure a definition in hand puts on one table's columns (the writer's
  told part: its output and its columns) computed as an aggregate over the rows of other
  tables joined to it, or over its rows repeated by such a join: the figure of the
  table's own rows, read from them.

Nothing is said where the keys or the joins are not known (not counted, not listed), nor
where the SQL cannot be bound to the catalog's columns (its run says why).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from core.knowledge.identifiers import physical_ids
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.asked_outputs import AskedOutput
from core.query.sql_reads import _conjuncts, _origin
from core.query.told_parts import Told, ToldPart

# What marks a writer's retry as one for an entity counted at another grain (repair): its
# SQL was not run, and is not said to have failed.
GRAIN_SAID = "[grain.unheld] "

# The aggregates a row met twice changes as a figure of its values; a count of a joined
# table's rows by a parent's column is how SQL counts the children, and is not read here.
_REPEATED = (exp.Sum, exp.Avg)

Kind = Literal["repeating", "repeated", "elsewhere"]


@dataclass(frozen=True)
class Grain:
    """One figure at another grain than its entity's, and what the writer is told of it."""

    kind: Kind
    said: str


@dataclass(frozen=True)
class _Bound:
    levels: list[Scope]
    known: dict[str, str]  # database.table (lower) -> table id
    tables: dict[str, TableKnowledge]
    joins: list[JoinKnowledge]


def unheld(
    snapshot: KnowledgeSnapshot,
    sql: str,
    outputs: Sequence[AskedOutput] = (),
    told: Sequence[Told] = (),
    parts: Sequence[ToldPart] = (),
) -> list[Grain]:
    """Each figure of `sql` counted at another grain than its entity's (module docstring),
    in the order found, each once. `outputs`: the writer's record of what was asked to be
    shown; `told`: the definitions in hand; `parts`: the writer's told parts, those quoting
    none of them not read (told_parts.unheld). [] when the SQL cannot be bound."""
    bound = _bind(snapshot, sql)
    if bound is None:
        return []
    words = [_flat(t.words) for t in told]
    parts = [p for p in parts if (q := _flat(p.quote)) and any(q in w for w in words)]
    found: list[Grain] = []
    for grain in (
        *_repeating(bound, outputs),
        *_repeated(bound),
        *_elsewhere(bound, parts),
    ):
        if grain not in found:
            found.append(grain)
    return found


def repair(found: Sequence[Grain]) -> str:
    """What the writer is told when its SQL counts a figure at another grain."""
    return (
        GRAIN_SAID
        + "SQL이 개체의 수치를 개체와 다른 행 단위로 셉니다(측정된 키와 목록의 조인으로 읽음):\n"
        + "\n".join(f"- {g.said}" for g in found)
        + "\n개체마다 한 행이 되도록 고쳐 다시 쓰세요. 질문이나 정의가 정말 그 행 단위를 "
        "말한 것이면 그대로 두고 reason에 그 이유를 적으세요."
    )


def _flat(text: str) -> str:
    return " ".join(text.casefold().split())


def _bind(snapshot: KnowledgeSnapshot, sql: str) -> _Bound | None:
    known = physical_ids(snapshot)
    tables = {t.id: t for t in snapshot.tables}
    schema: dict[str, dict[str, dict[str, str]]] = {}
    for physical, table_id in known.items():
        database, name = physical.split(".", 1)
        columns = {c.name.lower(): "VARCHAR" for c in tables[table_id].columns}
        schema.setdefault(database, {})[name] = columns
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
        if not isinstance(tree, exp.Query):
            return None
        qualified = qualify(
            tree,
            schema=schema,
            dialect="trino",
            validate_qualify_columns=False,
            quote_identifiers=False,
            identify=False,
        )
        levels = list(traverse_scope(qualified))
    except SqlglotError, KeyError, ValueError:
        return None
    joins = [j for j in snapshot.joins if j.child_table in tables and j.parent_table in tables]
    return _Bound(levels, known, tables, joins)


def _base(bound: _Bound, level: Scope) -> dict[str, TableKnowledge]:
    """The level's own sources that are tables of the catalog, by alias."""
    found = {}
    for alias, source in level.sources.items():
        if isinstance(source, exp.Table):
            table_id = bound.known.get(f"{source.db}.{source.name}".lower())
            if table_id is not None:
                found[alias] = bound.tables[table_id]
    return found


def _traced(bound: _Bound, level: Scope, column: exp.Column) -> tuple[TableKnowledge, str] | None:
    """The catalog table and column `column` reads as it is (sql_reads._origin)."""
    origin = _origin(level, column, bound.known)
    if origin is None:
        return None
    table_id, name = origin.rsplit(".", 1)
    table = bound.tables.get(table_id)
    return (table, name) if table is not None else None


# What a stored value is shown through and stays the one it is.
_THROUGH = (exp.Paren, exp.Cast, exp.TryCast)


def _shown(bound: _Bound) -> list[tuple[str, tuple[TableKnowledge, str] | None]]:
    """Each output of the statement: its name, and the catalog column it shows as it is stored."""
    found = []
    for output in root.expressions if (root := _root(bound)) is not None else ():
        value = output.unalias()
        while isinstance(value, _THROUGH):
            value = value.this
        plain = isinstance(value, exp.Column)
        origin = _traced(bound, bound.levels[-1], value) if plain else None
        found.append((output.alias_or_name, origin))
    return found


def _names(table: TableKnowledge) -> str:
    return table.label or table.name


def _same(a: Iterable[str], b: Iterable[str]) -> bool:
    return [x.lower() for x in a] == [x.lower() for x in b]


def _unique_parent(bound: _Bound, join: JoinKnowledge) -> bool:
    """Whether a listed join reaches a key of its parent measured unique."""
    if join.parent_unique is not None:
        return join.parent_unique
    parent = bound.tables[join.parent_table]
    return parent.key_verified and _same([p for _, p in join.pairs], parent.key_columns)


def _root(bound: _Bound) -> exp.Select | None:
    root = bound.levels[-1].expression if bound.levels else None
    return root if isinstance(root, exp.Select) else None


# --- repeating: grouped by a column that repeats ---------------------------------------


def _repeats(table: TableKnowledge, column: str) -> bool:
    """Counted, as a candidate of the table's identity, to repeat across its rows, and none
    of its keys (its verified key, a set counted unique)."""
    name = column.lower()
    if not table.key_verified or not table.key_columns:
        return False
    if name in {k.lower() for k in table.key_columns}:
        return False
    if any(_same(u, [column]) for u in table.unique_sets):
        return False
    return any(_same(u, [column]) for u in table.counted_not_unique)


def _carries_key(bound: _Bound, table: TableKnowledge, column: str) -> bool:
    """Whether a listed join carries the column to a unique key, or reads it as one."""
    name = column.lower()
    for join in bound.joins:
        child = join.child_table == table.id and name in {c.lower() for c, _ in join.pairs}
        if child and _unique_parent(bound, join):
            return True
        if join.parent_table == table.id and name in {p.lower() for _, p in join.pairs}:
            return True
    return False


def _shown_as(bound: _Bound, table: TableKnowledge, column: str) -> list[str]:
    """The names of the outermost outputs that show the column as it is."""
    root = _root(bound)
    if root is None:
        return []
    shown = []
    for projection in root.expressions:
        inner = projection.this if isinstance(projection, exp.Alias) else projection
        if not isinstance(inner, exp.Column):
            continue
        traced = _traced(bound, bound.levels[-1], inner)
        if traced and traced[0].id == table.id and traced[1].lower() == column.lower():
            shown.append(projection.alias_or_name)
    return shown


def _as_identifier(outputs: Sequence[AskedOutput], shown: list[str]) -> bool:
    """Shown as the entity's identifier: an asked output naming one of the outputs, an id
    asked as such; or not shown at all (the rows are grouped by it, no attribute shown)."""
    if not shown:
        return True
    names = {s.casefold() for s in shown}
    return any(o.identifier and o.column.strip().casefold() in names for o in outputs)


def _neighbours(bound: _Bound, table_id: str) -> set[str]:
    return {
        other
        for j in bound.joins
        for one, other in ((j.child_table, j.parent_table), (j.parent_table, j.child_table))
        if one == table_id
    } | {table_id}


def _keys_to_group_by(bound: _Bound, level: Scope, table: TableKnowledge) -> list[str]:
    """The listed joins of the level's tables that carry a unique key of the grouped table
    or of a table joined to it: the columns the entity is grouped by instead."""
    near = _neighbours(bound, table.id)
    found = []
    for source in dict.fromkeys(t.id for t in _base(bound, level).values()):
        for join in bound.joins:
            if join.child_table != source or join.parent_table not in near:
                continue
            if not _unique_parent(bound, join):
                continue
            child, parent = bound.tables[join.child_table], bound.tables[join.parent_table]
            carried = (
                f"{child.name}.{', '.join(c for c, _ in join.pairs)} → "
                f"{parent.name}.{', '.join(p for _, p in join.pairs)}"
            )
            if carried not in found:
                found.append(carried)
    return found


def _repeating(bound: _Bound, outputs: Sequence[AskedOutput]) -> list[Grain]:
    found = []
    for level in bound.levels:
        select = level.expression
        if not isinstance(select, exp.Select) or not select.args.get("group"):
            continue
        group = [
            traced
            for key in select.args["group"].expressions
            if isinstance(key, exp.Column) and (traced := _traced(bound, level, key))
        ]
        held = {(t.id, c.lower()) for t, c in group}
        for table, column in group:
            if not _repeats(table, column) or _carries_key(bound, table, column):
                continue
            if all((table.id, k.lower()) in held for k in table.key_columns):
                continue  # grouped by its key too: the column is shown beside it
            if not _as_identifier(outputs, _shown_as(bound, table, column)):
                continue
            keys = _keys_to_group_by(bound, level, table)
            if not keys:
                continue
            found.append(
                Grain(
                    "repeating",
                    f"{table.name}.{column}로 묶었지만 {column}은(는) {_names(table)}의 키가 "
                    f"아니고 행마다 되풀이된다고 측정됐습니다(키: {', '.join(table.key_columns)}). "
                    "한 묶음에 여러 개체가 섞입니다. 개체는 목록의 조인이 유일한 키로 잇는 "
                    f"컬럼으로 묶으세요: {'; '.join(keys)}",
                )
            )
    return found


# --- repeated: one table's values summed over rows that repeat them --------------------


@dataclass(frozen=True)
class _Edge:
    child: str  # alias
    parent: str
    join: JoinKnowledge


def _edges(bound: _Bound, level: Scope, base: dict[str, TableKnowledge]) -> list[_Edge]:
    """The listed joins the level's ON and WHERE equalities make between its tables: every
    pair of the join's columns equal between the two aliases."""
    select = level.expression
    conditions = [j.args.get("on") for j in select.args.get("joins") or []]
    where = select.args.get("where")
    conditions.append(where.this if isinstance(where, exp.Where) else None)
    equal: set[tuple[str, str, str, str]] = set()
    for condition in conditions:
        for part in _conjuncts(condition):
            if not (
                isinstance(part, exp.EQ)
                and isinstance(part.this, exp.Column)
                and isinstance(part.expression, exp.Column)
            ):
                continue
            a, b = part.this, part.expression
            if a.table in base and b.table in base and a.table != b.table:
                equal.add((a.table, a.name.lower(), b.table, b.name.lower()))
                equal.add((b.table, b.name.lower(), a.table, a.name.lower()))
    edges = []
    for child, child_table in base.items():
        for parent, parent_table in base.items():
            if child == parent:
                continue
            for join in bound.joins:
                if join.child_table != child_table.id or join.parent_table != parent_table.id:
                    continue
                if all((child, c.lower(), parent, p.lower()) in equal for c, p in join.pairs):
                    edges.append(_Edge(child, parent, join))
    return edges


def _held(edges: list[_Edge], rows: set[str]) -> set[str]:
    """The aliases one of `rows` meets once at most: its parents, and through a one-to-one
    join its child too, again from those (repeated_values._Pattern.held)."""
    held = set(rows)
    grown = True
    while grown:
        grown = False
        for e in edges:
            if e.child in held and e.parent not in held:
                held.add(e.parent)
                grown = True
            elif e.parent in held and e.child not in held and e.join.cardinality == "1:1":
                held.add(e.child)
                grown = True
    return held


def _reached(edges: list[_Edge], rows: set[str]) -> set[str]:
    reached = set(rows)
    grown = True
    while grown:
        grown = False
        for e in edges:
            if (e.child in reached) != (e.parent in reached):
                reached |= {e.child, e.parent}
                grown = True
    return reached


def _own_aggregates(level: Scope) -> list[exp.AggFunc]:
    """The aggregates of the level's own select list: not a window's, not a subquery's."""
    select = level.expression
    return [agg for projection in select.expressions for agg in _aggregates_in(projection, select)]


def _aggregates_in(expression: exp.Expression, select: exp.Expression) -> list[exp.AggFunc]:
    """The aggregates of `expression` that group `select`'s rows: not a window's (it
    groups none), not a subquery's (its rows are its own)."""
    return [
        agg
        for agg in expression.find_all(exp.AggFunc)
        if agg.find_ancestor(exp.Window, exp.Select) is select
    ]


def _distinct(agg: exp.AggFunc) -> bool:
    return isinstance(agg.this, exp.Distinct)


def _group_aliases(level: Scope, base: dict[str, TableKnowledge]) -> dict[str, set[str]]:
    """The group keys' columns, by the alias of the level's table they are of."""
    group = level.expression.args.get("group")
    found: dict[str, set[str]] = {}
    for key in group.expressions if group else []:
        for column in key.find_all(exp.Column):
            if column.table in base:
                found.setdefault(column.table, set()).add(column.name.lower())
    return found


def _repeating_rows(
    level: Scope, base: dict[str, TableKnowledge], edges: list[_Edge], rows: set[str]
) -> set[str]:
    """The aliases of the level whose rows repeat each of `rows`' rows, no group key
    holding them still."""
    keys = set(_group_aliases(level, base))
    held = _held(edges, rows | keys)
    return _reached(edges, held) - held


def _repeated(bound: _Bound) -> list[Grain]:
    found = []
    for level in bound.levels:
        if not isinstance(level.expression, exp.Select):
            continue
        base = _base(bound, level)
        if len(base) < 2:
            continue
        edges = _edges(bound, level, base)
        if not edges:
            continue
        grouped = _group_aliases(level, base)
        for agg in _own_aggregates(level):
            if not isinstance(agg, _REPEATED) or _distinct(agg):
                continue
            columns = list(agg.find_all(exp.Column))
            rows = {c.table for c in columns}
            if not columns or not rows <= set(base) or len(rows) != 1:
                continue
            [alias] = rows
            own = base[alias]
            key = {k.lower() for k in own.key_columns} if own.key_verified else set()
            if isinstance(agg, exp.Avg) and key and key <= grouped.get(alias, set()):
                continue  # each row its own group: its average is its value, repeated or not
            repeating = _repeating_rows(level, base, edges, rows)
            if not repeating:
                continue
            others = ", ".join(sorted({_names(base[a]) for a in repeating}))
            found.append(
                Grain(
                    "repeated",
                    f"{agg.sql(dialect='trino')}은(는) {_names(own)}의 값만 집계하는데, 조인이 "
                    f"{_names(own)}의 행 하나를 {others}의 행마다 되풀이합니다: 행이 {others} "
                    f"행 수만큼 세어집니다. {_names(own)}의 값은 {_names(own)}의 행에서 한 번씩 "
                    f"집계하고, {others}의 값은 따로 집계한 뒤 이으세요.",
                )
            )
    return found


# --- elsewhere: a told figure of one table counted over other rows ---------------------


def _told_table(bound: _Bound, part: ToldPart) -> TableKnowledge | None:
    """The one table of those the SQL reads that holds every column the part reads."""
    read = {t.id: t for level in bound.levels for t in _base(bound, level).values()}
    holders: set[str] | None = None
    for named in part.columns:
        head, _, name = named.rpartition(".")
        held = {
            t.id
            for t in read.values()
            if name.lower() in {c.name.lower() for c in t.columns}
            and (not head or head.rsplit(".", 1)[-1].lower() == t.name.lower())
        }
        holders = held if holders is None else holders & held
    if not holders or len(holders) != 1:
        return None
    return read[next(iter(holders))]


def _aggregates_of(
    bound: _Bound, level: Scope, expression: exp.Expression, seen: set[int]
) -> list[tuple[Scope, exp.AggFunc]]:
    """The aggregates an output is made of: its own, and those of the levels the columns it
    reads are computed in (a CTE's, a subquery's), through their outputs of that name."""
    if id(expression) in seen:
        return []
    seen.add(id(expression))
    found = [(level, agg) for agg in _aggregates_in(expression, level.expression)]
    for column in expression.find_all(exp.Column):
        source = level.sources.get(column.table)
        if not isinstance(source, Scope) or not isinstance(source.expression, exp.Select):
            continue
        for projection in source.expression.expressions:
            if projection.alias_or_name.lower() == column.name.lower():
                inner = projection.this if isinstance(projection, exp.Alias) else projection
                found += _aggregates_of(bound, source, inner, seen)
    return found


def _joined(bound: _Bound, tables: set[str], target: str) -> bool:
    """Whether the listed joins tie one of `tables` to `target`, through those tables."""
    reached = set(tables)
    grown = True
    while grown:
        grown = False
        for j in bound.joins:
            for one, other in ((j.child_table, j.parent_table), (j.parent_table, j.child_table)):
                if one in reached and other not in reached:
                    if other == target:
                        return True
                    if other in tables:
                        reached.add(other)
                        grown = True
    return False


def _elsewhere(bound: _Bound, parts: Sequence[ToldPart]) -> list[Grain]:
    root = _root(bound)
    if root is None:
        return []
    found = []
    for part in parts:
        if not part.applied or not part.output.strip() or not part.columns:
            continue
        own = _told_table(bound, part)
        if own is None:
            continue
        wanted = part.output.strip().casefold()
        projection = next(
            (p for p in root.expressions if p.alias_or_name.casefold() == wanted), None
        )
        if projection is None:
            continue
        for level, agg in _aggregates_of(bound, bound.levels[-1], projection, set()):
            base = _base(bound, level)
            ids = {t.id for t in base.values()}
            if not ids:
                continue
            if own.id not in ids:
                if not _joined(bound, ids, own.id):
                    continue
                counted = ", ".join(sorted({_names(t) for t in base.values()}))
            else:
                if _distinct(agg) or not isinstance(agg, (*_REPEATED, exp.Count)):
                    continue
                aliases = {a for a, t in base.items() if t.id == own.id}
                repeating = _repeating_rows(level, base, _edges(bound, level, base), aliases)
                if not repeating:
                    continue
                counted = ", ".join(sorted({_names(base[a]) for a in repeating}))
            found.append(
                Grain(
                    "elsewhere",
                    f"'{part.output}': 정의의 컬럼({', '.join(part.columns)})은 모두 "
                    f"{_names(own)}의 것인데, {agg.sql(dialect='trino')}이(가) {counted}의 "
                    f"행으로 셉니다. 이 수치는 {_names(own)}의 행에서 그 행의 값으로 계산하세요.",
                )
            )
            break
    return found
