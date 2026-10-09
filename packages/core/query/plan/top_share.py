"""정의 표 over.top_share, bound: of a question over an inner one, the inner rows in the top
percents by an inner figure, counted by the outer measures ranked by it.

The outer question is bound as any over an inner result is (resolve._over), its inner
rows with two kinds of column more: the percent each row is read for (`TIER`, a breakdown
of the outer question, one row per percent) and, for each ranking, whether the row is in
its top share at that percent (`share_column`, 1 or 0, a condition of the measures ranked
so). A ranking is a figure ranked by and the measure's own conditions: two measures of one
ranking (a top share's sum and its count) read one column. The rows are made so by the
plan (InnerRows.shares) and lowered as one ranking each (lower_shares.py).
"""

from dataclasses import replace
from decimal import Decimal

from core.knowledge.model import ColumnKnowledge
from core.query.plan.bound import BoundShareRank, BoundSpec, BoundTopShare
from core.query.plan.errors import ResolveError
from core.query.spec import Condition, Dimension, Measure, QuerySpec

# The inner rows' column of the percent each is read for: no inner position (d0…, m0…).
TIER = "p"
# Outer figures that read the whole group: not defined over a top share.
_ALONG = frozenset({"share", "running_total"})
_NUMBER = ("bigint", "double", "int", "integer", "decimal", "float", "real", "smallint")


def share_column(measure: int) -> str:
    """The inner rows' column of the ranking measure `measure` is the first of."""
    return f"s{measure}"


def check_asked(spec: QuerySpec) -> None:
    """A top share is of an inner query's rows, and ranks the measures that say by what."""
    ranked = [m for m in spec.measures if m.ranked_by]
    if spec.top_share is None:
        if ranked:
            raise ResolveError("top_share.missing", measure=ranked[0].label)
        return
    if spec.over is None:
        raise ResolveError("top_share.no_inner")


def _inner_grain(spec: QuerySpec, column: str) -> str | None:
    """The time bucket of the inner dimension an outer column is (d0…), if it is one."""
    assert spec.over is not None
    if not column.startswith("d") or not column[1:].isdigit():
        return None
    index = int(column[1:])
    inner = spec.over.dimensions
    return inner[index].time_grain if index < len(inner) else None


def _ranking(m: Measure) -> str:
    """What a measure is ranked by: the figure and its own conditions."""
    conditions = sorted(c.model_dump_json() for c in m.filters)
    return f"{m.ranked_by}|{'|'.join(conditions)}"


def rankings(spec: QuerySpec) -> dict[int, str]:
    """Each ranked measure's share column: the first's of its ranking."""
    first: dict[str, str] = {}
    found: dict[int, str] = {}
    for i, m in enumerate(spec.measures):
        # A derived figure's is its base's, written again (resolve._NOT_DERIVED).
        if m.ranked_by and m.derive is None:
            found[i] = first.setdefault(_ranking(m), share_column(i))
    return found


def ranked_spec(spec: QuerySpec, types: dict[str, str]) -> tuple[QuerySpec, list[ColumnKnowledge]]:
    """The outer question (its columns inner positions by now) with the percent a breakdown
    and each ranked measure counting only its share's rows, and the inner rows' columns
    that say them; `types`: the inner result's columns' types. Refused where the top share
    is not defined."""
    share = spec.top_share
    assert share is not None and spec.over is not None
    percents = share.percents
    if any(not 0 < p <= 100 for p in percents) or len(set(percents)) < len(percents):
        raise ResolveError("top_share.percents", percents=", ".join(f"{p:g}" for p in percents))
    columns = rankings(spec)
    if not columns:
        raise ResolveError("top_share.unranked")
    for i in columns:
        m = spec.measures[i]
        by = m.ranked_by or ""
        if not by.startswith("m") or not types.get(by, "").startswith(_NUMBER):
            raise ResolveError("top_share.ranked_by", measure=m.label, by=by)
    dimensions = []
    for d in spec.dimensions:
        if d.time_grain and d.time_grain == _inner_grain(spec, d.column):
            # An inner bucket bucketed by its own grain again is itself (the day of a day).
            d = d.model_copy(update={"time_grain": None})
        if d.time_grain or d.bins or d.rows_in is not None:
            raise ResolveError("top_share.bucketed", dimension=d.label)
        dimensions.append(d)
    if spec.filters:
        raise ResolveError("top_share.outer_filter")
    for m in spec.measures:
        if m.derive is not None and m.derive.op in _ALONG:
            raise ResolveError("top_share.along", measure=m.label)
    measures = [
        m.model_copy(
            update={
                "ranked_by": None,
                "filters": [
                    *m.filters,
                    Condition(table="over", column=columns[i], op="=", value="1"),
                ],
            }
        )
        if i in columns
        else m.model_copy(update={"ranked_by": None})
        for i, m in enumerate(spec.measures)
    ]
    tier = Dimension(table="over", column=TIER, label=share.label)
    shown = [ColumnKnowledge(name=TIER, type="double", role="dimension")] + [
        ColumnKnowledge(name=name, type="bigint", role="dimension")
        for name in dict.fromkeys(columns.values())
    ]
    asked = spec.model_copy(
        update={
            "measures": measures,
            "dimensions": [*dimensions, tier],
            "top_share": None,
        }
    )
    return asked, shown


def bound_share(spec: QuerySpec, outer: BoundSpec) -> BoundSpec:
    """The outer question bound over the rows ranked_spec made: the percent's breakdown of
    the top share's own (its source), and each ranking its measures count by."""
    share = spec.top_share
    assert share is not None and spec.over is not None
    *kept, tier = outer.dimensions
    ranks: dict[str, BoundShareRank] = {}
    for i, name in rankings(spec).items():
        if name in ranks:
            ranks[name] = replace(ranks[name], measures=(*ranks[name].measures, i))
            continue
        bound = next(b for b in outer.measures if b.index == i)
        own = tuple(p for p in bound.filters if p.column.name != name)
        ranks[name] = BoundShareRank(name, (i,), spec.measures[i].ranked_by or "", own)
    return replace(
        outer,
        dimensions=(*kept, replace(tier, source="top_share")),
        top_share=BoundTopShare(
            percents=tuple(Decimal(repr(p)) for p in share.percents),
            tier=TIER,
            within=tuple(d.column.name for d in kept),
            order=tuple(f"d{i}" for i in range(len(spec.over.dimensions))),
            ranks=tuple(ranks.values()),
        ),
    )
