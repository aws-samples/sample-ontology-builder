"""What rows of the data one person may read (a member's row scope, beside the tables and
columns of their DataScope).

A rule is of a concept ("store = 3": the rows of every table holding the store's key alike
are those of store 3) or of one table by its own column ("rentals whose staff_id is 1").
Read where the person's knowledge is cut (firewall.visible) and where their SQL runs
(scoped_sql): every table a rule is of is read as the rows it keeps, whatever wrote the SQL
(the plan, Ontop, a model). A table whose rows refer to those, by a chain of N:1 joins (a
rental of a store's copy, a payment of its staff), is read as its rows each of those joins
keeps: a rental is store 3's when its copy is and its staff is, every path held at once,
so no reading of whose it is reads more than another would. One such table a join of more
than one column, or a loop of joins, reaches is out of the person's view (fenced): what it
keeps the rule does not say. The tables the rows refer to (a film, a genre) are read
whole: they say what things are, not whose rows they are.

The engine's own wall (the session policy, scope_policy) holds tables, not rows: a row scope
is held by the query side alone, and said so where it is set.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot


@dataclass(frozen=True)
class RowScope:
    """One rule: of a concept (`concept`, its key's `values`) or of one table's own column
    (`table`, `column`, `values`)."""

    values: frozenset[str]
    concept: str = ""
    table: str = ""
    column: str = ""

    def __post_init__(self) -> None:
        if bool(self.concept) == bool(self.table):
            raise ValueError("A row rule is of a concept or of a table, one of them")
        if self.table and not self.column:
            raise ValueError("A table's row rule names its column")
        if not self.values:
            raise ValueError("A row rule keeps some values")


def ruled_tables(
    snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]
) -> dict[str, list[tuple[str, frozenset[str]]]]:
    """table id -> (column, values kept) of each rule over it: a concept's on every table
    holding its key alike (an aligned binding of one column), a table's on that table."""
    found: dict[str, list[tuple[str, frozenset[str]]]] = defaultdict(list)
    concepts = {c.name: c for c in snapshot.concepts}
    known = {t.id for t in snapshot.tables}
    for rule in rows:
        if rule.table:
            if rule.table in known:
                found[rule.table].append((rule.column, rule.values))
            continue
        concept = concepts.get(rule.concept)
        for b in concept.bindings if concept else ():
            if b.aligned and len(b.columns) == 1 and b.table in known:
                found[b.table].append((b.columns[0], rule.values))
    return dict(found)


@dataclass(frozen=True)
class Restriction:
    """The rows of one table a person may read: those whose `own` columns hold the values
    kept (each rule held), and whose `via` keys are among those of the parent's rows they
    may read (child column, parent table, parent column, the join's parent conditions)."""

    own: tuple[tuple[str, frozenset[str]], ...] = ()
    via: tuple[tuple[str, str, str, tuple[tuple[str, str], ...]], ...] = ()


def restrictions(
    snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]
) -> tuple[dict[str, Restriction], set[str]]:
    """(table -> the rows of it the person may read, the tables out of their view): each
    table a rule is of by its rules; each whose rows refer to one by a chain of N:1 joins
    by every such join; fenced, one of those a join of other than one column or a loop
    reaches, and every table whose rows refer to a fenced one."""
    ruled = ruled_tables(snapshot, rows)
    found = {t: Restriction(own=tuple(rules)) for t, rules in ruled.items()}
    if not ruled:
        return found, set()
    children: dict[str, set[str]] = defaultdict(set)
    for j in snapshot.joins:
        children[j.parent_table].add(j.child_table)
    reached: set[str] = set()
    todo = list(ruled)
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in ruled and child not in reached:
                reached.add(child)
                todo.append(child)
    held = set(ruled) | reached
    parents = {
        t: [j for j in snapshot.joins if j.child_table == t and j.parent_table in held]
        for t in reached
    }
    fenced: set[str] = set()
    undecided = set(reached)
    while undecided:
        ready = [
            t for t in sorted(undecided) if all(j.parent_table not in undecided for j in parents[t])
        ]
        if not ready:
            # A loop: none of it is said whose by a table outside it.
            fenced |= undecided
            break
        for t in ready:
            undecided.discard(t)
            if any(len(j.pairs) != 1 or j.parent_table in fenced for j in parents[t]):
                fenced.add(t)
                continue
            found[t] = Restriction(
                via=tuple(
                    (j.pairs[0][0], j.parent_table, j.pairs[0][1], tuple(j.parent_conditions))
                    for j in sorted(parents[t], key=lambda j: j.id)
                )
            )
    return found, fenced


def fenced_tables(snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]) -> set[str]:
    """The tables out of the person's view for their row rules (restrictions)."""
    return restrictions(snapshot, rows)[1]


def kept_values(
    snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]
) -> dict[tuple[str, str], frozenset[str]]:
    """(table, column) -> the values the person may see of it (every rule over it held)."""
    kept: dict[tuple[str, str], frozenset[str]] = {}
    for table, rules in ruled_tables(snapshot, rows).items():
        for column, values in rules:
            place = (table, column)
            kept[place] = kept[place] & values if place in kept else values
    return kept


def _as_text(column: exp.Expression) -> exp.Expression:
    return exp.cast(column, "VARCHAR")


def restricted_sql(
    sql: str,
    locations: Mapping[str, tuple[str, str]],
    restricted: Mapping[str, Restriction],
) -> str:
    """`sql` with every reading of a restricted table (`locations`: table id -> (database,
    name)) read as the rows it may be read as (restrictions): the table in place of a
    subquery of them, under the name the SQL reads it by. CTEs and subqueries of the SQL
    are read through as they are: what they read of such a table is the kept rows. A rule's
    values compare as text, whatever the column's type; a join's keys as they are."""
    from core.query.firewall import _parse

    tree = _parse(sql)
    by_name = {
        (db.lower(), name.lower()): table
        for table, (db, name) in locations.items()
        if table in restricted
    }
    if not by_name:
        return sql
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}

    def kept_rows(table: str) -> exp.Select:
        db, name = locations[table]
        rule = restricted[table]
        inner = exp.select("*").from_(exp.table_(name, db=db, quoted=True))
        for column, values in rule.own:
            inner = inner.where(
                exp.In(
                    this=_as_text(exp.column(column, quoted=True)),
                    expressions=[exp.Literal.string(v) for v in sorted(values)],
                )
            )
        for column, parent, parent_column, conditions in rule.via:
            if parent not in locations:
                raise ValueError(f"{parent} is read through another source")
            keys = exp.select(exp.column(parent_column, table="p", quoted=True)).from_(
                kept_rows(parent).subquery("p")
            )
            for c, value in conditions:
                keys = keys.where(
                    exp.EQ(
                        this=_as_text(exp.column(c, table="p", quoted=True)),
                        expression=exp.Literal.string(value),
                    )
                )
            inner = inner.where(exp.In(this=exp.column(column, quoted=True), query=keys.subquery()))
        return inner

    def fence(node: exp.Expression) -> exp.Expression:
        if not isinstance(node, exp.Table) or not node.name:
            return node
        if not node.db and node.name.lower() in ctes:
            return node
        table = by_name.get((node.db.lower(), node.name.lower()))
        if table is None:
            return node
        alias = node.alias or node.name
        return exp.Subquery(
            this=kept_rows(table), alias=exp.TableAlias(this=exp.to_identifier(alias))
        )

    return tree.transform(fence).sql(dialect="trino")


def rows_stored(rows: Sequence[RowScope]) -> list[dict[str, object]]:
    """The rules as a member's item and a question's pinned scope keep them."""
    return [
        {
            **({"concept": r.concept} if r.concept else {"table": r.table, "column": r.column}),
            "values": sorted(r.values),
        }
        for r in rows
    ]


def rows_read(stored: object) -> tuple[RowScope, ...]:
    """The rules as stored (rows_stored); none stored, none."""
    if not stored:
        return ()
    found = []
    for item in stored:  # type: ignore[attr-defined]
        found.append(
            RowScope(
                values=frozenset(str(v) for v in item["values"]),
                concept=str(item.get("concept", "")),
                table=str(item.get("table", "")),
                column=str(item.get("column", "")),
            )
        )
    return tuple(found)
