"""Building SQL as sqlglot expressions, never as text.

A value, a name or a fragment written by us goes into the tree as a node: a quote in a
value, a keyword in a name or a clause wrapped in another cannot change what the query
means. Queries are rendered for Trino (Athena) once, at the end.

`fragment` reads a short piece of Trino SQL with `:name` placeholders and puts nodes in
them; the pieces are ours, the nodes carry every value.
"""

from functools import cache

import sqlglot
from sqlglot import exp

DIALECT = "trino"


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


def string(value: str) -> exp.Literal:
    return exp.Literal.string(value)


def number(value: float | int | str) -> exp.Literal:
    return exp.Literal.number(value)


def cast(value: exp.Expression, to: str) -> exp.Cast:
    return exp.cast(value.copy(), to, dialect=DIALECT)


@cache
def _parsed(template: str) -> exp.Expression:
    return sqlglot.parse_one(template, dialect=DIALECT)


def fragment(template: str, **nodes: exp.Expression) -> exp.Expression:
    """`template` (Trino) with each `:name` replaced by a copy of its node."""
    tree = _parsed(template).copy()

    def fill(node: exp.Expression) -> exp.Expression:
        if isinstance(node, exp.Placeholder) and node.name in nodes:
            return nodes[node.name].copy()
        return node

    return tree.transform(fill, copy=False)


def all_of(conditions: list[exp.Expression]) -> exp.Expression | None:
    """The conditions joined with AND, each wrapped so none binds into another."""
    kept = [c for c in conditions if c is not None]
    if not kept:
        return None
    return exp.and_(*(exp.paren(c.copy(), copy=False) if _loose(c) else c.copy() for c in kept))


def any_of(conditions: list[exp.Expression]) -> exp.Expression:
    return exp.or_(*(c.copy() for c in conditions))


def _loose(condition: exp.Expression) -> bool:
    return isinstance(condition, exp.Or)


def select(*items: exp.Expression) -> exp.Select:
    return exp.Select(expressions=[i.copy() for i in items])


def aliased(value: exp.Expression, text: str) -> exp.Alias:
    return exp.alias_(value.copy(), name(text), copy=False)


def subquery(query: exp.Query, alias: str) -> exp.Subquery:
    return exp.Subquery(
        this=query.copy(), alias=exp.TableAlias(this=exp.to_identifier(alias, quoted=False))
    )


def render(tree: exp.Expression) -> str:
    return tree.sql(dialect=DIALECT)


class Names:
    """Aliases for one query, each used once however deep it nests: t0, t1 … for joined
    tables, and a prefix of their own for the rest."""

    def __init__(self) -> None:
        self._next: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        index = self._next.get(prefix, 0)
        self._next[prefix] = index + 1
        return f"{prefix}{index}"
