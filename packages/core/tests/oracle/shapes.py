"""The shapes a spec is made of, read from the plan the plan compiler makes: what the
oracle's coverage cells are keyed by (coverage.py). They named the shapes switched to the
plan one by one until phase 1 went (2026-10-07); only the oracle reads them now."""

from knoria_core.query.plan import PlanCompiled
from knoria_core.query.plan.nodes import (
    Combine,
    Derive,
    Elapsed,
    Funnel,
    Gaps,
    GrainKey,
    InnerRows,
    InWindow,
    Keep,
    Meet,
    Rank,
    SemiJoin,
    TimedAgg,
    TimelessAgg,
    TimeSpine,
    Window,
    walk,
)

# The shapes a spec is made of, as the switch names them. `single`: none of the others
# (a spec of one table's figures, broken down and cut).
SHAPES = frozenset(
    {
        "single",
        "across",  # figures of several tables (or dates) met on the breakdown
        "derived",  # figures made after aggregating, a calendar, lookbacks
        "rank",  # the first n within each group
        "compare",  # groups kept by comparing figures
        "rows_in",
        "over",
        "funnel",
        "gap",
        "between",
        "window",
        "bins",
        "first_last",
        "shift",
    }
)


def shapes_of(compiled: PlanCompiled) -> frozenset[str]:
    """The shapes a planned spec is made of, read from its plan."""
    assert compiled.plan is not None and compiled.bound is not None
    bound = compiled.bound
    found: set[str] = set()
    periods = [p.period for p in (bound.parts or (bound,))]
    if any(p is not None and p.shift is not None for p in periods):
        found.add("shift")
    if bound.steps:
        found.add("funnel")
    for n in walk(compiled.plan):
        if isinstance(n, Meet) and sum(s is None for s in (n.shifts or (None,) * len(n.parts))) > 1:
            found.add("across")
        elif isinstance(n, Derive | Window | Combine | TimeSpine):
            found.add("derived")
        elif isinstance(n, Rank):
            found.add("rank")
        elif isinstance(n, Keep):
            found.add("compare")
        elif isinstance(n, SemiJoin):
            found.add("rows_in")
        elif isinstance(n, InnerRows):
            found.add("over")
        elif isinstance(n, Funnel):
            found.add("funnel")
        elif isinstance(n, Gaps):
            found.add("gap")
        elif isinstance(n, Elapsed):
            found.add("between")
        elif isinstance(n, InWindow):
            found.add("window")
        elif isinstance(n, GrainKey) and n.bins:
            found.add("bins")
        elif isinstance(n, TimedAgg | TimelessAgg) and n.measure.agg in ("first", "last"):
            found.add("first_last")
    return frozenset(found or {"single"})
