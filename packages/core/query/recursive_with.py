"""A WITH RECURSIVE written as the engine takes it and as this code reads it.

Trino wants the columns of every query of a WITH RECURSIVE listed after its name, and what
reads one names its columns by that list. A writer leaves the list out, or writes it and
leaves the first part's columns under names of their own: the SQL library binds what the
recursive part reads to the first part's names and finds none, and where it writes such SQL
again it lists a * as one column named "*". So both are written in before anything checks
or runs the SQL: the list, and its names on the first part's columns; and the word
RECURSIVE where a query reads itself without it, which the engine takes for a table that
is not there. What the query computes stays as it was.
"""

from collections.abc import Mapping, Sequence

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from core.analysis.athena import QueryFailed
from core.knowledge.json_columns import own_columns
from core.knowledge.model import KnowledgeSnapshot
from core.sqltree import DIALECT


def _first(query: exp.Expr | None) -> exp.Select | None:
    """The SELECT a query's columns are named by: its own, or its union's first part."""
    while isinstance(query, exp.SetOperation | exp.Subquery | exp.Paren):
        query = query.this
    return query if isinstance(query, exp.Select) else None


def _listed(cte: exp.Expr) -> list[exp.Identifier]:
    alias = cte.args.get("alias")
    return list(alias.columns) if isinstance(alias, exp.TableAlias) else []


def _is_star(projection: exp.Expr) -> bool:
    return isinstance(projection, exp.Star) or (
        isinstance(projection, exp.Column) and isinstance(projection.this, exp.Star)
    )


def _named(select: exp.Select, names: Sequence[exp.Identifier]) -> bool:
    """`select`'s columns given `names`, one each. Whether any had another."""
    projections = select.expressions
    if len(projections) != len(names) or any(_is_star(p) for p in projections):
        return False
    pairs = list(zip(projections, names, strict=True))
    other = [p.alias_or_name.lower() != n.name.lower() for p, n in pairs]
    # Its own ORDER BY may read the names it has.
    if not any(other) or select.args.get("order") is not None:
        return False
    select.set(
        "expressions",
        [
            exp.Alias(this=p.unalias().copy(), alias=n.copy()) if changes else p
            for (p, n), changes in zip(pairs, other, strict=True)
        ],
    )
    return True


def _recursive(tree: exp.Expr) -> list[exp.With]:
    return [w for w in tree.find_all(exp.With) if w.args.get("recursive")]


def named_by_list(tree: exp.Expr) -> bool:
    """Gives the first part of each query of a WITH RECURSIVE in `tree` the names its
    column list says. Whether any changed."""
    changed = False
    for with_ in _recursive(tree):
        for cte in with_.expressions:
            names, first = _listed(cte), _first(cte.this)
            if names and first is not None:
                changed = _named(first, names) or changed
    return changed


class _Columns:
    """The columns a query's relations make, in their order: a CTE's or a subquery's by its
    list or its select list, a table's as the knowledge holds them."""

    def __init__(self, tables: Mapping[str, Sequence[str]]) -> None:
        self.tables = tables
        self.made: dict[str, list[str] | None] = {}

    def of_relation(self, relation: exp.Expr) -> list[str] | None:
        alias = relation.args.get("alias")
        if isinstance(alias, exp.TableAlias) and alias.columns:
            listed = [c.name for c in alias.columns]
            ordinality = relation.args.get("offset")
            return [*listed, ordinality.name] if isinstance(ordinality, exp.Identifier) else listed
        if isinstance(relation, exp.Table):
            if relation.db:
                found = self.tables.get(f"{relation.db}.{relation.name}".lower())
                return list(found) if found else None
            return self.made.get(relation.name.lower())
        return self.of_query(relation.this) if isinstance(relation, exp.Subquery) else None

    def of_query(self, query: exp.Expr) -> list[str] | None:
        """The names of what a query makes; None when one of them is not known."""
        select = _first(query)
        written = self.written_out(select) if select is not None else None
        names = [p.alias_or_name for p in written or []]
        return names if names and all(names) else None

    def written_out(self, select: exp.Select) -> list[exp.Expr] | None:
        """The select list with each * as the columns it stands for; None when they are not
        known. A table's * is the columns the knowledge holds: not so where rows are
        compared whole (DISTINCT, a union's part), which a column left out would change."""
        if not any(_is_star(p) for p in select.expressions):
            return list(select.expressions)
        joins = select.args.get("joins") or []
        from_ = select.args.get("from_")
        if from_ is None or any(j.args.get("using") for j in joins):
            return None
        relations = {r.alias_or_name.lower(): r for r in (from_.this, *(j.this for j in joins))}
        whole = select.args.get("distinct") is not None or isinstance(
            select.parent, exp.SetOperation
        )
        written: list[exp.Expr] = []
        for projection in select.expressions:
            if not _is_star(projection):
                written.append(projection)
                continue
            star = projection if isinstance(projection, exp.Star) else projection.this
            if any(star.args.get(key) for key in ("except_", "replace", "rename")):
                return None
            owner = projection.table.lower() if isinstance(projection, exp.Column) else ""
            for name, relation in relations.items():
                if owner and name != owner:
                    continue
                columns = self.of_relation(relation)
                if not name or columns is None or (whole and relation.args.get("db")):
                    return None
                written += [exp.column(c, table=relation.alias_or_name) for c in columns]
        return written


def _said_recursive(tree: exp.Expr) -> bool:
    """Marks a WITH whose query reads its own name as recursive: without the word the name
    is a table's of no database, which there is none of. Whether any was not marked."""
    changed = False
    for with_ in tree.find_all(exp.With):
        if not with_.args.get("recursive") and any(
            _reads_itself(cte, with_) for cte in with_.expressions
        ):
            with_.set("recursive", True)
            changed = True
    return changed


def _reads_itself(cte: exp.Expr, with_: exp.With) -> bool:
    """Whether `cte` reads its own name, and no other WITH makes it: one inside it, or one
    around `with_`, whose query of that name it may read instead."""
    name = cte.alias.lower()
    if not name or _makes(with_.parent.parent if with_.parent else None, None, name):
        return False
    return any(
        not table.db and table.name.lower() == name and not _makes(table.parent, cte, name)
        for table in cte.this.find_all(exp.Table)
    )


def _makes(node: exp.Expr | None, until: exp.Expr | None, name: str) -> bool:
    """Whether a WITH of `node` or of what holds it, up to `until`, has a query `name`."""
    while node is not None and node is not until:
        found = node.args.get("with_")
        if isinstance(found, exp.With) and any(c.alias.lower() == name for c in found.expressions):
            return True
        node = node.parent
    return False


def _columns_listed(tree: exp.Expr, tables: Mapping[str, Sequence[str]]) -> tuple[bool, str]:
    """Lists the columns of every query of a WITH RECURSIVE in `tree`. Whether any list was
    missing, and the first query whose columns are not known ("": none)."""
    changed, known = False, _Columns(tables)
    for with_ in tree.find_all(exp.With):
        for cte in with_.expressions:
            names, first = _listed(cte), _first(cte.this)
            if with_.args.get("recursive") and not names:
                written = known.written_out(first) if first is not None else None
                if first is None or not written:
                    return changed, cte.alias
                said = [p.alias_or_name or f"_col_{i}" for i, p in enumerate(written)]
                if len({n.lower() for n in said}) != len(said):
                    return changed, cte.alias
                names = [exp.to_identifier(n) for n in said]
                first.set("expressions", written)
                cte.args["alias"].set("columns", [n.copy() for n in names])
                changed = True
            known.made[cte.alias.lower()] = (
                [n.name for n in names] if names else known.of_query(cte.this)
            )
    return changed, ""


def recursion_listed(sql: str, snapshot: KnowledgeSnapshot) -> str:
    """`sql` with its recursive queries as the engine takes them (module docstring), or as
    it was where nothing is missing. QueryFailed names the query whose columns only its
    writer can list."""
    if "with" not in sql.lower():
        return sql
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        return sql  # its check says why
    unmarked = _said_recursive(tree)
    listed, unknown = _columns_listed(tree, _physical(snapshot))
    if unknown:
        raise QueryFailed(
            f"WITH RECURSIVE: list the columns of {unknown} after its name "
            f"({unknown}(a, b) AS ...), each written out rather than as *."
        )
    return tree.sql(dialect=DIALECT) if named_by_list(tree) or listed or unmarked else sql


def _physical(snapshot: KnowledgeSnapshot) -> dict[str, list[str]]:
    return {f"{t.database}.{t.name}".lower(): list(own_columns(t)) for t in snapshot.tables}
