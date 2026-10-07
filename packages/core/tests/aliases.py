"""Whether a query names two relations alike where one can see the other: within a
scope and the scopes around it, a relation's name must say which one it is, or a
condition meant for the outer rows reads the inner ones."""

from collections import Counter

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope


def shared_aliases(sql: str) -> set[str]:
    """The names two relations of one scope chain (a scope and its ancestors) share."""
    root = build_scope(sqlglot.parse_one(sql, read="trino"))
    shared: set[str] = set()
    for scope in root.traverse() if root else []:
        seen: Counter[str] = Counter()
        around = scope
        while around is not None:
            seen.update(_relations(around.expression))
            around = around.parent
        shared |= {name for name, count in seen.items() if count > 1}
    return shared


def _relations(query: exp.Expression) -> list[str]:
    """What a SELECT reads from and joins, each by the name the query calls it."""
    if not isinstance(query, exp.Select):
        return []
    sources = [query.args.get("from_"), *(query.args.get("joins") or [])]
    return [s.this.alias_or_name for s in sources if s is not None]


def repeated_checks(sql: str) -> list[str]:
    """The EXISTS subqueries a query makes twice: two in one scope tied to the same
    relation, or two within the checks of one scope tied to reads of the same table (an
    ancestor's rule checked again under the check of another), whatever their aliases are
    called. The second is a repeat only where both chains read the same row of that table
    (two chains reaching different rows of it need both): asked by the tests that know the
    shape (test_plan_rules)."""
    tree = sqlglot.parse_one(sql, read="trino")
    tables = {t.alias: t.name for t in tree.find_all(exp.Table) if t.alias}
    checks = list(tree.find_all(exp.Exists))
    repeated = []
    for i, one in enumerate(checks):
        for other in checks[i + 1 :]:
            if _select_of(one) is _select_of(other):
                same = _normalised(one, {}) == _normalised(other, {})
            elif _select_of(_root(one)) is _select_of(_root(other)):
                same = _normalised(one, tables) == _normalised(other, tables)
            else:
                continue
            if same:
                repeated.append(_normalised(one, tables))
    return repeated


def _normalised(check: exp.Exists, tables: dict[str, str]) -> str:
    """The check with each relation it reads named by its place, and each outer one it
    is tied to by the table it is (`tables`: alias -> table), else by its own name."""
    copy = check.copy()
    inner: dict[str, str] = {}
    for table in copy.find_all(exp.Table):
        if table.alias:
            inner.setdefault(table.alias, f"i{len(inner)}")
    for column in copy.find_all(exp.Column):
        name = column.table
        if not name:
            continue
        mapped = inner.get(name) or f"outer {tables.get(name, name)}"
        column.set("table", exp.to_identifier(mapped))
    for table in copy.find_all(exp.Table):
        if table.alias:
            table.set("alias", exp.TableAlias(this=exp.to_identifier(inner[table.alias])))
    return copy.sql(dialect="trino")


def _select_of(node: exp.Expression) -> exp.Expression | None:
    parent = node.parent
    while parent is not None and not isinstance(parent, exp.Select):
        parent = parent.parent
    return parent


def _root(check: exp.Exists) -> exp.Exists:
    """The outermost check this one is part of (itself if none)."""
    root, parent = check, check.parent
    while parent is not None:
        if isinstance(parent, exp.Exists):
            root = parent
        parent = parent.parent
    return root
