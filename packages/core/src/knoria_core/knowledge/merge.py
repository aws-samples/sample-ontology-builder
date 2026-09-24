"""Combine a source's new knowledge with what the project already knows."""

from collections import Counter

from knoria_core.knowledge.model import Concept, KnowledgeSnapshot, MetricKnowledge


def replace_source(
    active: KnowledgeSnapshot | None, fresh: KnowledgeSnapshot, source_id: str
) -> KnowledgeSnapshot:
    """`fresh` replaces everything `active` knew about `source_id`; other sources stay.

    Concepts are shared across sources, so they are merged by name, identifiers
    of the replaced source dropped first. Like metrics, a published concept keeps its
    name: a new analysis calling the same columns something else adds a synonym.

    Published metrics outlive a re-analysis: the model does not answer the same way
    twice, and "매출" must not change its meaning because it was asked again. A metric
    of a table that still exists keeps its definition; a different new definition is
    kept beside it as a proposal. Only new metrics are added outright.
    """
    run = fresh.analysis_runs[-1] if fresh.analysis_runs else None
    if active is None:
        return _stamped(fresh, run)
    replaced = {t.id for t in active.tables if t.source_id == source_id}
    fresh_tables = {t.id for t in fresh.tables}
    gone = replaced | fresh_tables

    def keeps(table_id: str) -> bool:
        return table_id not in gone

    concepts = {}
    fresh_concepts = _keep_names(active.concepts, fresh.concepts)
    for concept in active.concepts:
        kept = [i for i in concept.identifiers if keeps(i.rsplit(".", 1)[0])]
        if kept:
            concepts[concept.name] = concept.model_copy(update={"identifiers": kept})
    for concept in fresh_concepts:
        if concept.name in concepts:
            merged = concepts[concept.name]
            concepts[concept.name] = merged.model_copy(
                update={
                    "identifiers": sorted(set(merged.identifiers) | set(concept.identifiers)),
                    "synonyms": sorted(set(merged.synonyms) | set(concept.synonyms)),
                }
            )
        else:
            concepts[concept.name] = concept
    fresh_metrics = {m.id: m for m in fresh.metrics}
    metrics = [m for m in active.metrics if keeps(m.table)]
    for published in active.metrics:
        if keeps(published.table) or published.table not in fresh_tables:
            continue
        new = fresh_metrics.pop(published.id, None)
        if published.status == "invalid" and new is not None:
            metrics.append(new)  # nothing usable was published; the new one is no change
            continue
        differs = new is not None and _definition(new) != _definition(published)
        metrics.append(
            published.model_copy(
                update={
                    "proposed": new if differs else None,
                    "proposed_by": run if differs else None,
                }
            )
        )
    metrics = _one_per_definition([*metrics, *fresh_metrics.values()])
    # An exclusion the latest analysis no longer proposes is not dropped in silence, nor
    # kept in force unchecked: it waits as a proposal, for approval to keep or remove.
    published = {(t.id, c.name): c for t in active.tables for c in t.columns}
    tables = [
        table.model_copy(
            update={
                "columns": [
                    column
                    if column.excludes_rows_when is not None
                    or column.proposed_exclusion is not None
                    or (old := published.get((table.id, column.name))) is None
                    or old.excludes_rows_when is None
                    else column.model_copy(update={"proposed_exclusion": old.excludes_rows_when})
                    for column in table.columns
                ]
            }
        )
        for table in fresh.tables
    ]
    merged = fresh.model_copy(
        update={
            "analysis_runs": [*active.analysis_runs, *fresh.analysis_runs][-20:],
            "tables": [t for t in active.tables if keeps(t.id)] + tables,
            "joins": [j for j in active.joins if keeps(j.child_table) and keeps(j.parent_table)]
            + fresh.joins,
            "code_domains": [d for d in active.code_domains if keeps(d.table)] + fresh.code_domains,
            "concepts": sorted(concepts.values(), key=lambda c: c.name),
            "metrics": metrics,
            # Terms belong to the project's users, not to an analysis: they stay.
            "terms": active.terms,
            "edits": active.edits,
        }
    )
    return _stamped(merged, run)


def _stamped(snapshot: KnowledgeSnapshot, run: str | None) -> KnowledgeSnapshot:
    """Name `run` on the exclusions it proposed; kept proposals keep the run that made them."""
    return snapshot.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={
                        "columns": [
                            column.model_copy(update={"proposed_exclusion_by": run})
                            if column.proposed_exclusion is not None
                            and column.proposed_exclusion_by is None
                            else column
                            for column in table.columns
                        ]
                    }
                )
                for table in snapshot.tables
            ]
        }
    )


def _keep_names(published: list[Concept], fresh: list[Concept]) -> list[Concept]:
    """A fresh concept claiming mostly what one published concept claims takes its name."""
    owner = {i: c for c in published for i in c.identifiers}
    names = {c.name for c in published}
    kept = []
    for concept in fresh:
        votes = Counter(owner[i].name for i in concept.identifiers if i in owner)
        if concept.name in names or not votes:
            kept.append(concept)
            continue
        name, _ = votes.most_common(1)[0]
        old = next(c for c in published if c.name == name)
        synonyms = [concept.label, *concept.synonyms]
        kept.append(
            concept.model_copy(
                update={
                    "name": name,
                    "label": old.label,
                    "synonyms": sorted({*old.synonyms, *synonyms} - {old.label}),
                }
            )
        )
    return kept


def _definition(metric: MetricKnowledge) -> tuple:
    filters = sorted((f.column, f.op, str(f.value)) for f in metric.filters)
    return (metric.aggregation, metric.target_column, tuple(filters), metric.time_column)


def _one_per_definition(metrics: list[MetricKnowledge]) -> list[MetricKnowledge]:
    """A second metric computing the same thing is a second name for it, not a new metric.

    The model names metrics differently from one analysis to the next ("총 매출액",
    "총 결제금액"); the first one, the published one, stays and takes the others'
    names as synonyms.
    """
    kept: dict[tuple, MetricKnowledge] = {}
    for metric in metrics:
        key = (metric.table, metric.status, _definition(metric))
        first = kept.get(key)
        if first is None:
            kept[key] = metric
            continue
        names = [metric.label, *metric.synonyms]
        synonyms = list(dict.fromkeys([*first.synonyms, *(n for n in names if n != first.label)]))
        kept[key] = first.model_copy(update={"synonyms": synonyms})
    return list(kept.values())
