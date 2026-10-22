"""What a spec rewritten without the model still counts with (review c550633f2 C1, C2).

A rewrite of a spec made by code alone (a reading of an option compared, answer._edited;
one count split per service, service_choice._apart) changes some conditions on purpose
and must keep every other one: on the rewritten figure, and on a table that figure
reaches by its joins, so the condition still holds its rows. A rewrite that cannot keep
one is refused (its caller asks back or says so), never answered without it.
"""

from collections.abc import Iterable

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.errors import ResolveError
from core.query.plan.resolve_tables import join_path
from core.query.spec import Condition, Measure, QuerySpec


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
    held = [*measure.filters, *spec.filters]
    start = measured_table(snapshot, measure)
    return [
        c
        for c in required
        if c not in held or (start is not None and not _reaches(snapshot, start, c.table))
    ]


def _reaches(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    try:
        join_path(snapshot, start, goal)
    except ResolveError:
        return False
    return True
