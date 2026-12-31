"""Building SQL as sqlglot expressions, never as text.

A value, a name or a fragment written by us goes into the tree as a node: a quote in a
value, a keyword in a name or a clause wrapped in another cannot change what the query
means. Queries are rendered for Trino (Athena) once, at the end.

`fragment` reads a short piece of Trino SQL with `:name` placeholders and puts nodes in
them; the pieces are ours, the nodes carry every value.
"""

from collections.abc import Iterable
from functools import cache

import sqlglot
from sqlglot import exp

DIALECT = "trino"
# What reading SQL raises where it does not read. A text in it that never ends ('O'Brien', SQL
# cut short) is told before anything is parsed, by an error that is no ParseError.
UNREAD = (sqlglot.errors.ParseError, sqlglot.errors.TokenError)


def name(text: str) -> exp.Identifier:
    return exp.to_identifier(text, quoted=True)


def column(alias: str | None, text: str) -> exp.Column:
    """`alias`.`text`, or the bare column when `alias` is None."""
    return exp.Column(
        this=name(text), table=exp.to_identifier(alias, quoted=False) if alias else None
    )


def table(database: str, text: str, alias: str | None = None) -> exp.Table:
    found = exp.Table(this=name(text), db=name(database))
    if alias:
        found.set("alias", exp.TableAlias(this=exp.to_identifier(alias, quoted=False)))
    return found


def read_instead(rows: exp.Query, relation: exp.Table) -> None:
    """Puts `rows` in its tree where `relation` stands, under the name it is read by. A join
    written inside another's right side (a LEFT JOIN b JOIN c ON ... ON ..., or b JOIN c in
    brackets) is held by the parser on the first of the two (b), so it goes to the rows with
    the name: left on the relation, c and every condition written with it would be gone from
    an SQL that still runs."""
    read = exp.Subquery(
        this=rows, alias=exp.TableAlias(this=exp.to_identifier(relation.alias_or_name))
    )
    read.set("joins", relation.args.get("joins"))
    relation.replace(read)


def made_by_with(relation: exp.Table) -> bool:
    """Whether `relation`, named without a database, is a query that a WITH makes and that
    can be read where it stands: one of a WITH around it, listed before the query it is read
    in, or that query itself in a recursive WITH. The engine takes any other such name for a
    table of its own default database, even where a WITH elsewhere in the statement makes a
    query of that name. A recursive query with a WITH in it that makes its name again is no
    longer one the engine is sure to read by its name anywhere in it (Trino 478)."""
    wanted = relation.name.lower()

    def makes(queries: Iterable[exp.Expr]) -> bool:
        return any(query.alias.lower() == wanted for query in queries)

    at: exp.Expr = relation
    while (around := at.parent) is not None:
        if isinstance(around, exp.With):
            place = next(i for i, query in enumerate(around.expressions) if query is at)
            itself = around.args.get("recursive") and makes([at])
            if makes(around.expressions[:place]) or (
                itself and not makes(at.this.find_all(exp.CTE))
            ):
                return True
        elif (made := around.args.get("with_")) is not None and made is not at:
            if makes(made.expressions):
                return True
        at = around
    return False


def string(value: str) -> exp.Literal:
    return exp.Literal.string(value)


def number(value: float | int | str) -> exp.Literal:
    return exp.Literal.number(value)


def cast(value: exp.Expr, to: str) -> exp.Cast:
    """`value` as a `to`: once where it is cast to that type already, and again where it is a
    DECIMAL of other places, any two of which sqlglot's own cast takes for one type."""
    kind = exp.DataType.build(to, dialect=DIALECT)
    if isinstance(value, exp.Cast) and kind.is_type("decimal") and value.to != kind:
        return exp.Cast(this=value.copy(), to=kind)
    return exp.cast(value.copy(), to, dialect=DIALECT)


@cache
def _parsed(template: str) -> exp.Expr:
    return sqlglot.parse_one(template, dialect=DIALECT)


def fragment(template: str, **nodes: exp.Expr) -> exp.Expr:
    """`template` (Trino) with each `:name` replaced by a copy of its node."""
    tree = _parsed(template).copy()

    def fill(node: exp.Expr) -> exp.Expr:
        if isinstance(node, exp.Placeholder) and node.name in nodes:
            return nodes[node.name].copy()
        return node

    return tree.transform(fill, copy=False)


def iso_day(ref: exp.Expr) -> exp.Expr:
    """Text written as 2026-07-01 (a time after it or not) as a DATE; else NULL."""
    return fragment("try(date(substr(CAST(:r AS VARCHAR), 1, 10)))", r=ref)


# The texts that write a time whole, by a clock of 24 hours. A day alone, or with a blank, a T, a
# zone or an offset after it, writes none, though the engine reads each as the day's midnight; nor
# does a time with an offset, which it reads as if it said none.
ISO_INSTANT = (
    r"^\s*([0-9]{4}-[0-9]{2}-[0-9]{2}[ T]([01][0-9]|2[0-3]):[0-5][0-9]"
    r"(:[0-5][0-9](\.[0-9]+)?)?Z?)\s*$"
)
COMPACT_INSTANT = r"^\s*([0-9]{8}([01][0-9]|2[0-3])[0-5][0-9][0-5][0-9])\s*$"


def iso_instant(ref: exp.Expr) -> exp.Expr:
    """Text written as an ISO time (2026-07-31T04:58:44.921Z, or with a space, no zone) as
    a TIMESTAMP to the microsecond, what is below it cut and never rounded up; else NULL."""
    return fragment(
        "try(CAST(replace(replace(substr(regexp_extract(CAST(:r AS VARCHAR), :form, 1), 1, 26),"
        " 'T', ' '), 'Z', '') AS TIMESTAMP(6)))",
        r=ref,
        form=string(ISO_INSTANT),
    )


def compact_instant(ref: exp.Expr) -> exp.Expr:
    """Text written as 20260731045844 as a TIMESTAMP; else NULL."""
    return fragment(
        "try(date_parse(regexp_extract(CAST(:r AS VARCHAR), :form, 1), '%Y%m%d%H%i%s'))",
        r=ref,
        form=string(COMPACT_INSTANT),
    )


def compact_day(ref: exp.Expr) -> exp.Expr:
    """Text written as 20260701 (a time after it or not) as a DATE; else NULL."""
    return fragment(
        "try(CAST(date_parse(substr(CAST(:r AS VARCHAR), 1, 8), '%Y%m%d') AS DATE))", r=ref
    )


def text_day(ref: exp.Expr) -> exp.Expr:
    """Text written either way as a DATE: its form not known."""
    return fragment("coalesce(:a, :b)", a=iso_day(ref), b=compact_day(ref))


def all_of(conditions: list[exp.Expr]) -> exp.Expr | None:
    """The conditions joined with AND, each wrapped so none binds into another."""
    kept = [c for c in conditions if c is not None]
    if not kept:
        return None
    return exp.and_(*(exp.paren(c.copy(), copy=False) if _loose(c) else c.copy() for c in kept))


def any_of(conditions: list[exp.Expr]) -> exp.Expr:
    return exp.or_(*(c.copy() for c in conditions))


def _loose(condition: exp.Expr) -> bool:
    return isinstance(condition, exp.Or)


def select(*items: exp.Expr) -> exp.Select:
    return exp.Select(expressions=[i.copy() for i in items])


def aliased(value: exp.Expr, text: str) -> exp.Alias:
    return exp.alias_(value.copy(), name(text), copy=False)


def subquery(query: exp.Query, alias: str) -> exp.Subquery:
    return exp.Subquery(
        this=query.copy(), alias=exp.TableAlias(this=exp.to_identifier(alias, quoted=False))
    )


def render(tree: exp.Expr) -> str:
    """`tree` as Trino SQL. sqlglot reads LOG10(x) and LOG(10, x) as one function and writes the
    second, which the engine works out as one natural logarithm divided by another:
    2.9999999999999996 of 1000, so that of what is 3 or more it is left out. It is written LOG10."""
    if any(_of_ten(log) for log in tree.find_all(exp.Log)):
        tree = exp.Paren(this=tree.copy())  # one that is the whole of it has a place too
        for log in list(tree.find_all(exp.Log)):
            if _of_ten(log):
                log.replace(exp.Anonymous(this="LOG10", expressions=[log.expression]))
        tree = tree.this
    return tree.sql(dialect=DIALECT)


def _of_ten(log: exp.Log) -> bool:
    base = log.this
    return isinstance(base, exp.Literal) and base.name == "10" and log.expression is not None


class Names:
    """Aliases for one query, each used once however deep it nests: t0, t1 … for joined
    tables, and a prefix of their own for the rest."""

    def __init__(self) -> None:
        self._next: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        index = self._next.get(prefix, 0)
        self._next[prefix] = index + 1
        return f"{prefix}{index}"


# A row's place in the order an answer is cut by (`cut_first`).
KEPT_AT = "kept_at"
# An output's position (from 1), whether descending, whether NULL first.
Key = tuple[int, bool, bool]


def cut_first(
    query: exp.Select, cut: list[Key], shown: list[Key], read: int, names: Names
) -> exp.Select:
    """`query`'s first `read` rows in the `cut` order, shown in the `shown` order but for
    the last of them, which is put first: an answer showing `read - 1` rows drops that
    one, and knows there were more. The orders are of `query`'s outputs, each named."""
    outputs = query.named_selects
    if not all(outputs) or len({*outputs, KEPT_AT}) != len(outputs) + 1:
        raise ValueError(f"cut_first: the outputs are not named apart: {outputs}")

    def ordered(keys: list[Key]) -> list[exp.Ordered]:
        return [
            exp.Ordered(this=column(None, outputs[p - 1]), desc=desc, nulls_first=first)
            for p, desc, first in keys
        ]

    place = exp.Window(this=exp.RowNumber(), order=exp.Order(expressions=ordered(cut)))
    numbered = select(*(column(None, o) for o in outputs), aliased(place, KEPT_AT)).from_(
        subquery(query, names("rows"))
    )
    at = column(None, KEPT_AT)
    return (
        select(*(column(None, o) for o in outputs))
        .from_(subquery(numbered, names("kept")))
        .where(exp.LTE(this=at, expression=number(read)))
        .order_by(
            exp.Ordered(this=exp.EQ(this=at.copy(), expression=number(read)), desc=True),
            *ordered(shown),
        )
    )


def uncut(query: exp.Expr) -> exp.Query | None:
    """The query `cut_first` cut, when `query` is such a cut (its rows numbered in an
    output named KEPT_AT, read up to a count): None for any other query."""
    if not isinstance(query, exp.Select):
        return None
    outer = query.args.get("from_")
    kept = outer.this if outer is not None else None
    if not isinstance(kept, exp.Subquery) or not isinstance(kept.this, exp.Select):
        return None
    numbered = kept.this
    if KEPT_AT not in numbered.named_selects:
        return None
    inner = numbered.args.get("from_")
    rows = inner.this if inner is not None else None
    if not isinstance(rows, exp.Subquery) or not isinstance(rows.this, exp.Query):
        return None
    where = query.args.get("where")
    if where is None or KEPT_AT not in {c.name for c in where.find_all(exp.Column)}:
        return None
    return rows.this
