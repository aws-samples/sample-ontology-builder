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
