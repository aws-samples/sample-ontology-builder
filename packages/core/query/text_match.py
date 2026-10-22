"""A text's containment read whatever its letters' case, on every path: the compiler
lowers `like` so (plan/lower_values.compare), and SQL a model or Ontop wrote is read the
same way before it runs. '%Diabetes%' left "... due to type 2 diabetes mellitus" out
(2026-10-22, Synthea: 6 patients for 8). An exact comparison (=, IN) stays exact: a
code is its own case."""

import sqlglot
from sqlglot import exp


def _lowered(node: exp.Expr) -> exp.Expr:
    if isinstance(node, exp.Lower | exp.Upper):
        return node
    return exp.Lower(this=node.copy())


def insensitive_like(sql: str) -> str:
    """`sql` with each LIKE (NOT LIKE as well) and STRPOS containment comparing both
    sides lowered; as it was when it does not parse or holds none."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except sqlglot.errors.ParseError:
        return sql
    changed = False
    for node in list(tree.find_all(exp.Like, exp.StrPosition)):
        if isinstance(node, exp.Like):
            this, other = node.this, node.expression
            if isinstance(this, exp.Lower) and isinstance(other, exp.Lower):
                continue
            node.set("this", _lowered(this))
            node.set("expression", _lowered(other))
        else:
            this, other = node.this, node.args.get("substr")
            if other is None or (isinstance(this, exp.Lower) and isinstance(other, exp.Lower)):
                continue
            node.set("this", _lowered(this))
            node.set("substr", _lowered(other))
        changed = True
    return tree.sql("trino") if changed else sql
