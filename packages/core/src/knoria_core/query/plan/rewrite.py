"""rewrite: a checked plan into one that computes the same, cheaper (COMPILER-DESIGN.md
§2.5). Only rules whose sameness is shown are applied, each on its own conditions, and
every one is checked with it on and off (the adapter and the oracle, compile_plan's
`rewrite`).

share_scans: a lookback reads the table twice, the question's period and the buckets
before it, the same rows kept alike (I3). They are one scan over both when that reads
exactly the rows the two read and counts each bucket as each did:

- the two periods meet: the lookback ends the day before the question starts, so the
  question's first bucket is whole (its days before the period would otherwise be read);
- every period of the part is one range the rewrite widens (a period filter on the
  rows, the partitions pruned by the period itself, a snapshot's days, a figure's own
  period, a snapshot's day per bucket): never partitions pruned by a lag window, which
  are not the rows' own dates (widened, they would admit a row neither part read), nor a
  snapshot's one day of the whole period (its day would move);
- widened, the two parts are the same plan.
"""

from dataclasses import fields, replace
from datetime import date, timedelta
from typing import Any

from knoria_core.query.plan.nodes import (
    Combine,
    Filter,
    InPeriod,
    LastPer,
    Meet,
    Part,
    PartitionWindow,
    Plan,
    Project,
    Scan,
    SemiJoin,
    TimedAgg,
    TimeSpine,
    Within,
    walk,
)


def _widened(node: Any, start: date, end: date) -> Any:
    """`node` with every period in it read from `start` to `end`."""
    if isinstance(node, InPeriod):
        return replace(node, start=start, end=end)
    if isinstance(node, Within):
        return Within(start, end)
    if isinstance(node, LastPer):
        return replace(node, start=start, end=end)
    if isinstance(node, tuple):
        return tuple(_widened(v, start, end) for v in node)
    if not isinstance(node, Part):
        return node
    changed = {}
    for f in fields(node):
        value = getattr(node, f.name)
        if isinstance(value, Part | InPeriod | Within | LastPer | tuple):
            changed[f.name] = _widened(value, start, end)
    return replace(node, **changed) if changed else node


def _period(part: Project) -> tuple[date, date] | None:
    """The one range the part's periods are, or None when they are not one."""
    found: set[tuple[date, date]] = set()
    for n in walk(part):
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod):
            found.add((n.predicate.start, n.predicate.end))
        elif isinstance(n, Scan) and isinstance(n.days, Within):
            found.add((n.days.start, n.days.end))
        elif isinstance(n, TimedAgg):
            if n.period is not None:
                found.add((n.period.start, n.period.end))
            if n.pick is not None and n.pick.start is not None and n.pick.end is not None:
                found.add((n.pick.start, n.pick.end))
    return next(iter(found)) if len(found) == 1 else None


def _shareable(part: Project) -> bool:
    for n in walk(part):
        if isinstance(n, SemiJoin) and any(
            isinstance(x, Filter) and isinstance(x.predicate, InPeriod | PartitionWindow)
            for x in walk(n.other)
        ):
            # Rows elsewhere read in each part's own period: one scan would read them
            # over both, and a row of the question's would find the lookback's.
            return False
        if isinstance(n, Filter) and isinstance(n.predicate, PartitionWindow):
            return False
        if isinstance(n, TimedAgg) and n.pick is not None and n.pick.bucket is None:
            return False
    return True


def shared(combine: Combine) -> Project | None:
    """The one part a lookback's Combine is, when it is the same scan read once."""
    if len(combine.parts) != 2:
        return None
    question, earlier = combine.parts
    asked, before = _period(question), _period(earlier)
    if asked is None or before is None:
        return None
    if before[1] + timedelta(days=1) != asked[0]:
        return None
    if not (_shareable(question) and _shareable(earlier)):
        return None
    whole = (before[0], asked[1])
    one = _widened(question, *whole)
    if one != _widened(earlier, *whole):
        return None
    return one if isinstance(one, Project) else None


def _shared_rows(rows: Project | Combine | Meet) -> Project | Combine | Meet:
    if isinstance(rows, Combine):
        return shared(rows) or rows
    if isinstance(rows, Meet):
        parts = tuple(_shared_rows(p) for p in rows.parts)
        return replace(rows, parts=parts)  # type: ignore[arg-type]
    return rows


def share_scans(plan: Plan) -> Plan:
    """The plan with every lookback read in one scan where it computes the same."""
    if isinstance(plan, TimeSpine):
        return replace(plan, input=_shared_rows(plan.input))
    inner: Any = getattr(plan, "input", None)
    if inner is None or isinstance(plan, Combine):
        return plan
    below: Any = plan
    rewritten: Plan = replace(below, input=share_scans(inner))
    return rewritten
