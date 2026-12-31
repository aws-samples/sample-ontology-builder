"""A number Ontop writes as a text read as the number it is, and a number in a text written as
people write one.

An RDF value is a text beside its type. SPARQL's IF(?r > 1, ?r, 1) is a decimal on one row and
an integer on another, so Ontop gives the texts of both in one column and their types apart:

    CASE WHEN (a / b) > 1 THEN CAST((a / b) AS VARCHAR) ELSE '1' END

An answer shows a number there, and what reads it (an order, a rounding, a figure made of it)
reads one. The warehouse takes the values of a CASE, an IF or a COALESCE of one type only, and
refuses a number beside a text before it runs (TYPE_MISMATCH), so they are read as numbers all
together, each being one, or stay the texts Ontop wrote (as_numbers).

Where a text is what is meant (a share joined to a "%", a number on one row and a word on
another), a number in it is written in digits (in_digits): Athena writes a DOUBLE of ten million
or more, or under a thousandth, in exponents (12345678.9 is 1.23456789E7), and Trino every one
(12.5 is 1.25E1). Both were asked on 2026-12-31.
"""

import re

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from core.query.exact_numbers import DOUBLE, NumberKinds, kind_of_type
from core.sqltree import DIALECT, cast, fragment

# A number as SPARQL and SQL write one. A code of digits is none: 007 is not 7.
_NUMBER = re.compile(r"[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")
_ARITHMETIC = (exp.Add, exp.Sub, exp.Mul, exp.Div)
_JOINED = (exp.DPipe, exp.Concat)
_MATCHED = (exp.Like, exp.ILike)
_COMPARED = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.NullSafeEQ, exp.NullSafeNEQ)
# What reads a number as well as its text: how many there are, the least and the greatest.
_READS_EITHER = (exp.Count, exp.Min, exp.Max)


def number(text: str) -> exp.Expr | None:
    """The number a text writes, a whole one with no point (1.0 is 1); None where it writes
    none."""
    if not _NUMBER.fullmatch(text):
        return None
    whole, _, rest = text.partition(".")
    return exp.Literal.number(whole if rest and not rest.strip("0") else text)


def digits(value: exp.Expr, kind: str | None) -> exp.Expr:
    """A number (of that kind, exact_numbers.NumberKinds) as a text people read: a DOUBLE by its
    15 significant digits and no exponent, to ten decimals, its last zeros left out (12.5, 100);
    one past what a decimal holds, and any other number, as Trino writes it."""
    if kind != DOUBLE:
        return cast(value, "VARCHAR")
    return fragment(
        "COALESCE(regexp_replace(CAST(TRY_CAST(format('%.14e', :x) AS DECIMAL(38, 10)) AS "
        "VARCHAR), '[.]?0+$', ''), CAST(:x AS VARCHAR))",
        x=value,
    )


def values(node: exp.Expr) -> list[exp.Expr]:
    """What a CASE, an IF or a COALESCE gives one of, those of one inside it in its place; the
    node alone where it is none of these."""
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Case):
        ones = [*(i.args.get("true") for i in node.args["ifs"]), node.args.get("default")]
    elif isinstance(node, exp.If):
        ones = [node.args.get("true"), node.args.get("false")]
    elif isinstance(node, exp.Coalesce):
        ones = [node.this, *node.expressions]
    else:
        return [node]
    return [value for one in ones if one is not None for value in values(one)]


def _whole(node: exp.Expr) -> exp.Expr:
    """The outermost CASE, IF or COALESCE a node is a value of (not what one tests); the node
    itself where there is none."""
    while (above := node.parent) is not None and (
        isinstance(above, exp.Paren | exp.Coalesce)
        or (isinstance(above, exp.If) and node.arg_key in ("true", "false"))
        or (isinstance(above, exp.Case) and node.arg_key in ("ifs", "default"))
    ):
        node = above
    return node


def _to_text(node: exp.Expr) -> bool:
    return isinstance(node, exp.Cast) and node.to.is_type(exp.DataType.Type.VARCHAR)


def _reader(node: exp.Expr) -> exp.Expr | None:
    """What reads a value, its parentheses and a DISTINCT or an ORDER BY of an aggregate's own
    aside."""
    above = node.parent
    while isinstance(above, exp.Paren | exp.Distinct) or (
        isinstance(above, exp.Order) and isinstance(above.parent, exp.AggFunc)
    ):
        above = above.parent
    return above


def _read_as_text(node: exp.Expr) -> bool:
    """Whether a value is read as a text: joined to one, matched, cut or cast to no number."""
    above = _reader(node)
    if isinstance(above, exp.Cast):
        return kind_of_type(above.to.sql(dialect=DIALECT)) is None
    return isinstance(above, _JOINED + _MATCHED) or (
        isinstance(above, exp.Func) and not isinstance(above, _READS_EITHER)
    )


def _shared(node: exp.Expr) -> bool:
    """Whether a value is a column of a set operation, whose other queries give texts there."""
    above = _reader(node)
    select = above.parent if isinstance(above, exp.Alias) else above
    holder = select.parent if isinstance(select, exp.Select) else None
    while isinstance(holder, exp.Paren | exp.Subquery) and not holder.alias:
        holder = holder.parent
    return isinstance(holder, exp.SetOperation)


def _of_one_type(text: exp.Expr) -> list[exp.Expr]:
    """The values that are of one type where a text is: its own, and those it is compared with."""
    above = _reader(text)
    if isinstance(above, _COMPARED):
        return [*values(above.this), *values(above.expression)]
    return values(text)


def texts(tree: exp.Expr) -> list[exp.Expr]:
    """What Ontop gives as a text, each whole: a cast to VARCHAR, the choice one or a text
    written out is a value of, and a column joined to a text."""
    found: dict[int, exp.Expr] = {}
    for node in tree.find_all(exp.Cast, exp.Literal, exp.Column):
        whole = _whole(node)
        if isinstance(node, exp.Column):
            given = isinstance(_reader(node), _JOINED)
        elif isinstance(node, exp.Literal):
            given = node.is_string and whole is not node
        else:
            given = _to_text(node)
        if given:
            found.setdefault(id(whole), whole)
    return list(found.values())


def is_text(value: exp.Expr, kinds: NumberKinds, depth: int = 0) -> bool:
    """Whether a value is known to be a text: each it may be is cast to one, joined of some or
    written out, or a column of an inner query that gives one, in each query of a set operation."""

    def given(one: exp.Expr) -> bool:
        if isinstance(one, exp.Literal):
            return one.is_string
        if not isinstance(one, exp.Column):
            return _to_text(one) or isinstance(one, (*_JOINED, exp.RegexpReplace))
        scope = kinds.scope_of(one)
        read = None if scope is None else kinds.source(scope, one)
        if read is None or not isinstance(read[1], Scope):
            return False
        found = _named(read[1].expression, one.name.lower())
        return bool(found) and all(is_text(each, kinds, depth + 1) for each in found)

    ones = [one for one in values(value) if not isinstance(one, exp.Null)]
    return depth < 16 and bool(ones) and all(given(one) for one in ones)


def _named(query: exp.Expr, name: str) -> list[exp.Expr]:
    """What a query gives under a name: of a set operation, each of its queries at the place the
    first names so. Empty where it is not told (a star, a name given twice)."""

    def selects(node: exp.Expr) -> list[exp.Select]:
        node = node.unnest()
        if isinstance(node, exp.SetOperation):
            return [*selects(node.this), *selects(node.expression)]
        return [node] if isinstance(node, exp.Select) else []

    every = [select.selects for select in selects(query)]
    if not every or any(item.is_star for items in every for item in items):
        return []
    places = [n for n, item in enumerate(every[0]) if item.alias_or_name.lower() == name]
    if len(places) != 1 or any(len(items) <= places[0] for items in every):
        return []
    return [items[places[0]].unalias() for items in every]


def _number(value: exp.Expr, kinds: NumberKinds) -> exp.Expr | None:
    """The number a value of a text writes: what a cast to text casts, the number written out, a
    column an inner query gives as a number; None for any other text."""
    if isinstance(value, exp.Literal):
        return number(value.name) if value.is_string else value
    read = value.this.unnest() if _to_text(value) else value
    known = isinstance(read, (exp.Null, *_ARITHMETIC)) or kinds.kind(read) is not None
    return read if known else None


def _computed(text: exp.Expr) -> bool:
    """Whether a text is of a value the query makes: one of several, or a figure's own. A
    column's own may be a code."""
    ones = values(text)
    read = ones[0]
    while isinstance(read, exp.Paren | exp.Cast):
        read = read.this
    return len(ones) > 1 or (_to_text(ones[0]) and not isinstance(read, exp.Column))


def as_numbers(given: list[exp.Expr], kinds: NumberKinds) -> tuple[bool, list[exp.Expr]]:
    """The texts `given` (texts) read as numbers where every value of each writes one and nothing
    reads it as a text: whether any was, and those that stay texts a number may be written in
    (in_digits). A column alone cast to text is a code's text and stays one; so does a choice of
    texts written out and nothing else (which its type tells apart: query/ontop_head.py)."""
    # An inner query's first: a column of it read outside is then the number it has become.
    rank = {id(scope.expression): n for n, scope in enumerate(kinds.scopes)}

    def inner_first(node: exp.Expr) -> int:
        scope = kinds.scope_of(node)
        return len(rank) if scope is None else rank[id(scope.expression)]

    changed, stay = False, []
    for text in sorted(given, key=inner_first):
        if text.parent is None:
            continue  # read already, with the one it is compared with
        ones = _of_one_type(text)
        numbers = [_number(one, kinds) for one in ones]
        known = any(not isinstance(one, exp.Literal | exp.Null) for one in ones)
        if _shared(text):
            continue  # as Ontop wrote it: what reads the column reads the number of it
        if None in numbers or not (known and _computed(text)) or _read_as_text(text):
            stay.append(text)
            continue
        for one, read in zip(ones, numbers, strict=True):
            if read is not None and read is not one:
                one.replace(exp.Paren(this=read) if isinstance(read, exp.Binary) else read)
                changed = True
    return changed, stay


def in_digits(stay: list[exp.Expr], kinds: NumberKinds) -> bool:
    """Each number in a text that stays one (as_numbers) written in digits: a DOUBLE cast to
    text, and a column an inner query now gives as a number. A column alone cast to text is
    left as it is where it is shown or compared (a key). Whether any was."""
    changed = False
    for text in stay:
        ones = values(text)
        compared = isinstance(_reader(text), _COMPARED) and _computed(text)
        if len(ones) == 1 and not (_read_as_text(text) or compared):
            continue
        for one in ones:
            if _to_text(one) and kinds.kind(one.this) == DOUBLE:
                one.replace(digits(one.this, DOUBLE))
            elif isinstance(one, exp.Column) and (kind := kinds.kind(one)) is not None:
                one.replace(digits(one, kind))
            else:
                continue
            changed = True
    return changed
