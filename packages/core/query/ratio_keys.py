"""A ratio a spec writes itself counts one thing on both sides.

A spec may divide two counts of its own (a measure over another, `derive` ratio; a measure over a
metric, `divide_by`): some devices counted by `id` over all of them counted by `koid` is no share of
either, the check a published metric's ratio passes at publish
(analysis/metric_validity.counted_apart, knowledge/edit.check_denominator). A share whose two sides
count different columns of one table is refused before the plan compiles it (its code said to the
model's retry), unless both columns are keys of the table counted unique (its verified key, a unique
set of one column): one row each, the same entity counted. Two published metrics are as published.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from core.analysis.metric_validity import counted_apart
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from core.query.spec import Condition, ConditionTree, Measure, QuerySpec

CODE = "ratio.counted_apart"


@dataclass(frozen=True)
class _Tree:
    """A tree of conditions (cond.tree) as one condition of a side, compared as written:
    a side holds another's tree only when it holds the same one."""

    column: str
    op: str
    value: str


def _conditions(filters: Sequence[Condition | ConditionTree]) -> list[Any]:
    return [
        f
        if isinstance(f, Condition)
        else _Tree(column=f"tree {f.model_dump_json()}", op="tree", value=f.model_dump_json())
        for f in filters
    ]


def _side(
    metrics: dict[str, MetricKnowledge], measure: Measure
) -> tuple[str, str, str | None, list[Any], bool] | None:
    """(table, aggregation, column, conditions, a published metric) a measure counts;
    None for a derived one, or one of no table."""
    if measure.derive is not None or measure.labels is not None:
        return None
    if measure.metric:
        metric = metrics.get(measure.metric)
        if metric is None:
            return None
        return (
            metric.table,
            metric.aggregation,
            metric.target_column,
            [*metric.filters, *_conditions(measure.filters)],
            True,
        )
    if measure.table is None or measure.aggregation is None:
        return None
    return measure.table, measure.aggregation, measure.column, _conditions(measure.filters), False


def _metric_side(metric: MetricKnowledge) -> tuple[str, str, str | None, list[Any], bool]:
    return metric.table, metric.aggregation, metric.target_column, list(metric.filters), True


def _unique_keys(table: TableKnowledge) -> set[str]:
    """The table's columns counted unique on their own: a verified one-column key, a
    unique set of one column."""
    keys = {s[0] for s in table.unique_sets if len(s) == 1}
    if table.key_verified and len(table.key_columns) == 1:
        keys.add(table.key_columns[0])
    return keys


def counted_apart_ratio(
    snapshot: KnowledgeSnapshot, spec: QuerySpec
) -> tuple[str, dict[str, str]] | None:
    """The refusal (code, params) of the first ratio the spec writes whose sides count
    different columns of one table that are not both its unique keys; None when none."""
    metrics = {m.id: m for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    for measure in spec.measures:
        sides: Sequence[tuple[str, str, str | None, list[Any], bool] | None]
        if measure.derive is not None and measure.derive.op == "ratio":
            other = measure.derive.other
            if other is None or not (
                0 <= measure.derive.of < len(spec.measures) and 0 <= other < len(spec.measures)
            ):
                continue
            sides = (
                _side(metrics, spec.measures[measure.derive.of]),
                _side(metrics, spec.measures[other]),
            )
        elif measure.divide_by and measure.divide_by in metrics:
            sides = (_side(metrics, measure), _metric_side(metrics[measure.divide_by]))
        else:
            continue
        numerator, denominator = sides
        if numerator is None or denominator is None or numerator[0] != denominator[0]:
            continue
        if numerator[4] and denominator[4] and not measure.filters:
            continue  # two published metrics: checked as published
        table = tables.get(numerator[0])
        if table is None:
            continue
        keys = _unique_keys(table)
        apart = counted_apart(
            (numerator[1], numerator[2]),
            (denominator[1], denominator[2]),
            table.grain_columns,
            lambda a, b, keys=keys: {a, b} <= keys,
            numerator[3],
            denominator[3],
        )
        if apart:
            return CODE, {"measure": measure.label, "numerator": apart[0], "denominator": apart[1]}
    return None
