"""What a metric is found named by in documents (document_definitions.name_stems): its
names, those with a concept's other name, and those without a count's ending; the words
found are then told by names_metric, as the registry matches them. Synthetic knowledge."""

from datetime import UTC, datetime

from core.knowledge.document_definitions import name_stems, names_metric
from core.knowledge.model import Concept, KnowledgeSnapshot, MetricKnowledge


def snapshot():
    metric = MetricKnowledge(
        id="shop.vendor.active", name="active", label="활성 공급사 수", synonyms=[],
        table="shop.vendor", aggregation="count_distinct", target_column="id", time_column=None,
    )  # fmt: skip
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[], tables=[],
        joins=[], code_domains=[], metrics=[metric],
        concepts=[Concept(name="supplier", label="공급사", synonyms=["공급업체"], bindings=[])],
    ), metric  # fmt: skip


def test_a_metric_is_found_by_a_concepts_other_name_and_without_its_ending():
    known, metric = snapshot()
    stems = name_stems(metric, known)
    assert {"활성공급사수", "활성공급사", "활성공급업체수", "활성공급업체"} <= stems
    # Each word holding a stem is a candidate; the registry's rule says which name it.
    assert names_metric(known, metric, "활성 공급업체")
    assert names_metric(known, metric, "활성 공급사 수")
    assert not names_metric(known, metric, "활성 공급업체 비율")
    # Without the knowledge's concepts, its own names only.
    assert name_stems(metric) == {"활성공급사수", "활성공급사"}
