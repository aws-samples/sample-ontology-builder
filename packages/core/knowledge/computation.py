"""One conservative comparison of metric computations, using measured row identities."""

from collections.abc import Mapping

from core.analysis.interpret import condition_key
from core.knowledge.counted import counts_rows
from core.knowledge.model import MetricComputation, MetricKnowledge, TableKnowledge


def definition_key(
    metric: MetricKnowledge | MetricComputation,
    *,
    table: str,
    metrics: Mapping[str, MetricKnowledge] | None = None,
    tables: Mapping[str, TableKnowledge] | None = None,
) -> tuple:
    """Compare computations without rewriting their stored definitions.

    Counts of a table's rows agree only with proof from counts_rows. Conditions retain
    literal spelling, ordered operands and the time column. A valid denominator is
    compared by its computation; missing, foreign, self or nested references stay
    literal, so they cannot borrow the equivalence of a usable denominator.
    """
    metrics = metrics or {}
    tables = tables or {}
    table = metric.table if isinstance(metric, MetricKnowledge) else table

    def own(value: MetricKnowledge | MetricComputation, table_id: str) -> tuple:
        counted = tables.get(table_id)
        rows = counted is not None and counts_rows(counted, value)
        return (
            table_id,
            "rows" if rows else value.aggregation,
            None if rows else value.target_column,
            tuple(sorted({condition_key(f) for f in value.filters})),
            value.time_column,
        )

    denominator: object = metric.divide_by
    over = metrics.get(metric.divide_by) if metric.divide_by else None
    if (
        over is not None
        and over.table == table
        and over.status == "valid"
        and over.divide_by is None
        and not (isinstance(metric, MetricKnowledge) and over.id == metric.id)
    ):
        # Whole-row wording affects SQL's treatment of missing measure values
        # (resolve_fields._defined_rows). Keep that distinction when comparing aliases,
        # independently of any particular question's explicit denominator scope.
        from core.query.plan.resolve_fields import _whole_of_rows

        whole = any(_whole_of_rows(text) for text in [over.label, *over.synonyms, over.description])
        denominator = (own(over, over.table), whole)
    return own(metric, table), denominator
