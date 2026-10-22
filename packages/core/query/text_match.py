"""A text's containment read whatever its letters' case, on every path: the compiler
lowers `like` so (plan/lower_values.compare), and SQL a model or Ontop wrote is read the
same way before it runs. '%Diabetes%' left "... due to type 2 diabetes mellitus" out
(2026-10-22, Synthea: 6 patients for 8). One term contained ('%diabetes%') is that term as
a word (query/words.py): "Prediabetes" is not diabetes. An exact comparison (=, IN) stays
exact: a code is its own case."""

import sqlglot
from sqlglot import exp

from core.query.words import bounded, contained_term, word_pattern


def _bare(node: exp.Expr) -> exp.Expr:
    """`node` without the case it was put in (LOWER or UPPER): both sides of a match are
    put in one (review c550633f2 C4: UPPER(d) LIKE LOWER('%DIABETES%') matched none)."""
    while isinstance(node, exp.Lower | exp.Upper):
        node = node.this
    return node


def _matched(this: exp.Expr, other: exp.Expr) -> exp.Expr:
    text = exp.Lower(this=_bare(this).copy())
    pattern = _bare(other)
    if isinstance(pattern, exp.Literal) and pattern.is_string:
        term = contained_term(pattern.name)
        if term is not None and bounded(term):
            return exp.RegexpLike(this=text, expression=exp.Literal.string(word_pattern(term)))
    return exp.Like(this=text, expression=exp.Lower(this=pattern.copy()))


def _lowered_already(this: exp.Expr, other: exp.Expr) -> bool:
    return isinstance(this, exp.Lower) and isinstance(other, exp.Lower)


def insensitive_like(sql: str) -> str:
    """`sql` with each LIKE (NOT LIKE as well) read on both sides lowered, a term
    contained as a word of the text, and each STRPOS containment lowered on both sides;
    as it was when it does not parse or holds none."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except sqlglot.errors.ParseError:
        return sql
    changed = False
    for node in list(tree.find_all(exp.Like, exp.StrPosition)):
        if isinstance(node, exp.Like):
            this, other = node.this, node.expression
            replaced = _matched(this, other)
            if isinstance(replaced, exp.Like) and _lowered_already(this, other):
                continue
            node.replace(replaced)
        else:
            this, other = node.this, node.args.get("substr")
            if other is None or _lowered_already(this, other):
                continue
            node.set("this", exp.Lower(this=_bare(this).copy()))
            node.set("substr", exp.Lower(this=_bare(other).copy()))
        changed = True
    return tree.sql("trino") if changed else sql
