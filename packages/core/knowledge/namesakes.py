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
- the same on the knowledge as merged, published ones too, but for those a person named
  (fold_published);
- metrics of one table sharing a label and computing apart each keep their own, told
  apart by their name after it ("구성 성공률 (config_success_rate_finished)"): a word they
  still share (a synonym) is a name collision (name_collisions), asked back when a
  question says it.
"""

from collections import defaultdict
from collections.abc import Iterable

from core.analysis.interpret import condition_key
from core.knowledge.counted import counts_rows
from core.knowledge.model import (
    KnowledgeSnapshot,
    MetricComputation,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.semantics import _norm
from core.knowledge.time_partitions import named_metrics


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
    metrics = fold_alike(metrics, tables)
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


def fold_alike(
    metrics: list[MetricKnowledge],
    tables: Iterable[TableKnowledge] = (),
    keep: frozenset[str] = frozenset(),
) -> list[MetricKnowledge]:
    """`metrics` with each table's valid ones computing alike (module docstring) made one,
    in their order: the first is kept, the others' labels and synonyms become its synonyms,
    and what divided by them (a ratio, a waiting proposal, a declined definition) divides
    by it.

    `keep`: ids never folded away (a person's edit or term names them, a proposal waits on
    them). One of them computing alike with others is the one they fold into, the first
    of them if several: two a person named stay two."""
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
        if first == metric.id:
            continue
        if metric.id not in keep:
            merged[metric.id] = first
        elif first not in keep:
            # The one a person named is the one kept: the first, unnamed, folds into it.
            kept[computes] = metric.id
            merged = {g: metric.id if i == first else i for g, i in merged.items()}
            merged[first] = metric.id
    if not merged:
        return metrics
    words: dict[str, list[str]] = defaultdict(list)
    for gone in (m for m in metrics if m.id in merged):
        words[merged[gone.id]] += [gone.label, *gone.synonyms]

    def over(m: MetricKnowledge | MetricComputation) -> MetricKnowledge | MetricComputation:
        if m.divide_by not in merged:
            return m
        return m.model_copy(update={"divide_by": merged[m.divide_by]})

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
        if m.proposed is not None and m.proposed.divide_by in merged:
            update["proposed"] = over(m.proposed)
        if any(d.divide_by in merged for d in m.declined):
            update["declined"] = [over(d) for d in m.declined]
        out.append(m.model_copy(update=update) if update else m)
    return out


def fold_published(snapshot: KnowledgeSnapshot, analysed: Iterable[str]) -> KnowledgeSnapshot:
    """The knowledge as merged over an analysis of the `analysed` tables, their valid
    metrics computing alike made one (fold_alike), published or not.

    A re-analysis folds what it proposes into the published metric of its definition
    (merge._one_per_definition), but two published ones stayed two: once in, by a release
    before the rule or a run that read one invalid, every later analysis kept both, and a
    question saying a word of both was asked which (2026-10-27: 77 such on one project's
    tables, one of them two labels of one ratio, each published). Those a person's edit or
    term names, or a proposal or a declined definition waits on, are never folded away
    (fold_alike's `keep`); other tables' metrics are not this analysis's to fold. A
    definition pair holding one folded away goes: it is measured again from the knowledge
    as published (definitions.py)."""
    tables = set(analysed)
    keep = named_metrics(snapshot) | {
        m.id for m in snapshot.metrics if m.table not in tables or m.proposed or m.declined
    }
    metrics = fold_alike(snapshot.metrics, snapshot.tables, keep)
    if len(metrics) == len(snapshot.metrics):
        return snapshot
    ids = {m.id for m in metrics}
    return snapshot.model_copy(
        update={
            "metrics": metrics,
            "definition_pairs": [
                p for p in snapshot.definition_pairs if all(i in ids for i in p.metrics)
            ],
        }
    )
