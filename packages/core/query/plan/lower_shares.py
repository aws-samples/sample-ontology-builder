"""정의 표 over.top_share, lowered: the inner rows each read once for every percent, with,
for each ranked measure, whether the row is in its top share there.

    SELECT r.d0, …, r.m0, …, t.p,
           CASE WHEN r.k0 = 1 AND 100 * (r.n0 - 1) < r.of0 * t.p THEN 1 ELSE 0 END AS s0, …
    FROM (SELECT q.*, <kept>, row_number() OVER (…) AS n0, count(*) OVER (…) AS of0, …
          FROM (<inner>) AS q) AS r
    CROSS JOIN (VALUES 1, 3) AS t(p)

A row is ranked among those of its outer group that the measure's own conditions keep and
whose figure is above 0 (`kept`, also a key of the window, so the others are apart), the
highest first and ties by the inner dimensions; it is in the share at p when its place is
within ⌈n·p/100⌉, said without a division: place - 1 < n·p/100, exact on an exact p.
"""

from sqlglot import exp

from core.query.plan.lower_rows import _Query, condition
from core.query.plan.nodes import InnerRows
from core.sqltree import Names, aliased, all_of, name, number, subquery
from core.sqltree import column as col


def ranked_rows(names: Names, inner: exp.Select, rows: InnerRows, drop_hidden: bool) -> exp.Select:
    """The inner query's rows (`inner`, its outputs the inner positions) as the top share
    reads them: once for each percent, each ranked measure's share column beside."""
    shares = rows.shares
    assert shares is not None
    q = names("q")
    own = _Query(names, base=q, aliases={(): q}, drop_hidden=drop_hidden)
    picked: list[exp.Expr] = [exp.Column(this=exp.Star(), table=exp.to_identifier(q, quoted=False))]
    for i, r in enumerate(shares.ranks):
        figure = col(q, r.by)
        kept = all_of(
            [*(condition(own, p) for p in r.conditions), exp.GT(this=figure, expression=number(0))]
        )
        assert kept is not None
        flag = exp.Case(ifs=[exp.If(this=kept, true=number(1))], default=number(0))
        within = [col(q, w) for w in shares.within] + [flag.copy()]
        order = exp.Order(
            expressions=[
                exp.Ordered(this=figure.copy(), desc=True, nulls_first=False),
                *(exp.Ordered(this=col(q, d), nulls_first=False) for d in shares.order),
            ]
        )
        picked += [
            aliased(flag, f"k{i}"),
            aliased(exp.Window(this=exp.RowNumber(), partition_by=within, order=order), f"n{i}"),
            aliased(
                exp.Window(
                    this=exp.Count(this=exp.Star()),
                    partition_by=[w.copy() for w in within],
                ),
                f"of{i}",
            ),
        ]
    r_alias, t_alias = names("r"), names("t")
    ranked = exp.Select(expressions=picked).from_(subquery(inner, q))
    columns = [c.name for c in rows.table.knowledge.columns]
    plain = [c for c in columns if c != shares.tier and c not in {s.name for s in shares.ranks}]
    tier = col(t_alias, shares.tier)
    items: list[exp.Expr] = [col(r_alias, c) for c in plain]
    items.append(aliased(tier, shares.tier))
    for i, r in enumerate(shares.ranks):
        place = exp.Sub(this=col(r_alias, f"n{i}"), expression=number(1))
        cut = exp.LT(
            this=exp.Mul(this=number(100), expression=exp.paren(place)),
            expression=exp.Mul(this=col(r_alias, f"of{i}"), expression=tier.copy()),
        )
        inside = exp.and_(exp.EQ(this=col(r_alias, f"k{i}"), expression=number(1)), cut)
        items.append(
            aliased(exp.Case(ifs=[exp.If(this=inside, true=number(1))], default=number(0)), r.name)
        )
    percents = exp.Values(
        expressions=[exp.Tuple(expressions=[number(f"{p:f}")]) for p in shares.percents],
        alias=exp.TableAlias(
            this=exp.to_identifier(t_alias, quoted=False), columns=[name(shares.tier)]
        ),
    )
    return (
        exp.Select(expressions=items)
        .from_(subquery(ranked, r_alias))
        .join(percents, join_type="CROSS")
    )
