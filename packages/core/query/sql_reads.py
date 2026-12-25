"""What a query the firewall let through reads, besides its tables: read off the query
as sqlglot bound it (qualify), each column traced to the table column it reads."""

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from core.query.text_match import said_not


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
    seen: set[tuple[Scope, str, str]] = set()
    at: Scope | None = level
    while at is not None:
        # A correlated reference can name an outer source. In an unqualified query
        # sqlglot keys an anonymous derived table by ""; walking outward can return
        # to that same table's projection. Such a loop proves no physical origin.
        key = (at, column.table, column.name)
        if key in seen:
            return None
        seen.add(key)
        if column.table not in at.sources:
            at = at.parent
            continue
        source = at.sources[column.table]
        if isinstance(source, exp.Table):
            table = known.get(f"{source.db}.{source.name}".lower())
            return f"{table}.{column.name.lower()}" if table else None
        if not isinstance(source, Scope) or not isinstance(source.expression, exp.Select):
            return None
        for projection in source.expression.expressions:
            if projection.alias_or_name.lower() == column.name.lower():
                break
        else:
            return None
        inner = projection.this if isinstance(projection, exp.Alias) else projection
        if not isinstance(inner, exp.Column):
            return None
        at, column = source, inner
    return None


# The range a column is kept within: (lowest, highest) as the query writes them, None
# where nothing keeps it on that side.
Range = tuple[str | None, str | None]


def ranges_of(levels: list[Scope], known: dict[str, str], columns: set[str]) -> dict[str, Range]:
    """The range each of `columns` (database.table.column) of a table the query reads is
    read within: its comparisons with literals in a WHERE or a join's ON, all of one
    level holding together, the levels reading it through subqueries and CTEs taken
    together as the widest they make; a reading of its table none of them keeps reads
    it whole (None, None)."""
    kept: dict[str, list[Range]] = {}
    covered: dict[str, set[int]] = {}
    for level in levels:
        here = _bounds(level, known)
        for column, bound in here.items():
            if column in columns:
                kept.setdefault(column, []).append(bound)
                covered.setdefault(column, set()).update(_reached(level))
    found: dict[str, Range] = {}
    for column in columns:
        table = column.rsplit(".", 1)[0]
        readings = [
            level
            for level in levels
            for source in level.sources.values()
            if isinstance(source, exp.Table)
            and known.get(f"{source.db}.{source.name}".lower()) == table
        ]
        if not readings:
            continue
        if any(id(r) not in covered.get(column, set()) for r in readings):
            found[column] = (None, None)
            continue
        lows = [low for low, _ in kept[column]]
        highs = [high for _, high in kept[column]]
        found[column] = (
            None if None in lows else min(v for v in lows if v is not None),
            None if None in highs else max(v for v in highs if v is not None),
        )
    return found


def _reached(level: Scope) -> set[int]:
    """The levels a condition of `level` keeps: itself and what it selects from."""
    seen: set[int] = set()
    todo = [level]
    while todo:
        at = todo.pop()
        if id(at) in seen:
            continue
        seen.add(id(at))
        todo += [s for s in at.sources.values() if isinstance(s, Scope)]
    return seen


def _bounds(level: Scope, known: dict[str, str]) -> dict[str, Range]:
    """The columns one level's conditions compare with literals, each with its range."""
    root = level.expression
    if not isinstance(root, exp.Select):
        return {}
    conditions = [j.args.get("on") for j in root.args.get("joins") or []]
    where = root.args.get("where")
    conditions.append(where.this if isinstance(where, exp.Where) else None)
    found: dict[str, Range] = {}
    for condition in conditions:
        for part in _conjuncts(condition):
            said = _compared(part)
            if said is None:
                continue
            column, low, high = said
            origin = _origin(level, column, known)
            if origin is None:
                continue
            was_low, was_high = found.get(origin, (None, None))
            found[origin] = (
                max((v for v in (was_low, low) if v is not None), default=None),
                min((v for v in (was_high, high) if v is not None), default=None),
            )
    return found


_LOW = {exp.GTE: exp.LTE, exp.GT: exp.LT}


def _compared(part: exp.Expression) -> tuple[exp.Column, str | None, str | None] | None:
    """A column compared with literals (c >= 'a', 'a' <= c, c = 'a', c BETWEEN, c IN):
    the column and the range it keeps; None for anything else."""
    if isinstance(part, exp.Between) and isinstance(part.this, exp.Column):
        low, high = _literal(part.args.get("low")), _literal(part.args.get("high"))
        return (part.this, low, high) if low is not None and high is not None else None
    if isinstance(part, exp.In) and isinstance(part.this, exp.Column):
        values = [_literal(v) for v in part.expressions]
        if not values or None in values:
            return None
        listed = [v for v in values if v is not None]
        return part.this, min(listed), max(listed)
    if not isinstance(part, (exp.EQ, exp.GTE, exp.GT, exp.LTE, exp.LT)):
        return None
    column, value, kind = part.this, _literal(part.expression), type(part)
    if not isinstance(column, exp.Column):
        # 'a' <= c: the same as c >= 'a'.
        column, value = part.expression, _literal(part.this)
        flipped = {v: k for k, v in _LOW.items()}
        kind = _LOW.get(kind) or flipped.get(kind) or kind
    if not isinstance(column, exp.Column) or value is None:
        return None
    if kind is exp.EQ:
        return column, value, value
    return (column, value, None) if kind in _LOW else (column, None, value)


def _literal(node: exp.Expression | None) -> str | None:
    """A literal as written ('2026-07-01', DATE '2026-07-01', 20260701); None otherwise."""
    if isinstance(node, exp.Cast):
        node = node.this
    return node.name if isinstance(node, exp.Literal) else None


# A column's condition as it reads: the column (database.table.column), the comparison,
# the literals it compares with.
Condition = tuple[str, str, tuple[str, ...]]

_OPS = {exp.EQ: "=", exp.NEQ: "<>", exp.GT: ">", exp.GTE: ">=", exp.LT: "<", exp.LTE: "<="}
_FLIPPED = {exp.GT: "<", exp.GTE: "<=", exp.LT: ">", exp.LTE: ">="}


def conditions_of(levels: list[Scope], known: dict[str, str]) -> tuple[Condition, ...]:
    """The conditions a query keeps its rows by, each a table column compared with
    literals, in a WHERE or a join's ON, all of whose parts hold (one inside an OR is
    not a condition the rows keep alone, and is not said)."""
    found: list[Condition] = []
    for level in levels:
        root = level.expression
        if not isinstance(root, exp.Select):
            continue
        parts = [j.args.get("on") for j in root.args.get("joins") or []]
        where = root.args.get("where")
        parts.append(where.this if isinstance(where, exp.Where) else None)
        for part in (p for condition in parts for p in _conjuncts(condition)):
            said = _condition(part)
            if said is None:
                continue
            column, op, values = said
            origin = _origin(level, column, known)
            if origin is not None and (origin, op, values) not in found:
                found.append((origin, op, values))
    return tuple(found)


def _condition(part: exp.Expression) -> tuple[exp.Column, str, tuple[str, ...]] | None:
    negated = isinstance(part, exp.Not)
    inner = part.this if negated else part
    if isinstance(inner, exp.Paren):
        inner = inner.this
    if isinstance(inner, exp.In) and isinstance(inner.this, exp.Column):
        values = [_literal(v) for v in inner.expressions]
        if not values or None in values:
            return None
        return inner.this, "not in" if negated else "in", tuple(v for v in values if v)
    if isinstance(inner, exp.Like) and isinstance(inner.this, exp.Column):
        value = _literal(inner.expression)
        op = "not like" if negated != said_not(inner) else "like"
        return None if value is None else (inner.this, op, (value,))
    if isinstance(inner, exp.Is) and isinstance(inner.this, exp.Column):
        if isinstance(inner.expression, exp.Null):
            return inner.this, "is not null" if negated else "is null", ()
        return None
    if isinstance(inner, exp.Between) and isinstance(inner.this, exp.Column) and not negated:
        low, high = _literal(inner.args.get("low")), _literal(inner.args.get("high"))
        return None if low is None or high is None else (inner.this, "between", (low, high))
    kind = type(inner)
    if kind not in _OPS:
        return None
    column, value, op = inner.this, _literal(inner.expression), _OPS[kind]
    if not isinstance(column, exp.Column):
        # 'a' <= c: the same as c >= 'a'.
        column, value, op = inner.expression, _literal(inner.this), _FLIPPED.get(kind, op)
    if not isinstance(column, exp.Column) or value is None:
        return None
    if negated:
        op = {"=": "<>", "<>": "="}.get(op, "")
        if not op:
            return None  # NOT (c > 1) and alike: said as they are nowhere else
    return column, op, (value,)
