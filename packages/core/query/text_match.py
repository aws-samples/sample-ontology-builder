"""A text's containment read whatever its letters' case, on every path: the compiler lowers `like`
so (plan/lower_values.compare), and SQL a model or Ontop wrote is read the same way before it runs:
'%Diabetes%' must not leave "... due to type 2 diabetes mellitus" out. One term contained
('%diabetes%') is that term as a word (query/words.py): "Prediabetes" is not diabetes. An exact
comparison (=, IN) stays exact: a code is its own case."""

import sqlglot
from sqlglot import exp

from core.query.words import by_pattern, contained_term, word_pattern
from core.sqltree import UNREAD


def _bare(node: exp.Expr) -> exp.Expr:
    """`node` without the case it was put in (LOWER or UPPER): both sides of a match are
    put in one (UPPER(d) LIKE LOWER('%DIABETES%') would match none)."""
    while isinstance(node, exp.Lower | exp.Upper):
        node = node.this
    return node


def said_not(like: exp.Expr) -> bool:
    """Whether a LIKE is written NOT LIKE. The parser keeps that NOT on the LIKE itself
    (`negate`); before an IN or a BETWEEN it is an exp.Not above, as is one written before the
    whole comparison (NOT d LIKE 'a')."""
    return bool(like.args.get("negate"))


def _matched(like: exp.Like) -> exp.Expr:
    text = exp.Lower(this=_bare(like.this).copy())
    pattern = _bare(like.expression)
    if (
        isinstance(pattern, exp.Literal)
        and pattern.is_string
        and not isinstance(like.parent, exp.Escape)  # REGEXP_LIKE takes no ESCAPE
    ):
        term = contained_term(pattern.name)
        if term is not None and by_pattern(term):
            word = exp.RegexpLike(this=text, expression=exp.Literal.string(word_pattern(term)))
            if not said_not(like):
                return word
            none = exp.Not(this=word)
            return exp.paren(none) if isinstance(like.parent, exp.Predicate) else none
    lowered = exp.Like(this=text, expression=exp.Lower(this=pattern.copy()))
    if said_not(like):
        lowered.set("negate", True)
    return lowered


def _lowered_already(this: exp.Expr, other: exp.Expr) -> bool:
    return isinstance(this, exp.Lower) and isinstance(other, exp.Lower)


def insensitive_like(sql: str) -> str:
    """`sql` with each LIKE (NOT LIKE as well) read on both sides lowered, a term
    contained as a word of the text, and each STRPOS containment lowered on both sides;
    as it was when it does not parse or holds none."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except UNREAD:
        return sql
    changed = False
    for node in list(tree.find_all(exp.Like, exp.StrPosition)):
        if isinstance(node, exp.Like):
            this, other = node.this, node.expression
            replaced = _matched(node)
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
