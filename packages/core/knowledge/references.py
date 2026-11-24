"""References checked on every publication, including analysis and direct writers."""

from typing import Literal

from pydantic import BaseModel, Field, computed_field

from core.knowledge.integrity_errors import KnowledgeIntegrityError
from core.knowledge.model import KnowledgeSnapshot, MetricComputation, MetricKnowledge

MISSING_DENOMINATOR = "knowledge.missing_denominator: "

type PairRemovalReason = Literal[
    "missing_metric", "same_metric", "invalid_smaller", "invalid_decision"
]


class RemovedDefinitionPair(BaseModel):
    index: int
    metrics: tuple[str, str]
    reason: PairRemovalReason
    missing: list[str] = Field(default_factory=list)
    smaller: str | None = None
    decided: str | None = None


class ChangedNameCollision(BaseModel):
    index: int
    word: str
    before: list[str]
    after: list[str]


class ArchivedMetricProposal(BaseModel):
    path: str
    metric: str
    proposed_by: str | None = None
    missing: list[str]
    value: MetricKnowledge


class ArchivedDeclinedDefinition(BaseModel):
    path: str
    metric: str
    missing: list[str]
    value: MetricComputation


class ReferenceNormalizationReport(BaseModel):
    """A receipt for derived records removed from a new snapshot, not its history.

    Original records, including their measurements and decisions, remain in the
    input snapshot's immutable version. Invalid nested proposals/declines are kept
    in full here, for the publication's archive. Active computations and edit
    history are never changed.
    """

    format: Literal[1] = 1
    removed_definition_pairs: list[RemovedDefinitionPair] = Field(default_factory=list)
    changed_name_collisions: list[ChangedNameCollision] = Field(default_factory=list)
    archived_metric_proposals: list[ArchivedMetricProposal] = Field(default_factory=list)
    archived_declined_definitions: list[ArchivedDeclinedDefinition] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def changed(self) -> bool:
        return bool(
            self.removed_definition_pairs
            or self.changed_name_collisions
            or self.archived_metric_proposals
            or self.archived_declined_definitions
        )


def normalize_references(
    snapshot: KnowledgeSnapshot,
) -> tuple[KnowledgeSnapshot, ReferenceNormalizationReport]:
    """Clean derived references against this snapshot's metric IDs, without guessing.

    A historical pair's measurements cannot be reassigned to a replacement metric:
    a folded monthly metric and its combined family have different populations.
    Keep only well-formed pairs and collision groups of at least two distinct,
    present metrics. Inapplicable nested proposals and declined definitions are
    archived, never guessed into another definition. Active computations and edit
    history are never repaired here.
    """
    metrics = {metric.id for metric in snapshot.metrics}
    report = ReferenceNormalizationReport()

    def normalize_metric(metric: MetricKnowledge, path: str) -> MetricKnowledge:
        updates: dict[str, object] = {}
        proposed = metric.proposed
        if proposed is not None:
            missing = sorted(
                {proposed.id, *([proposed.divide_by] if proposed.divide_by is not None else [])}
                - metrics
            )
            if missing:
                report.archived_metric_proposals.append(
                    ArchivedMetricProposal(
                        path=f"{path}.proposed",
                        metric=metric.id,
                        proposed_by=metric.proposed_by,
                        missing=missing,
                        value=proposed,
                    )
                )
                updates.update(proposed=None, proposed_by=None)
            else:
                cleaned = normalize_metric(proposed, f"{path}.proposed")
                if cleaned is not proposed:
                    updates["proposed"] = cleaned
        declined = []
        for index, definition in enumerate(metric.declined):
            if definition.divide_by is not None and definition.divide_by not in metrics:
                report.archived_declined_definitions.append(
                    ArchivedDeclinedDefinition(
                        path=f"{path}.declined[{index}]",
                        metric=metric.id,
                        missing=[definition.divide_by],
                        value=definition,
                    )
                )
            else:
                declined.append(definition)
        if len(declined) != len(metric.declined):
            updates["declined"] = declined
        return metric.model_copy(update=updates) if updates else metric

    normalized_metrics = [
        normalize_metric(metric, f"metrics[{index}]")
        for index, metric in enumerate(snapshot.metrics)
    ]
    pairs = []
    for index, pair in enumerate(snapshot.definition_pairs):
        missing = sorted(set(pair.metrics) - metrics)
        reason: PairRemovalReason | None = (
            "missing_metric"
            if missing
            else "same_metric"
            if pair.metrics[0] == pair.metrics[1]
            else "invalid_smaller"
            if pair.smaller is not None and pair.smaller not in pair.metrics
            else "invalid_decision"
            if pair.decided is not None and pair.decided not in pair.metrics
            else None
        )
        if reason is None:
            pairs.append(pair)
        else:
            report.removed_definition_pairs.append(
                RemovedDefinitionPair(
                    index=index,
                    metrics=pair.metrics,
                    reason=reason,
                    missing=missing,
                    smaller=pair.smaller,
                    decided=pair.decided,
                )
            )
    collisions = []
    for index, collision in enumerate(snapshot.name_collisions):
        kept = list(dict.fromkeys(id for id in collision.metrics if id in metrics))
        if len(kept) < 2:
            kept = []
        if kept != collision.metrics:
            report.changed_name_collisions.append(
                ChangedNameCollision(
                    index=index, word=collision.word, before=collision.metrics, after=kept
                )
            )
        if kept:
            collisions.append(
                collision
                if kept == collision.metrics
                else collision.model_copy(update={"metrics": kept})
            )
    if not report.changed:
        return snapshot, report
    normalized = snapshot.model_copy(
        update={
            "metrics": normalized_metrics,
            "definition_pairs": pairs,
            "name_collisions": collisions,
        }
    )
    archive = (
        ReferenceNormalizationReport.model_validate(snapshot._reference_normalization)
        if snapshot._reference_normalization
        else ReferenceNormalizationReport()
    )
    for field in (
        "removed_definition_pairs",
        "changed_name_collisions",
        "archived_metric_proposals",
        "archived_declined_definitions",
    ):
        previous = getattr(archive, field)
        seen = {item.model_dump_json() for item in previous}
        previous.extend(
            item for item in getattr(report, field) if item.model_dump_json() not in seen
        )
    normalized._reference_normalization = archive.model_dump(mode="json")
    return normalized, report


def missing_denominators(snapshot: KnowledgeSnapshot) -> set[tuple[str, str]]:
    metrics = {m.id for m in snapshot.metrics}
    return {
        (m.id, m.divide_by)
        for m in snapshot.metrics
        if m.divide_by is not None and m.divide_by not in metrics
    }


def annotate_missing_denominators(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """Display historical defects on reads too, without changing stored versions."""
    missing = missing_denominators(snapshot)
    metrics = []
    for metric in snapshot.metrics:
        problems = [p for p in metric.problems if not p.startswith(MISSING_DENOMINATOR)]
        if (metric.id, metric.divide_by) in missing:
            problems.append(f"{MISSING_DENOMINATOR}분모 지표가 없습니다: {metric.divide_by}")
        metrics.append(metric.model_copy(update={"problems": problems}))
    return snapshot.model_copy(update={"metrics": metrics})


def validate_references(
    snapshot: KnowledgeSnapshot, previous: KnowledgeSnapshot | None = None
) -> KnowledgeSnapshot:
    """Validate a prospective snapshot; ``previous`` is kept for caller compatibility.

    Old versions are read with annotations, not passed through publication validation.
    """
    concepts = {c.name for c in snapshot.concepts}
    for relation in snapshot.relation_types:
        # An end not said ("") is any concept (edit.py RelationTypeAdd): no reference.
        missing = {relation.domain, relation.range} - concepts - {""}
        if missing:
            raise KnowledgeIntegrityError(
                "knowledge.missing_concept",
                f"relation_type:{relation.name}",
                f"관계 {relation.name}이 참조하는 개념이 없습니다: {', '.join(sorted(missing))}",
                [f"concept:{name}" for name in sorted(missing)],
            )
    # A concept a definition is made of, said a kind of, or related to (and a thing it is
    # related to) is one the knowledge holds: one gone would leave the definition meaning
    # something else (edit.py refuses its removal).
    names = {t.term for t in snapshot.terms}
    held = {
        "term": names,
        "concept": {c.name for c in snapshot.concepts},
        "individual": {i.name for i in snapshot.individuals},
    }
    for term in snapshot.terms:
        if term.structure is None:
            continue
        # Its relations' targets too: a thing it is related to, gone, leaves it saying another.
        missing = {*term.structure.uses, *term.structure.broader} - names
        missing |= {
            r.target
            for r in term.structure.relations
            if r.target not in held[r.target_kind] and r.target != term.term
        }
        if missing:
            raise KnowledgeIntegrityError(
                "knowledge.missing_term",
                f"term:{term.term}",
                f"정의 {term.term}이(가) 쓰는 개념이 없습니다: {', '.join(sorted(missing))}",
                [f"term:{name}" for name in sorted(missing)],
            )
    # A named thing said one of a concept (or a concept defined): one the knowledge holds.
    for individual in snapshot.individuals:
        kind = individual.kind_of
        if kind and kind not in held["concept"] and kind not in names:
            raise KnowledgeIntegrityError(
                "knowledge.missing_term",
                f"individual:{individual.name}",
                f"개체 {individual.name}이(가) 속한 개념이 없습니다: {kind}",
                [f"term:{kind}"],
            )
    # Historical versions remain readable via annotate_missing_denominators. Every
    # newly published snapshot must close its executable references, including a
    # defect inherited unchanged from its previous version.
    for metric, denominator in sorted(missing_denominators(snapshot)):
        raise KnowledgeIntegrityError(
            "knowledge.missing_denominator",
            f"metric:{metric}",
            f"지표 {metric}의 분모 지표가 없습니다: {denominator}",
            [f"metric:{denominator}"],
        )
    _, report = normalize_references(snapshot)
    if report.changed:
        raise KnowledgeIntegrityError(
            "knowledge.invalid_derived_reference",
            "knowledge",
            "현재 지표와 맞지 않는 비교·제안·거절 참조를 먼저 정리해 주세요.",
            [
                *(
                    f"definition_pair:{'|'.join(pair.metrics)}"
                    for pair in report.removed_definition_pairs
                ),
                *(f"name_collision:{item.word}" for item in report.changed_name_collisions),
                *(item.path for item in report.archived_metric_proposals),
                *(item.path for item in report.archived_declined_definitions),
            ],
        )
    return annotate_missing_denominators(snapshot)
