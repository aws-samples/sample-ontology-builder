"""Definition table over.top_share, lowered: the inner rows each read once for every percent, with,
for each ranking, whether the row is in its top share there.

    SELECT d0, …, m0, …, p, k0 AND 100 * (n0 - 1) < of0 * p AS s0, …
    FROM (SELECT *, <kept> AS k0,
                 row_number() OVER (PARTITION BY <within>, <kept> ORDER BY …) AS n0,
                 count(*) OVER (PARTITION BY <within>, <kept>) AS of0, …
          FROM (<inner>) AS q) AS r
    CROSS JOIN (VALUES 1, 3) AS t(p)

A row is ranked among those of its outer group that the measure's own conditions keep and
whose figure is above 0 (`kept`, also a key of the window, so the others are apart), the
highest first and ties by the inner dimensions (NULL last); it is in the share at p when
its place is within ceil(n * p / 100), said without a division: place - 1 < n * p / 100,
exact on an exact p. Each scope reads one source, its columns not qualified.
"""

from collections.abc import Mapping

from sqlglot import exp

from core.query.plan.digits import Made, ordered_by
from core.query.plan.lower_values import compare
from core.query.plan.nodes import InnerRows
from core.sqltree import Names, aliased, all_of, fragment, name, number, subquery
from core.sqltree import column as col


def ranked_rows(
    names: Names, inner: exp.Select, rows: InnerRows, made: Mapping[str, Made]
) -> exp.Select:
    """The inner query's rows (`inner`, its outputs the inner positions, its figures `made` so) as
    the top share reads them: once for each percent, each ranking's share column beside."""
    shares = rows.shares
    assert shares is not None
    picked: list[exp.Expr] = [exp.Star()]
    for i, r in enumerate(shares.ranks):
        figure = col(None, r.by)
        above = exp.GT(this=figure, expression=number(0))
        kept = all_of([*(compare(p, col(None, p.column.name)) for p in r.conditions), above])
        assert kept is not None
        within = [*(col(None, w) for w in shares.within), exp.paren(kept.copy())]
        order = exp.Order(
            expressions=[
                exp.Ordered(this=ordered_by(figure.copy(), made[r.by]), desc=True),
                *(exp.Ordered(this=col(None, d), nulls_first=False) for d in shares.order),
            ]
        )
        picked += [
            aliased(kept, f"k{i}"),
            aliased(exp.Window(this=exp.RowNumber(), partition_by=within, order=order), f"n{i}"),
            aliased(
                exp.Window(this=fragment("count(*)"), partition_by=[w.copy() for w in within]),
                f"of{i}",
            ),
        ]
    ranked = exp.Select(expressions=picked).from_(subquery(inner, names("q")))
    shared = {r.name for r in shares.ranks}
    columns = [c.name for c in rows.table.knowledge.columns]
    tier = col(None, shares.tier)
    items: list[exp.Expr] = [col(None, c) for c in columns if c not in shared]
    for i, r in enumerate(shares.ranks):
        place = exp.paren(exp.Sub(this=col(None, f"n{i}"), expression=number(1)))
        cut = exp.LT(
            this=exp.Mul(this=number(100), expression=place),
            expression=exp.Mul(this=col(None, f"of{i}"), expression=tier.copy()),
        )
        items.append(aliased(exp.and_(col(None, f"k{i}"), cut), r.name))
    percents = exp.Values(
        expressions=[exp.Tuple(expressions=[number(f"{p:f}")]) for p in shares.percents],
        alias=exp.TableAlias(this=exp.to_identifier(names("t")), columns=[name(shares.tier)]),
    )
    return (
        exp.Select(expressions=items)
        .from_(subquery(ranked, names("r")))
        .join(percents, join_type="CROSS")
    )
