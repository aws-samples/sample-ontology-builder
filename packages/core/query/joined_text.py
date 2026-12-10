"""What each output of a query a path wrote joins its values into one text by, read off
what it wrote (asked_outputs.JoinedBy): the separator, or None for one written otherwise.

The model's SQL is read by its expressions (`in_sql`): an output that is a join of values
(array_join, listagg, concat_ws) whose separator is written as a text is joined by that
text: a string, CHR of a code point (a Trino string reads no backslash escape, so a tab
is CHR(9), a line break CHR(10)), or those concatenated (|| or CONCAT). One written as
JSON or as an array (a cast to JSON, an array, a map or a row; json_format; array_agg and
the array functions over it; ARRAY[...]; a map) is not joined. What leaves the values as
they are around it is looked through (a cast to text, a COALESCE's first value, TRIM,
parentheses), and an output selected as it is from a CTE or a subquery is read there,
under its name. An output the SQL does not tell so (a stored column, a text computed
otherwise, a separator not written out) is left out: nothing is claimed of it, the
engine's type of it alone is read. Only the separator is read: how the values themselves
are written (quoted, escaped, as CSV would) is not.

A QuerySpec is read by its fields (`in_spec`): a measure with aggregation list joins its
values by its separator (plan/lower_figures._joined); every other measure and every
dimension shows them otherwise, a value a row.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, build_scope

from core.query.spec import QuerySpec

# The expressions that write values as JSON or as an array, never as text joined.
_STRUCTURED: tuple[type[exp.Expr], ...] = (
    exp.ArrayAgg,
    exp.Array,
    exp.ArrayConcat,
    exp.ArrayDistinct,
    exp.ArrayFilter,
    exp.ArrayRemove,
    exp.ArraySlice,
    exp.ArraySort,
    exp.Flatten,
    exp.JSONFormat,
    exp.Map,
    exp.MapFromEntries,
    exp.Split,
    exp.Struct,
    exp.VarMap,
)
# The types a cast writes values as JSON or as an array in.
_STRUCTURED_TYPES = ("json", "array", "map", "struct")
# How many CTEs or subqueries an output is followed through.
_DEPTH = 16

type _Read = tuple[bool, str | None]
_UNTOLD: _Read = (False, None)


def in_sql(sql: str) -> dict[str, str | None]:
    """Each output of the SQL's outermost SELECT the SQL tells the joining of, by its
    name casefolded (module docstring). Empty when the SQL does not parse or is not one
    SELECT (a UNION's outputs are its branches')."""
    try:
        root = build_scope(sqlglot.parse_one(sql, dialect="trino"))
    except SqlglotError, ValueError:
        return {}
    if root is None or not isinstance(root.expression, exp.Select):
        return {}
    found: dict[str, str | None] = {}
    for projection in root.expression.expressions:
        name = projection.alias_or_name
        if not name or projection.is_star:
            continue
        told, separator = _read(root, projection, _DEPTH)
        if told:
            found[name.casefold()] = separator
    return found


def in_spec(spec: QuerySpec) -> dict[str, str | None]:
    """Each output of the spec (its dimensions' and measures' labels, casefolded) and the
    separator it joins its values by: a list measure's own, None for every other."""
    found: dict[str, str | None] = {d.label.casefold(): None for d in spec.dimensions}
    for m in spec.measures:
        found[m.label.casefold()] = m.separator if m.aggregation == "list" else None
    return found


def _read(scope: Scope, node: exp.Expr, depth: int) -> _Read:
    """(True, its separator) for an expression joining values into one text by a
    separator written as a text, (True, None) for one writing them as JSON or an array,
    else untold."""
    node = _looked_through(node)
    if isinstance(node, exp.ArrayToString):
        return _written(node.args.get("expression"))
    if isinstance(node, exp.GroupConcat):
        return _written(node.args.get("separator"))
    if isinstance(node, exp.ConcatWs):
        return _written(node.expressions[0] if node.expressions else None)
    if isinstance(node, exp.Cast):
        return (True, None) if node.to.is_type(*_STRUCTURED_TYPES) else _UNTOLD
    if isinstance(node, _STRUCTURED):
        return True, None
    if isinstance(node, exp.Column) and depth > 0:
        selected = _selected(scope, node)
        if selected is not None:
            return _read(*selected, depth - 1)
    return _UNTOLD


def _looked_through(node: exp.Expr) -> exp.Expr:
    """The expression inside what leaves its values' shape as it is: an alias, parentheses,
    a cast to text, a COALESCE's first value, TRIM."""
    while isinstance(node, exp.Alias | exp.Paren | exp.Coalesce | exp.Trim) or (
        isinstance(node, exp.Cast) and node.to.is_type(*exp.DataType.TEXT_TYPES)
    ):
        node = node.this
    return node


def _written(separator: exp.Expr | None) -> _Read:
    """A join's separator, when it is written as a text (`_text`)."""
    text = _text(separator)
    return _UNTOLD if text is None else (True, text)


def _text(node: exp.Expr | None) -> str | None:
    """The text an expression writes out: a string, CHR of one code point, or those
    concatenated; None for any other (a column, a function of one)."""
    if isinstance(node, exp.Literal):
        return node.this if node.is_string else None
    if isinstance(node, exp.Chr):
        [code, *more] = node.expressions or [None]
        if more or not isinstance(code, exp.Literal) or not code.is_int:
            return None
        try:
            return chr(int(code.this))
        except ValueError, OverflowError:
            return None
    if isinstance(node, exp.DPipe):
        parts = [node.this, node.expression]
    elif isinstance(node, exp.Concat) and not isinstance(node, exp.ConcatWs):
        parts = list(node.expressions)
    else:
        return None
    texts = [_text(part) for part in parts]
    return None if any(t is None for t in texts) else "".join(t or "" for t in texts)


def _selected(scope: Scope, column: exp.Column) -> tuple[Scope, exp.Expr] | None:
    """The CTE's or subquery's output a column is selected as, with its scope: its table
    alias's, or the one source of a column named without one. None when it reads a table
    or that output is not one."""
    sources = scope.sources
    if column.table:
        source = sources.get(column.table)
    elif len(sources) == 1:
        source = next(iter(sources.values()))
    else:
        return None
    if not isinstance(source, Scope) or not isinstance(source.expression, exp.Select):
        return None
    wanted = column.name.casefold()
    found = [p for p in source.expression.expressions if p.alias_or_name.casefold() == wanted]
    return (source, found[0]) if len(found) == 1 else None
