"""What each ratio an answer's SQL computes divides by, read off the SQL itself.

"두 번 이상 결제한 플레이어의 비율" may be over every player or over the players who paid:
two answers, both well formed, whose numbers differ by what the denominator counts. The
answer says which one it computed, from what its SQL divides, whatever path wrote it (the
plan, Ontop, the SQL a model wrote) and whatever its words said: each output column whose
value is a division, its numerator and its denominator each as what it counts (the
aggregate, the column, the tables its rows are read from, a condition inside it).

A column the division reads from a subquery or a CTE is followed to the expression that
computes it there, through as many as there are; what cannot be followed (a value read
from a table as it is, an expression of no aggregate) is said as the SQL writes it.
"""

from __future__ import annotations

from pydantic import BaseModel
from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, build_scope

from core.query.exact_numbers import SPREAD_FUNCTIONS, at_double_digits, decimal_rounded, told
from core.sqltree import DIALECT

# How deep a column is followed through subqueries and CTEs.
DEPTH = 12


class Counted(BaseModel):
    """One side of a ratio: what it counts. `aggregation` count | count_distinct | sum |
    avg | min | max ("" when the SQL computes it otherwise: `sql`); `column` the
    table.column it aggregates ("" count(*)); `tables` the tables its rows are read from
    (database.table); `condition` the rows it alone keeps (a CASE inside it, a subquery's
    WHERE or HAVING on the way), as the SQL writes it."""

    aggregation: str = ""
    column: str = ""
    tables: list[str] = []
    # The table its rows are driven from (its FROM, through subqueries and CTEs): a join
    # to another keeps these rows, so "every player" is counted only when it is players.
    rows_from: str = ""
    condition: str = ""
    sql: str = ""


class Ratio(BaseModel):
    """An output column that is a division."""

    column: str
    # Its place among the SQL's output columns: the answer's column of that place is how
    # the reader knows it (its label), never this alias.
    position: int
    numerator: Counted
    denominator: Counted


def ratios(sql: str) -> list[Ratio]:
    """Each output column of `sql` (Trino) whose value is a division; [] when it reads
    none or cannot be parsed."""
    try:
        tree = parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        return []
    root = build_scope(tree)
    if root is None or not isinstance(root.expression, exp.Select):
        return []
    found = []
    for position, projection in enumerate(root.expression.expressions):
        at = _divided(projection, root)
        if at is None:
            continue
        divided, scope = at
        found.append(
            Ratio(
                column=projection.alias_or_name,
                position=position,
                numerator=_counted(divided.this, scope),
                denominator=_counted(divided.expression, scope),
            )
        )
    return found


def shares(sql: str) -> set[int]:
    """The output columns of `sql` (their places) that are a share of a whole, as a
    fraction: a division, not scaled to a percentage (no 100 *), of two counts of one
    thing on rows from one table, the numerator's rows some of the denominator's (it
    keeps rows by a condition the denominator has not): 0.3949 of the whole. Read off
    the SQL alone, for an answer of any path; empty when it cannot be parsed."""
    try:
        tree = parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        return set()
    root = build_scope(tree)
    if root is None or not isinstance(root.expression, exp.Select):
        return set()
    found = set()
    for position, projection in enumerate(root.expression.expressions):
        if _scaled(projection, root):
            continue
        at = _divided(projection, root)
        if at is None:
            continue
        divided, scope = at
        a, b = _counted(divided.this, scope), _counted(divided.expression, scope)
        counts = {"count", "count_distinct"}
        if (
            a.aggregation in counts
            and b.aggregation in counts
            and a.column == b.column
            and a.rows_from == b.rows_from
            and a.condition
            and a.condition != b.condition
            and (not b.condition or b.condition in a.condition)
        ):
            found.add(position)
    return found


def _scaled(node: exp.Expression, scope: Scope, depth: int = 0) -> bool:
    """Whether a projection's value is a multiplied division (100 * a / b: already a
    percentage), through the subquery or CTE column it passes on."""
    bare = _bare(node)
    if isinstance(bare, exp.Mul):
        return True
    if isinstance(bare, exp.Column) and depth < DEPTH:
        _, inner = _source(bare, scope)
        found = _made(inner, bare.name) if inner is not None else None
        if found is not None:
            return _scaled(found[0], found[1], depth + 1)
    return False


def outputs(sql: str) -> list[Counted]:
    """What each output column of `sql` (Trino) counts, followed through subqueries and
    CTEs as a ratio's sides are; [] when it cannot be parsed."""
    try:
        tree = parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        return []
    root = build_scope(tree)
    if root is None or not isinstance(root.expression, exp.Select):
        return []
    return [_counted(projection, root) for projection in root.expression.expressions]


def aggregates(sql: str) -> list[Counted]:
    """Every aggregate `sql` (Trino) computes, in its result, a subquery or a CTE, each as
    what it counts; [] when it cannot be parsed."""
    try:
        tree = parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        return []
    root = build_scope(tree)
    if root is None:
        return []
    return [
        _aggregate(node, scope)
        for scope in root.traverse()
        if isinstance(scope.expression, exp.Select)
        for node in scope.find_all(exp.AggFunc)
    ]


def _divided(node: exp.Expression, scope: Scope, depth: int = 0) -> tuple[exp.Div, Scope] | None:
    """The division a projection's value is, and the scope it is computed in: itself, or
    the subquery's or CTE's column it passes on (the plan's outer SELECT "m0" FROM (…))."""
    divided = _division(node)
    if divided is not None:
        return divided, scope
    bare = _bare(node)
    if isinstance(bare, exp.Column) and depth < DEPTH:
        _, inner = _source(bare, scope)
        found = _made(inner, bare.name) if inner is not None else None
        if found is not None:
            return _divided(found[0], found[1], depth + 1)
    return None


def _made(scope: Scope, name: str, depth: int = 0) -> tuple[exp.Expression, Scope] | None:
    """The expression `scope` computes its column `name` with, and the scope it is in:
    through a SELECT * (or t.*) to the source that has it."""
    select = scope.expression
    if not isinstance(select, exp.Select):
        return None
    made = next((p for p in select.expressions if p.alias_or_name == name), None)
    if made is not None and not isinstance(made, exp.Star):
        return made, scope
    if depth < DEPTH and any(
        isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))
        for p in select.expressions
    ):
        for _, source in _selected(scope):
            if isinstance(source, Scope) and (found := _made(source, name, depth + 1)):
                return found
    return None


def _division(node: exp.Expression) -> exp.Div | None:
    """The division a projection's value is, under casts, rounding and a percentage."""
    node = _bare(node)
    if isinstance(node, exp.Div):
        return node
    if isinstance(node, exp.Case):
        # Ontop's guard of a division (CASE WHEN … THEN a / b ELSE NULL END): its branches.
        branches = [i.args.get("true") for i in node.args.get("ifs") or []]
        branches.append(node.args.get("default"))
        for branch in branches:
            usable = branch is not None and not isinstance(_bare(branch), exp.Null)
            if usable and (inner := _division(branch)) is not None:  # type: ignore[arg-type]
                return inner
        return None
    if isinstance(node, exp.Mul):
        # A percentage: 100 * a / b, or (a / b) * 100.
        for side in (node.this, node.expression):
            inner = _bare(side)
            if isinstance(inner, exp.Div):
                return inner
    return None


def _bare(node: exp.Expression) -> exp.Expression:
    """Under an alias, a cast, parentheses, NULLIF(x, 0), COALESCE(x, …), a rounding (ROUND,
    or a DOUBLE's as the decimal it stands for: exact_numbers.decimal_round, or at its 15
    significant digits: double_digits) and the plan's guard of a group of no rows (CASE WHEN
    COUNT(*) = 0 THEN 0 ELSE x END): x."""
    while True:
        wrapped = exp.Alias | exp.Paren | exp.Cast | exp.TryCast | exp.Round
        if (shown := at_double_digits(node)) is not None:
            node = shown
        elif isinstance(node, wrapped | exp.Nullif | exp.Coalesce):
            node = node.this
        elif (guarded := _guarded(node)) is not None:
            node = guarded
        elif (rounded := decimal_rounded(node)) is not None:
            node = rounded
        else:
            return node


def _guarded(node: exp.Expression) -> exp.Expression | None:
    """x of CASE WHEN COUNT(*) = 0 THEN <constant> ELSE x END (what the plan writes for an
    adding figure, empty.zero), else None."""
    if not isinstance(node, exp.Case) or node.args.get("default") is None:
        return None
    ifs = node.args.get("ifs") or []
    if len(ifs) != 1:
        return None
    when = ifs[0].this
    rows = isinstance(when, exp.EQ) and isinstance(when.this, exp.Count)
    if rows and isinstance(when.this.this, exp.Star) and when.expression.sql() == "0":
        return node.args["default"]
    return None


def _counted(node: exp.Expression, scope: Scope, depth: int = 0) -> Counted:
    node = _bare(node)
    if isinstance(node, exp.Window):
        node = _bare(node.this)
    if isinstance(node, exp.AggFunc):
        return _aggregate(node, scope)
    if isinstance(node, exp.Subquery) and isinstance(node.this, exp.Select) and depth < DEPTH:
        inner = next((s for s in scope.subquery_scopes if s.expression is node.this), None)
        if inner is not None and len(node.this.expressions) == 1:
            return _with(_counted(node.this.expressions[0], inner, depth + 1), inner)
    if isinstance(node, exp.Column) and depth < DEPTH:
        source, inner = _source(node, scope)
        found = _made(inner, node.name) if inner is not None else None
        if found is not None:
            return _with(_counted(found[0], found[1], depth + 1), found[1])
        if isinstance(source, exp.Table):
            # A value read from a table as it is: what it is, the SQL does not say.
            return Counted(column=f"{_table_id(source)}.{node.name}", tables=[_table_id(source)])
    return Counted(sql=node.sql(dialect=DIALECT))


def _aggregate(node: exp.AggFunc, scope: Scope) -> Counted:
    argument = node.this
    distinct = isinstance(argument, exp.Distinct)
    if distinct:
        argument = argument.expressions[0] if argument.expressions else None
    condition = ""
    if isinstance(argument, exp.Case) and len(argument.args.get("ifs") or []) == 1:
        # COUNT(DISTINCT CASE WHEN c THEN x END): x where c.
        branch = argument.args["ifs"][0]
        if argument.args.get("default") is None or _null(argument.args["default"]):
            condition = told(branch.this).sql(dialect=DIALECT)
            argument = branch.args.get("true")
    elif isinstance(argument, exp.If):
        condition = told(argument.this).sql(dialect=DIALECT)
        argument = argument.args.get("true")
    kinds = {
        exp.Count: "count_distinct" if distinct else "count",
        exp.Sum: "sum",
        exp.Avg: "avg",
        exp.Min: "min",
        exp.Max: "max",
        **SPREAD_FUNCTIONS,
    }
    kind = next((k for t, k in kinds.items() if isinstance(node, t)), "")
    column = ""
    argument = _bare(argument) if argument is not None else None
    if isinstance(argument, exp.Column):
        column = _column_id(argument, scope)
    elif argument is not None and not isinstance(argument, exp.Star) and not _one(argument):
        return Counted(sql=node.sql(dialect=DIALECT), tables=_tables(scope))
    kept = [condition] if condition else []
    kept += _kept_below(scope)
    return Counted(
        aggregation=kind,
        column=column,
        tables=_tables(scope),
        rows_from=_driver(scope),
        condition=" AND ".join(dict.fromkeys(kept)),
    )


def _driver(scope: Scope, depth: int = 0) -> str:
    """The table a scope's rows come from: its FROM's, through subqueries and CTEs (a
    LEFT JOIN keeps them; an inner join's other side narrows them, said in `tables`)."""
    select = scope.expression
    source = select.args.get("from_") if isinstance(select, exp.Select) else None
    if source is None:
        return ""
    name = source.this.alias_or_name
    found = dict(_selected(scope)).get(name)
    if isinstance(found, exp.Table):
        return _table_id(found)
    if isinstance(found, Scope) and depth < DEPTH:
        return _driver(found, depth + 1)
    return ""


def _kept_below(scope: Scope, depth: int = 0) -> list[str]:
    """The conditions of the subqueries and CTEs a scope's rows come from (a HAVING
    keeping the players who paid twice), each said."""
    found: list[str] = []
    for _, source in _selected(scope):
        if isinstance(source, Scope) and depth < DEPTH:
            found += _conditions(source) + _kept_below(source, depth + 1)
    return found


def _conditions(scope: Scope) -> list[str]:
    select = scope.expression
    found: list[str] = []
    for clause in ("where", "having"):
        part = select.args.get(clause) if isinstance(select, exp.Select) else None
        if part is not None:
            asked = [told(c) for c in _conjuncts(part.this)]
            found += [c.sql(dialect=DIALECT) for c in asked if _said(c)]
    return found


def _selected(scope: Scope) -> list[tuple[str, exp.Expression | Scope]]:
    """The sources the scope reads rows from (FROM and JOINs), not every CTE it could."""
    return [(name, source) for name, (_, source) in scope.selected_sources.items()]


def _with(found: Counted, scope: Scope) -> Counted:
    """What `scope` keeps beyond its sources, joined to what it computes: its WHERE and
    HAVING (not a subquery of rules, not a partition's literal), as the SQL writes them."""
    kept = [found.condition] if found.condition else []
    kept += _conditions(scope)
    return found.model_copy(update={"condition": " AND ".join(dict.fromkeys(kept))})


def _conjuncts(node: exp.Expression) -> list[exp.Expression]:
    node = _bare(node) if isinstance(node, exp.Paren) else node
    if isinstance(node, exp.And):
        return [*_conjuncts(node.this), *_conjuncts(node.expression)]
    return [node]


def _said(condition: exp.Expression) -> bool:
    """A condition that keeps rows for what is counted: not a rule's subquery (EXISTS),
    not a comparison of a column with a literal alone (a partition, a rule's flag), which
    the answer's read says where it belongs."""
    if condition.find(exp.Exists, exp.Subquery):
        return False
    columns = {c.sql(dialect=DIALECT) for c in condition.find_all(exp.Column)}
    literals = list(condition.find_all(exp.Literal, exp.Null))
    return not (len(columns) == 1 and literals)


def _source(column: exp.Column, scope: Scope) -> tuple[exp.Expression | None, Scope | None]:
    """The source a column is read from in `scope`: a table, or the scope of a subquery or
    CTE (the one source when the column names none)."""
    sources = dict(_selected(scope))
    if column.table:
        found = sources.get(column.table)
    elif len(sources) == 1:
        found = next(iter(sources.values()))
    else:
        found = next(
            (
                s
                for s in sources.values()
                if isinstance(s, Scope)
                and isinstance(s.expression, exp.Select)
                and _made(s, column.name) is not None
            ),
            None,
        )
    if isinstance(found, Scope):
        return None, found
    return found, None


def _column_id(column: exp.Column, scope: Scope, depth: int = 0) -> str:
    """table.column the column is, followed through subqueries and CTEs that pass it on."""
    source, inner = _source(column, scope)
    if isinstance(source, exp.Table):
        return f"{_table_id(source)}.{column.name}"
    if inner is not None and isinstance(inner.expression, exp.Select) and depth < DEPTH:
        made = next(
            (p for p in inner.expression.expressions if p.alias_or_name == column.name), None
        )
        if made is not None and isinstance(_bare(made), exp.Column):
            return _column_id(_bare(made), inner, depth + 1)  # type: ignore[arg-type]
    return column.name


def _tables(scope: Scope, depth: int = 0) -> list[str]:
    """The tables a scope's rows are read from (its FROM and JOINs, through subqueries
    and CTEs), not those only a condition reads."""
    found: list[str] = []
    for _, source in _selected(scope):
        if isinstance(source, exp.Table):
            found.append(_table_id(source))
        elif isinstance(source, Scope) and depth < DEPTH:
            found += _tables(source, depth + 1)
    return sorted(set(found))


def _table_id(table: exp.Table) -> str:
    return f"{table.db}.{table.name}" if table.db else table.name


def _null(node: exp.Expression) -> bool:
    return isinstance(node, exp.Null)


def _one(node: exp.Expression) -> bool:
    """COUNT(1), COUNT(CASE WHEN c THEN 1 END): a row each."""
    return isinstance(node, exp.Literal)
