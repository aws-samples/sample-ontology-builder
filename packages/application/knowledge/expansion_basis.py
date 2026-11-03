"""The relevant current definition, not the whole knowledge version, bounds decision memory."""

from application.documents.proposal_review import review_key
from application.knowledge.evidence import declares
from application.knowledge.identifier_store import IdentifierRepository
from core.knowledge.computation import definition_key
from core.knowledge.edit import (
    Change,
    ConceptAdd,
    EditError,
    MetricAdd,
    MetricUpdate,
    RelationTypeAdd,
    TermAdd,
)
from core.knowledge.identifier_references import remap_references
from core.knowledge.model import KnowledgeSnapshot, MetricComputation, MetricKnowledge
from core.knowledge.proposal_identity import definition, fingerprint


def metric_decision_needed(
    change: Change, snapshot: KnowledgeSnapshot, existing: MetricKnowledge | None = None
) -> bool:
    """Labels and already settled computations do not create another calculation choice.
    `existing`: the metric of the snapshot the change names, when the caller has it."""
    if not isinstance(change, MetricAdd):
        return False
    if existing is None:
        existing = next(
            (m for m in snapshot.metrics if (m.table, m.name) == (change.table, change.name)),
            None,
        )
    if existing is None:
        return True  # An unmatched identifier is not proof that a decision is unnecessary.
    if all(
        getattr(change.definition, field) == getattr(existing, field)
        for field in MetricComputation.model_fields
    ):
        return False  # Most analysis receipts already match; avoid rebuilding their indexes.
    proposed = existing.model_copy(
        update={
            field: getattr(change.definition, field) for field in MetricComputation.model_fields
        }
    )
    metrics = {m.id: m for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    proposed_key = definition_key(proposed, table=existing.table, metrics=metrics, tables=tables)
    return proposed_key != definition_key(
        existing, table=existing.table, metrics=metrics, tables=tables
    ) and all(
        proposed_key
        != definition_key(
            existing.model_copy(
                update={field: getattr(declined, field) for field in MetricComputation.model_fields}
            ),
            table=existing.table,
            metrics=metrics,
            tables=tables,
        )
        for declined in existing.declined
    )


def matches_current(change: Change, snapshot: KnowledgeSnapshot) -> bool:
    if isinstance(change, MetricAdd):
        existing = next(
            (
                item
                for item in snapshot.metrics
                if (item.table, item.name) == (change.table, change.name)
            ),
            None,
        )
        return (
            existing is not None
            and existing.model_dump(include=set(type(change.definition).model_fields))
            == change.definition.model_dump()
        )
    if isinstance(change, TermAdd):
        existing = next(
            (
                item
                for item in snapshot.terms
                if item.term.strip().casefold() == change.term.term.strip().casefold()
            ),
            None,
        )
        return (
            existing is not None
            and declares(change, snapshot)
            and (sorted(existing.synonyms) == sorted(change.term.synonyms))
        )
    return isinstance(change, ConceptAdd | RelationTypeAdd) and selected_matches(change, snapshot)


def selected_matches(change: Change, snapshot) -> bool:
    if isinstance(change, ConceptAdd):
        actual = next((item for item in snapshot.concepts if item.name == change.name), None)
        fields = {"name", "label", "description", "synonyms"}
        return actual is not None and definition(
            "concept", actual.model_dump(include=fields)
        ) == definition("concept", change.model_dump(include=fields))
    if isinstance(change, RelationTypeAdd):
        actual = next(
            (item for item in snapshot.relation_types if item.name == change.relation.name), None
        )
        fields = {"name", "label", "description", "domain", "range"}
        return actual is not None and definition(
            "relation", actual.model_dump(include=fields)
        ) == definition("relation", change.relation.model_dump(include=fields))
    return True


def validate_selected(changes: list[Change], snapshot) -> None:
    for change in changes:
        if not selected_matches(change, snapshot):
            name = change.name if isinstance(change, ConceptAdd) else change.relation.name
            raise EditError(
                f"{name}: 선택한 정의가 기존 정의와 다릅니다. "
                "별개의 이름으로 정의하거나 기존 정의를 먼저 정리하세요."
            )


def canonical_snapshot(
    snapshot: KnowledgeSnapshot, identifiers: IdentifierRepository | None
) -> KnowledgeSnapshot:
    if snapshot.identifier_format != "legacy" or identifiers is None:
        return snapshot
    return remap_references(
        snapshot,
        {
            table.id: identifiers.table(
                snapshot.project_id,
                table.source_id,
                table.database,
                table.name,
            ).id
            for table in snapshot.tables
        },
    )


def review_basis(change: Change, snapshot) -> str:
    metric = None
    if isinstance(change, MetricAdd | MetricUpdate):
        name = change.metric if isinstance(change, MetricUpdate) else None
        found = next(
            (
                item
                for item in snapshot.metrics
                if (
                    item.id == name
                    if isinstance(change, MetricUpdate)
                    else (item.table, item.name) == (change.table, change.name)
                )
            ),
            None,
        )
        if found is not None:
            metric = found.model_dump(
                include={
                    "id",
                    "table",
                    "name",
                    "label",
                    "description",
                    "synonyms",
                    "aggregation",
                    "target_column",
                    "filters",
                    "time_column",
                    "divide_by",
                }
            )
    return fingerprint(
        [
            review_key(snapshot.project_id, "", [change], "", snapshot),
            metric,
        ]
    )
