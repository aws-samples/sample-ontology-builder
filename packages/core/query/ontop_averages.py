"""An average of no value is no value, on the SPARQL path as on the others (definition
table D6): not the 0 SPARQL makes of it.

SPARQL 1.1 says the average of nothing is 0, so Ontop writes that 0 wherever an average may
have nothing to read: COALESCE(AVG(x), 0) in its SQL, COALESCE2(avg1,"0"^^BIGINT) in the head
the answer's columns are made by. Shown, it is a score of 0 nobody gave; under another
average (AVG(COALESCE(avg1, 0)) over the groups) it pulls a figure down that has values. The
average is left as SQL has it, NULL: what is made of it is no value, a comparison with it
keeps no row, and it is ranked last whichever way (D11).

The 0 is a whole number, and beside a column of whole numbers Ontop reads the average
itself as one: v > CAST(COALESCE(avg1, 0) AS BIGINT) compares with 4 where the average is
3.6. That cast is of the 0 only, and goes with it.

What the SPARQL asks itself stays. Its own COALESCE is written around Ontop's, over the
term's text (COALESCE(CAST(… AS VARCHAR), '0')), and a whole number asked of an average
(xsd:integer, FLOOR) in another form. One question is lost in translation: BOUND of an
average is always true to Ontop, so IF(BOUND(?m), ?m, 0) comes back as the average alone.
Where the SPARQL tests one so, Ontop's 0 is left.

A sum's 0 stays too: a sum of no rows is 0 (D6).
"""

import re
from typing import Any

import sqlglot
from sqlglot import exp

from core.query.ontop_depth import shallower
from core.query.sparql import _algebra, _nodes, _variables
from core.sqltree import UNREAD

_WHOLE = frozenset({exp.DataType.Type.BIGINT, exp.DataType.Type.INT})
# The cast of the head's 0, by the type the average has: DECIMAL(38, 18)ToBIGINT(…),
# DOUBLE PRECISIONToBIGINT(…).
_AS_WHOLE = r"(?:DECIMAL\(\d+, ?\d+\)|[A-Z]+(?: [A-Z]+)*)To(?:BIGINT|INTEGER)\("


def without_filled_averages(sparql: str, sql: str, head: str | None) -> tuple[str, str | None]:
    """Ontop's SQL and head with each average of no value left as none; as they were when
    the SQL does not parse, fills none, or the SPARQL asks whether an average is bound."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except RecursionError:
        sql, tree = shallower(sql)
    except UNREAD:
        return sql, head
    fills = [f for f in tree.find_all(exp.Coalesce) if _fills(f) and _averaged(f.this)]
    averages = _averages(tree)
    named = "|".join(re.escape(name) for name in averages)
    filled = rf'COALESCE2\(({named}),"0"\^\^(?:BIGINT|INTEGER)\)'
    said = bool(head and averages and re.search(filled, head))
    if not (fills or said) or _asks_whether_bound(sparql):
        return sql, head
    for fill in reversed(fills):  # the innermost first: one average may read another
        _unfill(fill)
    if head and said:
        head = re.sub(rf"{_AS_WHOLE}{filled}\)|{filled}", lambda m: m[1] or m[2], head)
    return tree.sql("trino") if fills else sql, head


def _fills(fill: exp.Coalesce) -> bool:
    """Whether a COALESCE is Ontop's own: its default the number 0 (a SPARQL's own is over
    a term's text, '0')."""
    default = fill.expressions[0] if len(fill.expressions) == 1 else None
    return isinstance(default, exp.Literal) and not default.is_string and default.name == "0"


def _unfill(fill: exp.Coalesce) -> None:
    """The average in the place of its fill, the fill's cast to a whole number with it, and
    last where the rows are ordered by it."""
    above = fill.parent
    filled = above if isinstance(above, exp.Cast) and above.to.this in _WHOLE else fill
    ordered = filled.find_ancestor(exp.Ordered, exp.Select)
    if isinstance(ordered, exp.Ordered):
        ordered.set("nulls_first", False)
    filled.replace(fill.this)


def _averaged(node: exp.Expr) -> bool:
    """Whether `node` is an average, or a subquery's column that is one."""
    node = node.unnest()
    select = node.find_ancestor(exp.Select)
    if not isinstance(node, exp.Column) or select is None:
        return isinstance(node, exp.Avg)
    read = [select.args.get("from_"), *(select.args.get("joins") or [])]
    return any(
        isinstance(source.this, exp.Subquery)
        and source.this.alias == node.table
        and node.name in _averages(source.this.unnest())
        for source in read
        if source is not None
    )


def _averages(query: exp.Expr) -> list[str]:
    """The names of a query's outputs that are averages: in each arm of a UNION, whose
    outputs are read by their place."""
    arms = _arms(query)
    if not arms:
        return []
    return [
        item.alias_or_name
        for place, item in enumerate(arms[0].selects)
        if all(len(arm.selects) > place and _averaged(arm.selects[place].unalias()) for arm in arms)
    ]


def _arms(query: exp.Expr) -> list[exp.Select]:
    query = query.unnest()
    if isinstance(query, exp.SetOperation):
        return [*_arms(query.left), *_arms(query.right)]
    return [query] if isinstance(query, exp.Select) else []


def _asks_whether_bound(sparql: str) -> bool:
    """Whether the SPARQL asks if a variable an average makes is bound."""
    nodes = list(_nodes(_algebra(sparql)))
    made: set[Any] = {
        a["res"]
        for node in nodes
        if node.name == "AggregateJoin"
        for a in node["A"]
        if a.name == "Aggregate_Avg"
    }
    named = [(node["var"], _variables(node["expr"])) for node in nodes if node.name == "Extend"]
    while more := {name for name, read in named if read & made} - made:
        made |= more
    return any(node.name == "Builtin_BOUND" and node["arg"] in made for node in nodes)
