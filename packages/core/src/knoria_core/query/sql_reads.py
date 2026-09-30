"""What a query the firewall let through reads, besides its tables: read off the query
as sqlglot bound it (qualify), each column traced to the table column it reads."""

from sqlglot import exp
from sqlglot.optimizer.scope import Scope


def joins_of(
    levels: list[Scope], known: dict[str, str]
) -> tuple[tuple[tuple[str, str], ...], bool]:
    """The column equalities rows are matched on, over the bound query: a join's ON, and
    a WHERE's (an implicit join, a correlated subquery's), each side traced to the
    table column it reads through subqueries and CTEs; one that cannot be traced is not
    guessed."""
    found: set[tuple[str, str]] = set()
    complete = True
    for level in levels:
        root = level.expression
        if not isinstance(root, exp.Select):
            continue
        conditions = [j.args.get("on") for j in root.args.get("joins") or []]
        where = root.args.get("where")
        conditions.append(where.this if isinstance(where, exp.Where) else None)
        for condition in conditions:
            for equal in _conjuncts(condition):
                if not (
                    isinstance(equal, exp.EQ)
                    and isinstance(equal.this, exp.Column)
                    and isinstance(equal.expression, exp.Column)
                ):
                    continue
                sides = [_origin(level, c, known) for c in (equal.this, equal.expression)]
                if None in sides:
                    complete = False
                    continue
                left, right = sorted(s for s in sides if s is not None)
                if left.rsplit(".", 1)[0] != right.rsplit(".", 1)[0] or (
                    equal.this.table != equal.expression.table
                ):
                    found.add((left, right))
    return tuple(sorted(found)), complete


def _conjuncts(condition: exp.Expression | None) -> list[exp.Expression]:
    """The parts of a condition all of which hold (a AND b AND c); an OR is one part."""
    if condition is None:
        return []
    if isinstance(condition, exp.Paren):
        return _conjuncts(condition.this)
    if isinstance(condition, exp.And):
        return [*_conjuncts(condition.this), *_conjuncts(condition.expression)]
    return [condition]


def _origin(level: Scope, column: exp.Column, known: dict[str, str]) -> str | None:
    """The table column (database.table.column) `column` reads, through the subqueries
    and CTEs it is selected from as it is; None where it is computed (or not found)."""
    at: Scope | None = level
    while at is not None and column.table not in at.sources:
        at = at.parent  # a correlated column: a level around this one names it
    if at is None:
        return None
    source = at.sources[column.table]
    if isinstance(source, exp.Table):
        table = known.get(f"{source.db}.{source.name}".lower())
        return f"{table}.{column.name.lower()}" if table else None
    if not isinstance(source, Scope) or not isinstance(source.expression, exp.Select):
        return None
    for projection in source.expression.expressions:
        if projection.alias_or_name.lower() != column.name.lower():
            continue
        inner = projection.this if isinstance(projection, exp.Alias) else projection
        return _origin(source, inner, known) if isinstance(inner, exp.Column) else None
    return None
