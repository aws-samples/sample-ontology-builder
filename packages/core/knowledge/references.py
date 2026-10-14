"""References checked on every publication, including analysis and direct writers."""

from core.knowledge.integrity_errors import KnowledgeIntegrityError
from core.knowledge.model import KnowledgeSnapshot

MISSING_DENOMINATOR = "knowledge.missing_denominator: "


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
    concepts = {c.name for c in snapshot.concepts}
    for relation in snapshot.relation_types:
        missing = {relation.domain, relation.range} - concepts
        if missing:
            raise KnowledgeIntegrityError(
                "knowledge.missing_concept",
                f"relation_type:{relation.name}",
                f"관계 {relation.name}이 참조하는 개념이 없습니다: {', '.join(sorted(missing))}",
                [f"concept:{name}" for name in sorted(missing)],
            )
    existing = missing_denominators(previous) if previous is not None else set()
    for metric, denominator in sorted(missing_denominators(snapshot) - existing):
        raise KnowledgeIntegrityError(
            "knowledge.missing_denominator",
            f"metric:{metric}",
            f"지표 {metric}의 분모 지표가 없습니다: {denominator}",
            [f"metric:{denominator}"],
        )
    return annotate_missing_denominators(snapshot)
