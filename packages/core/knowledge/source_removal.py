"""The knowledge without a source's tables (all of them: the source is removed; or some:
a table of it deleted), everything else as it was.

Removing them is what a re-analysis of the source would publish had those tables gone
from it: merge_source with nothing fresh for them (the source's other tables held as
they are), then people's edits replayed, those about what is gone skipped and named. So
a removed table takes its joins, shared axes and domains, code sets, metrics, concept
identifiers, aliases, identity reviews and the concept relations read on it with it, by
the very rules an analysis keeps, and nothing of another source changes. Terms, concepts
a document introduced and individuals stay: they are the project's, not the source's.
"""

from core.knowledge.edit import replay
from core.knowledge.merge import merge_source
from core.knowledge.model import KnowledgeSnapshot


def removed_tables(snapshot: KnowledgeSnapshot, source_id: str, tables: frozenset[str] | None):
    """The tables of `source_id` the snapshot knows that a removal takes: all of them, or
    those of `tables` (by id, database.name)."""
    own = {t.id for t in snapshot.tables if t.source_id == source_id}
    return frozenset(own if tables is None else own & tables)


def without_source(
    active: KnowledgeSnapshot, source_id: str, tables: frozenset[str] | None = None
) -> tuple[KnowledgeSnapshot, list[str]]:
    """`active` with nothing of `source_id`'s tables (or of `tables` of them), and the
    edits skipped for it (what they were about is gone). The version and its time are
    the caller's to set."""
    gone = removed_tables(active, source_id, tables)
    held = frozenset(t.id for t in active.tables if t.source_id == source_id) - gone
    # What an analysis of the source would bring, were those tables gone: nothing. Every
    # field merge_source does not take from the analysis is the active one's.
    nothing = active.model_copy(
        update={
            "analysis_runs": [],
            "tables": [],
            "joins": [],
            "same_rows": [],
            "shared_axes": [],
            "shared_domains": [],
            "unconfirmed_pairs": [],
            "code_domains": [],
            "code_sets": [],
            "concepts": [],
            "metrics": [],
            "definition_pairs": [],
            "source_context": {},
            "table_aliases": {},
            "identity_scopes": {},
            "reference_reviews": [],
        }
    )
    merged = merge_source(active, nothing, source_id, held=held).snapshot
    # A relation read on a table that is gone (where the analysis found it) goes with it;
    # one stated on concepts alone stays.
    merged = merged.model_copy(
        update={"concept_relations": [r for r in merged.concept_relations if r.table not in gone]}
    )
    if tables is None:
        # The source itself is gone: so is what its explanation materials said, and that its
        # relationships were read.
        merged = merged.model_copy(
            update={
                "source_context": {
                    k: v for k, v in merged.source_context.items() if k != source_id
                },
                "same_rows_read": {
                    k: v for k, v in merged.same_rows_read.items() if k != source_id
                },
            }
        )
    return replay(merged)
