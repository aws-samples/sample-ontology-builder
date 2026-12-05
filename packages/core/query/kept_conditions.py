"""What a spec rewritten without the model still counts with.

A rewrite of a spec made by code alone (a reading of an option compared, answer._edited; one count
split per service, service_choice._apart) changes some conditions on purpose and must keep every
other one: on the rewritten figure, and on a table that figure reaches by its joins, so the
condition still holds its rows. A rewrite that cannot keep one is refused (its caller asks back or
says so), never answered without it. A part rewritten to count another table keeps the measure's
whole shape too (lost_shape): what its metric divides by, the metric's own conditions and time, and
every other part of the measure (an average per upload is never split into a sum per service).
"""

from collections.abc import Iterable

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.errors import ResolveError
from core.query.plan.resolve_tables import join_path
from core.query.spec import Condition, Measure, QuerySpec
from core.query.spec import required as required_of


def measured_table(snapshot: KnowledgeSnapshot, measure: Measure) -> str | None:
    """The table a measure counts: its metric's, else its own (None: a derived figure)."""
    if measure.metric:
        metric = next((m for m in snapshot.metrics if m.id == measure.metric), None)
        return metric.table if metric is not None else None
    return measure.table


def unkept(
    snapshot: KnowledgeSnapshot,
    required: Iterable[Condition],
    spec: QuerySpec,
    measure: Measure,
) -> list[Condition]:
    """The `required` conditions `measure` of `spec` is not counted with: among neither
    its own filters nor the spec's, or on a table its own table reaches by no join (the
    compiler could not hold its rows to it). A derived figure (no table of its own) holds
    the conditions the figures it derives from do."""
    # Held by a condition every counted row holds: alone, or under an all_of (cond.tree).
    held = required_of([*measure.filters, *spec.filters])
    start = measured_table(snapshot, measure)
    return [
        c
        for c in required
        if c not in held or (start is not None and not _reaches(snapshot, start, c.table))
    ]


# What a part may change of the measure it was rewritten from: the table it counts and
# how it names it there. Anything else of the measure is its shape.
_REWRITTEN = frozenset({"metric", "table", "column", "aggregation", "filters", "label"})


def lost_shape(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, original: Measure, part: Measure
) -> list[str]:
    """What of `original`'s computation `part`, a rewrite of it, no longer computes: its
    metric's ratio (divide_by), the metric's own conditions, the metric's time column for
    a spec reading a period, once the part reads no metric; a field of the measure besides
    those a rewrite moves (_REWRITTEN) that differs. Empty: the same computation."""
    lost: list[str] = []
    metric = (
        next((m for m in snapshot.metrics if m.id == original.metric), None)
        if original.metric
        else None
    )
    if metric is not None and part.metric != metric.id:
        if metric.divide_by:
            lost.append("divide_by")
        if metric.filters:
            lost.append("filters")
        if metric.time_column and (spec.period is not None or spec.period_relative is not None):
            lost.append("time_column")
    lost += [
        name
        for name in Measure.model_fields
        if name not in _REWRITTEN and getattr(original, name) != getattr(part, name)
    ]
    return lost


def _reaches(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    try:
        join_path(snapshot, start, goal)
    except ResolveError:
        return False
    return True
