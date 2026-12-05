"""Definition table over.top_share, bound: of a question over an inner one, the inner rows in
the top percents by an inner figure, counted by the outer measures ranked by it.

The outer question is bound as any over an inner result is (resolve._over), its inner
rows with two kinds of column more: the percent each row is read for (`TIER`, a breakdown
of the outer question, one row per percent) and, for each ranking, whether the row is in
its top share at that percent (`share_column`, a condition of the measures ranked so). A
ranking is a figure ranked by and the measure's own conditions: two measures of one
ranking (a top share's sum and its count) read one column. The rows are made so by the
plan (InnerRows.shares) and lowered as one ranking each (lower_shares.py).
"""

from dataclasses import replace
from decimal import Decimal

from core.knowledge.model import ColumnKnowledge
from core.query.plan.bound import BoundShareRank, BoundSpec, BoundTopShare
from core.query.plan.conditions import on_columns
from core.query.plan.errors import ResolveError
from core.query.spec import Condition, Dimension, QuerySpec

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


def rankings(spec: QuerySpec) -> dict[int, tuple[str, str]]:
    """Each ranked measure's share column (the first's of its ranking) and the figure it
    is ranked by. A derived figure's is its base's, written again (resolve._NOT_DERIVED)."""
    first: dict[tuple[str, tuple[str, ...]], str] = {}
    found: dict[int, tuple[str, str]] = {}
    for i, m in enumerate(spec.measures):
        if m.ranked_by and m.derive is None:
            # A ranking: the figure ranked by and the measure's own conditions.
            ranking = (m.ranked_by, tuple(sorted(c.model_dump_json() for c in m.filters)))
            found[i] = (first.setdefault(ranking, share_column(i)), m.ranked_by)
    return found


def _inner_grain(spec: QuerySpec, column: str) -> str | None:
    """The time bucket of the inner dimension an outer column is (d0…), if it is one (the
    outer columns are inner positions: misnamed_over_columns refused any other)."""
    over = spec.over
    assert over is not None
    if not column.startswith("d"):
        return None
    return over.dimensions[int(column[1:])].time_grain


def ranked_spec(spec: QuerySpec, types: dict[str, str]) -> tuple[QuerySpec, list[ColumnKnowledge]]:
    """The outer question (its columns inner positions by now) with the percent a breakdown
    and each ranked measure counting only its share's rows, and the inner rows' columns
    that say them; `types`: the inner result's columns' types. Refused where the top share
    is not defined."""
    share = spec.top_share
    assert share is not None
    percents = share.percents
    if any(not 0 < p <= 100 for p in percents) or len(set(percents)) < len(percents):
        raise ResolveError("top_share.percents", percents=", ".join(f"{p:g}" for p in percents))
    columns = rankings(spec)
    if not columns:
        raise ResolveError("top_share.unranked")
    for i, (_, by) in columns.items():
        if not by.startswith("m") or by not in types or not types[by].startswith(_NUMBER):
            raise ResolveError("top_share.ranked_by", measure=spec.measures[i].label, by=by)
    dimensions = []
    for d in spec.dimensions:
        if d.time_grain and d.time_grain == _inner_grain(spec, d.column):
            # An inner bucket bucketed by its own grain again is itself (the day of a day).
            d = d.model_copy(update={"time_grain": None})
        if d.time_grain or d.bins:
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
                "filters": [
                    *m.filters,
                    Condition(table="over", column=columns[i][0], op="=", value="true"),
                ]
            }
        )
        if i in columns
        else m
        for i, m in enumerate(spec.measures)
    ]
    tier = Dimension(table="over", column=TIER, label=share.label)
    shown = [ColumnKnowledge(name=TIER, type="double")] + [
        ColumnKnowledge(name=name, type="boolean")
        for name in dict.fromkeys(c for c, _ in columns.values())
    ]
    asked = spec.model_copy(update={"measures": measures, "dimensions": [*dimensions, tier]})
    return asked, shown


def bound_share(spec: QuerySpec, outer: BoundSpec) -> BoundSpec:
    """The outer question bound over the rows ranked_spec made: the percent's breakdown of
    the top share's own (its source), and each ranking its measures count by."""
    share = spec.top_share
    assert share is not None
    over = spec.over
    assert over is not None
    *kept, tier = outer.dimensions
    ranks: dict[str, BoundShareRank] = {}
    for i, (name, by) in rankings(spec).items():
        if name in ranks:
            ranks[name] = replace(ranks[name], measures=(*ranks[name].measures, i))
            continue
        bound = next(b for b in outer.measures if b.index == i)
        own = tuple(p for p in on_columns(bound.filters, "top_share") if p.column.name != name)
        ranks[name] = BoundShareRank(name, (i,), by, own)
    return replace(
        outer,
        dimensions=(*kept, replace(tier, source="top_share")),
        top_share=BoundTopShare(
            percents=tuple(Decimal(repr(p)) for p in share.percents),
            tier=TIER,
            within=tuple(d.column.name for d in kept),
            order=tuple(f"d{i}" for i in range(len(over.dimensions))),
            ranks=tuple(ranks.values()),
        ),
    )
