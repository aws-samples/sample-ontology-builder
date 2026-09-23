"""Combine a source's new knowledge with what the project already knows."""

from knoria_core.knowledge.model import KnowledgeSnapshot


def replace_source(
    active: KnowledgeSnapshot | None, fresh: KnowledgeSnapshot, source_id: str
) -> KnowledgeSnapshot:
    """`fresh` replaces everything `active` knew about `source_id`; other sources stay.

    Concepts are shared across sources, so they are merged by name, identifiers
    of the replaced source dropped first.
    """
    if active is None:
        return fresh
    replaced = {t.id for t in active.tables if t.source_id == source_id}
    fresh_tables = {t.id for t in fresh.tables}
    gone = replaced | fresh_tables

    def keeps(table_id: str) -> bool:
        return table_id not in gone

    concepts = {}
    for concept in active.concepts:
        kept = [i for i in concept.identifiers if keeps(i.rsplit(".", 1)[0])]
        if kept:
            concepts[concept.name] = concept.model_copy(update={"identifiers": kept})
    for concept in fresh.concepts:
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
    return fresh.model_copy(
        update={
            "analysis_runs": [*active.analysis_runs, *fresh.analysis_runs][-20:],
            "tables": [t for t in active.tables if keeps(t.id)] + fresh.tables,
            "joins": [j for j in active.joins if keeps(j.child_table) and keeps(j.parent_table)]
            + fresh.joins,
            "code_domains": [d for d in active.code_domains if keeps(d.table)] + fresh.code_domains,
            "concepts": sorted(concepts.values(), key=lambda c: c.name),
            "metrics": [m for m in active.metrics if keeps(m.table)] + fresh.metrics,
        }
    )
