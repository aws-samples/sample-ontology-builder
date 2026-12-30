"""What a spec rewritten without the model still counts with.

A rewrite of a spec made by code alone (a reading of an option compared, answer._edited; one count
split per service, service_choice._apart) changes some conditions on purpose and must keep every
other one: on the rewritten figure, and on a table that figure reaches by its joins, so the
condition still holds its rows. A rewrite that cannot keep one is refused (its caller asks back or
says so), never answered without it. A part rewritten to count another table keeps the measure's
whole shape too (lost_shape): what its metric divides by, the metric's own conditions and time, and
every other part of the measure (an average per upload is never split into a sum per service).

The readings of one word are the exception among themselves: each stands in the place of the others
(without_readings). The spec already keeps its rows by the one its writer took, and another kept
beside that one would count what both say, which "agrees" with the first wherever the first is the
narrower.
"""

from collections.abc import Iterable

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.errors import ResolveError
from core.query.plan.resolve_tables import join_path
from core.query.spec import Condition, ConditionTree, Measure, QuerySpec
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


def without_readings(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, readings: Iterable[Condition]
) -> QuerySpec | None:
    """`spec` before any of `readings`, what the options of a question back keep its rows by, is
    taken: without its own condition that one of them is, so that each can be read in the place of
    the others. None where another condition of the spec, or one of a metric it counts by, reads a
    column of theirs: whether it is a reading of the word too is not known, and it would stay under
    every one of them."""
    from core.query.default_filter import _conditions, _values

    def at(table: str, column: str) -> tuple[str, str]:
        return snapshot.table_aliases.get(table, table), column

    said = [(at(c.table, c.column), _values(c)) for c in readings]

    def one_of_them(c: Condition | ConditionTree) -> bool:
        return (
            isinstance(c, Condition)
            and c.op in ("=", "in")
            and c.code_set is None
            and (at(c.table, c.column), _values(c)) in said
        )

    apart = spec.model_copy(update={"filters": [c for c in spec.filters if not one_of_them(c)]})
    metrics = {m.id: m for m in snapshot.metrics}
    counted = [metrics[m.metric] for m in spec.measures if m.metric in metrics]
    counted += [
        metrics[below]
        for below in (*(m.divide_by for m in spec.measures), *(m.divide_by for m in counted))
        if below in metrics
    ]
    held = {at(c.table, c.column) for c in _conditions(apart)}
    held |= {at(m.table, f.column) for m in counted for f in m.filters}
    return None if held & {column for column, _ in said} else apart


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
