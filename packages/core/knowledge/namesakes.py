"""Metrics of one table under one name, made one per definition as an analysis writes them.

An analysis names each metric on its own, and a family's members are given each other's
(family_metrics): one table then holds several metrics of one label, some computing the
same figure, some another (2026-10-22 N review, No 6: nine "구성 성공률" on one table, and
runs read 89.7% or 87.96% as the model picked). Here, once their tables' rows are
counted (keys verified, columns counted unique), before the knowledge is merged:

- valid metrics of one table computing alike (the same aggregation, column, conditions
  however spelled, time column, and a denominator computing alike) are one: the first is kept,
  the others' labels and synonyms become its synonyms, and what divided by them divides
  by it. A count of the table's rows is one however keyed (counted.counts_rows: count(*),
  the verified key's distinct values, another column counted one a row): 2026-10-23 review
  O, No 3, "등록 완료 단말 수" by the key and "등록 시작 단말 수" by a second identifier,
  one filter, asked back as two figures;
- metrics of one table sharing a label and computing apart each keep their own, told
  apart by their name after it ("구성 성공률 (config_success_rate_finished)"): a word they
  still share (a synonym) is a name collision (name_collisions), asked back when a
  question says it.
"""

from collections import defaultdict
from collections.abc import Iterable

from core.analysis.interpret import condition_key
from core.knowledge.counted import counts_rows
from core.knowledge.model import MetricKnowledge, TableKnowledge
from core.knowledge.semantics import _norm


def per_row(
    metric: MetricKnowledge,
    by_id: dict[str, MetricKnowledge],
    tables: dict[str, TableKnowledge] | None = None,
) -> bool:
    """Whether `metric` is a sum of a measure column with no condition over a count of
    its table's rows (counts_rows) with none, on one time column, no whole count said:
    the plan counts the rows holding a value of it then (D32 ratio.defined), so it is
    their average (2026-10-26 flights v9: "운항당 평균 출발 지연" beside "평균 출발 지연",
    asked which)."""
    from core.query.plan.resolve_fields import _whole_said

    over = by_id.get(metric.divide_by or "")
    table = (tables or {}).get(metric.table)
    roles = {c.name: c.role for c in table.columns} if table is not None else {}
    return (
        metric.aggregation == "sum"
        and not metric.filters
        and metric.target_column is not None
        and roles.get(metric.target_column) == "measure"
        and over is not None
        and over.table == metric.table
        and over.time_column == metric.time_column
        and table is not None
        and counts_rows(table, over)
        and not over.filters
        and not over.divide_by
        and not _whole_said(over)
    )


def _computes(
    metric: MetricKnowledge,
    by_id: dict[str, MetricKnowledge],
    tables: dict[str, TableKnowledge] | None = None,
) -> tuple:
    tables = tables or {}
    if per_row(metric, by_id, tables):
        # Its average (per_row): one figure with the column's avg.
        return (
            (metric.table, "avg", metric.target_column, (), metric.time_column),
            None,
        )

    def own(m: MetricKnowledge) -> tuple:
        table = tables.get(m.table)
        rows = table is not None and counts_rows(table, m)
        return (
            m.table,
            "rows" if rows else m.aggregation,
            None if rows else m.target_column,
            tuple(sorted(condition_key(f) for f in m.filters)),
            m.time_column,
        )

    over = by_id.get(metric.divide_by) if metric.divide_by else None
    return (own(metric), own(over) if over is not None else metric.divide_by)


def one_per_definition(
    metrics: list[MetricKnowledge], tables: Iterable[TableKnowledge] = ()
) -> list[MetricKnowledge]:
    """`metrics` with each table's alike ones made one and its namesakes told apart
    (module docstring), in their order. `tables`: what was counted of their rows (keys
    verified, unique columns); without them a count is one with another of its own key."""
    by_id = {m.id: m for m in metrics}
    counted = {t.id: t for t in tables}
    # Denominators first (they divide by nothing), so a ratio's own reads them merged.
    kept: dict[tuple, str] = {}
    merged: dict[str, str] = {}
    for metric in sorted(metrics, key=lambda m: m.divide_by is not None):
        if metric.status != "valid":
            # One found wrong keeps its problem where it is: its words are not made those of
            # a valid one computing alike ("최신 패치 단말 수", its condition not written, is
            # no name of every device).
            continue
        computes = _computes(metric, by_id, counted)
        if metric.divide_by in merged:
            over = by_id[merged[metric.divide_by]]
            computes = (computes[0], _computes(over, by_id, counted)[0])
        first = kept.setdefault(computes, metric.id)
        if first != metric.id:
            merged[metric.id] = first
    if merged:
        words: dict[str, list[str]] = defaultdict(list)
        for gone, into in merged.items():
            words[into] += [by_id[gone].label, *by_id[gone].synonyms]
        out = []
        for m in metrics:
            if m.id in merged:
                continue
            update: dict[str, object] = {}
            if m.id in words:
                said = {_norm(m.label), *(_norm(s) for s in m.synonyms)}
                more = [w for w in dict.fromkeys(words[m.id]) if w.strip() and _norm(w) not in said]
                update["synonyms"] = [*m.synonyms, *more]
            if m.divide_by in merged:
                update["divide_by"] = merged[m.divide_by]
            out.append(m.model_copy(update=update) if update else m)
        metrics = out
    # One label, several definitions on one table: each its own label.
    labelled: dict[tuple[str, str], list[MetricKnowledge]] = defaultdict(list)
    for m in metrics:
        labelled[(m.table, _norm(m.label))].append(m)
    told = {
        m.id: f"{m.label} ({m.name})"
        for group in labelled.values()
        if len(group) > 1
        for m in group
    }
    return [m.model_copy(update={"label": told[m.id]}) if m.id in told else m for m in metrics]
