"""One reading of a spec that can be written two ways: before it is compiled, an ad-hoc
aggregate that computes exactly a published metric is that metric, and a metric carries
no aggregation of its own beside it.

A spec engine writes the revenue of a table as its published metric one time and as
sum(amount) over the table the next; both say the same, yet the metric carries what the
analysis decided about it (its time column, its caveats). Settled here, every run
computes it the same way.
"""

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.spec import Measure, QuerySpec


def _plain(measure: Measure) -> bool:
    """An aggregate of one column with nothing of its own around it."""
    return (
        measure.metric is None
        and measure.derive is None
        and measure.aggregation not in {None, "first", "last"}
        and measure.table is not None
        and not (measure.filters or measure.rows_in or measure.window)
        and not (measure.gap or measure.between or measure.period_shift or measure.divide_by)
    )


def settle(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    published = [m for m in snapshot.metrics if m.status == "valid"]
    measures = []
    for measure in spec.measures:
        if measure.metric and (measure.aggregation or measure.table or measure.column):
            # A metric computes itself: an aggregation written beside it says nothing.
            measure = measure.model_copy(
                update={"aggregation": None, "table": None, "column": None, "by": None}
            )
        if _plain(measure):
            same = [
                m
                for m in published
                if m.table == measure.table
                and m.aggregation == measure.aggregation
                and m.target_column == measure.column
                and not m.filters
                and not m.divide_by
            ]
            if len(same) == 1:
                measure = Measure(metric=same[0].id, label=measure.label)
        measures.append(measure)
    return spec.model_copy(update={"measures": measures}) if measures != spec.measures else spec
