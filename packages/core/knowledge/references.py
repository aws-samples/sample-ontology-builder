"""References checked on every publication, including analysis and direct writers."""

from core.knowledge.edit import EditError
from core.knowledge.model import KnowledgeSnapshot


def validate_references(snapshot: KnowledgeSnapshot) -> None:
    concepts = {c.name for c in snapshot.concepts}
    for relation in snapshot.relation_types:
        missing = {relation.domain, relation.range} - concepts
        if missing:
            raise EditError(
                f"관계 {relation.name}이 참조하는 개념이 없습니다: {', '.join(sorted(missing))}"
            )
    metrics = {m.id for m in snapshot.metrics}
    for metric in snapshot.metrics:
        if metric.divide_by is not None and metric.divide_by not in metrics:
            raise EditError(f"지표 {metric.id}의 분모 지표가 없습니다: {metric.divide_by}")
