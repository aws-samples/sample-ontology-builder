"""Figures aggregated apart, met on their breakdown: the groups of each part joined on
the same dimension values (d0, d1 …), a value one part lacks left empty.

Drill-across (figures of different tables) and figures moved in time (this period and
the one before) both meet this way.
"""

from sqlglot import exp

from knoria_core.sqltree import cast, string, subquery
from knoria_core.sqltree import column as col

# Stands for a missing value when joining the groups of two parts: NULL meets NULL.
_MISSING = string("∅")


def merged(column: str, among: list[str], parts: int, typed: bool = False) -> exp.Expression:
    """The column as the parts that hold it give it: the first that has a value. `typed`:
    of the column's own type, every part reading the same column (a breakdown shown);
    else as text, how the parts are met (a time bucket of several dates)."""
    if parts == 1:
        return col(among[0], column)
    values = [col(a, column) if typed else cast(col(a, column), "VARCHAR") for a in among]
    return exp.Coalesce(this=values[0], expressions=values[1:]) if len(values) > 1 else values[0]


def meet(parts: list[tuple[str, exp.Query]], dimensions: int) -> exp.Expression:
    """FROM the first part, each next one joined FULL OUTER on every dimension."""
    first_alias, first = parts[0]
    source: exp.Expression = subquery(first, first_alias)
    joins = []
    for k in range(1, len(parts)):
        alias, query = parts[k]
        before = [a for a, _ in parts[:k]]
        if dimensions:
            on = exp.and_(
                *(
                    exp.EQ(
                        this=exp.Coalesce(
                            this=merged(f"d{i}", before, len(parts)), expressions=[_MISSING.copy()]
                        ),
                        expression=exp.Coalesce(
                            this=cast(col(alias, f"d{i}"), "VARCHAR"), expressions=[_MISSING.copy()]
                        ),
                    )
                    for i in range(dimensions)
                )
            )
            joins.append(exp.Join(this=subquery(query, alias), on=on, side="FULL", kind="OUTER"))
        else:
            joins.append(exp.Join(this=subquery(query, alias), kind="CROSS"))
    query = exp.Select().from_(source)
    for join in joins:
        query = query.join(join)
    return query
