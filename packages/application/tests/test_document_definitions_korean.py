"""A purchasing project as a user tested it (2026-10-21): Korean documents over a
warehouse whose columns are English. A document's "활성 공급사" is the metric "활성 공급업체
수" (the knowledge's synonyms of a supplier); its "구매 금액" is defined inside another
term's sentence. Both are cards and asked back; a ratio of the same suppliers, and the
subtotal it agrees with, are not. Synthetic tables and wording."""

from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import CONTEXT, pending
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.analysis.interpret import Filter
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentStatement,
    Evidence,
)
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.query.definition_choice import definition_choice
from core.query.spec import Measure, QuerySpec

NOW = datetime(2026, 10, 21, tzinfo=UTC)
VENDOR, ORDER = "purchasing.vendor", "purchasing.purchase_order_header"


def metric(table, name, label, synonyms, aggregation, column, filters=()):
    return MetricKnowledge(
        id=f"{table}.{name}",
        name=name,
        label=label,
        synonyms=synonyms,
        table=table,
        aggregation=aggregation,
        target_column=column,
        filters=list(filters),
        time_column=None,
    )


ACTIVE_FLAG = [Filter(column="active_flag", op="=", value="true")]
ACTIVE = metric(VENDOR, "active", "활성 공급업체 수", ["거래 중인 공급사 수"], "count_distinct",
                "business_entity_id", ACTIVE_FLAG)  # fmt: skip
SHARE = metric(VENDOR, "active_share", "활성 공급업체 비율", ["활성 업체 비율"], "count_distinct",
               "business_entity_id", ACTIVE_FLAG)  # fmt: skip
TOTAL = metric(ORDER, "total", "총 결제 금액 합계", ["구매 금액 합계", "총 발주 금액"], "sum",
               "total_due")  # fmt: skip
SUBTOTAL = metric(ORDER, "subtotal", "소계 합계", ["세전 구매액"], "sum", "sub_total")


def knowledge() -> KnowledgeSnapshot:
    def table(id_, label, *columns):
        database, name = id_.split(".")
        return TableKnowledge(
            id=id_, database=database, name=name, label=label, source_id="s",
            columns=[ColumnKnowledge(name=c, type="string") for c in columns],
        )  # fmt: skip

    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            table(VENDOR, "공급업체", "business_entity_id", "active_flag"),
            table(ORDER, "구매 주문 헤더", "purchase_order_id", "sub_total", "total_due"),
        ],
        joins=[],
        code_domains=[],
        concepts=[
            Concept(
                name="vendor",
                label="공급업체",
                synonyms=["공급사", "벤더", "거래처"],
                identifiers=[f"{VENDOR}.business_entity_id"],
            ),
            Concept(name="customer", label="고객", synonyms=["거래처", "구매자"]),
            Concept(
                name="purchase_order",
                label="구매 주문",
                synonyms=["구매 오더", "발주", "PO"],
                identifiers=[f"{ORDER}.purchase_order_id"],
            ),
        ],
        metrics=[ACTIVE, SHARE, TOTAL, SUBTOTAL],
    )


ACTIVE_TEXT = (
    "활성 공급사는 공급사 마스터에 사용 상태(Active)로 등록되어 있고 최근 6개월 이내에 "
    "발행된 구매오더가 1건 이상 있는, 두 조건을 모두 만족하는 공급사이다."
)
AMOUNT_TEXT = (
    "승인 기준 구매오더 금액은 품목 소계에 세금과 운임을 더한 총액(Total Due)이며, 구매 실적 "
    "보고의 구매 금액은 세금·운임을 뺀 소계(Subtotal) 기준으로 집계한다."
)


def read(id_, *said):
    entity = DocumentEntity(
        id="e1", name="문서", concept="document",
        mentions=[Evidence(segment=0, quote=said[0][1][:10], start=0, end=10)],
    )  # fmt: skip
    return DocumentAnalysis(
        project_id="p", document_id=id_, version=1, created_at=NOW, model="m",
        prompt_version="1", entities=[entity],
        statements=[
            DocumentStatement(
                id=f"s{i}", kind="definition", term=term, text=text, entities=["e1"],
                evidence=Evidence(segment=i, quote=text, start=0, end=len(text)),
            )
            for i, (term, text) in enumerate(said)
        ],
    )  # fmt: skip


def document(id_, name):
    return Document(
        id=id_, project_id="p", name=name, media_type="application/pdf", uploaded_by="u",
        uploaded_at=NOW, status="analyzed", analysis_version=1, sha256=id_ * 4,
    )  # fmt: skip


def registered():
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    intake.document(
        document("policy", "01-purchasing-approval-policy.pdf"),
        read("policy", ("구매오더 금액", AMOUNT_TEXT), ("총액(Total Due)", AMOUNT_TEXT)),
    )
    intake.document(
        document("rating", "02-vendor-rating-standard.pdf"),
        read("rating", ("활성 공급사", ACTIVE_TEXT)),
    )
    return registry


def test_a_synonym_of_the_subject_and_a_word_defined_inside_a_sentence_make_cards():
    registry = registered()
    cards = {
        row.data["definition"]["word"]: row.data["definition"]["alternatives"]
        for row in registry.records.page("p", CONTEXT)[0]
        if "definition" in row.data
    }
    assert sorted(cards) == ["구매 금액", "활성 공급사"]
    # The supplier's count, not its ratio (another figure of them).
    [active] = cards["활성 공급사"]
    assert active["metrics"] == [ACTIVE.id] and active["document_id"] == "rating"
    # The sentence's own clause: the subtotal, against the total the metric adds up.
    [amount] = cards["구매 금액"]
    assert amount["metrics"] == [TOTAL.id]
    assert amount["meaning"].startswith("구매 금액은") and "소계(Subtotal)" in amount["meaning"]
    assert amount["citations"] == ["document:policy#analysis-1/segment-0"]
    assert {d.word for d in pending(registry.records, "p")} == {"구매 금액", "활성 공급사"}


def test_questions_saying_either_word_are_asked_back():
    data = knowledge()
    data._document_definitions = pending(registered().records, "p")

    def asked(metric_id, text):
        spec = QuerySpec(answerable=True, measures=[Measure(metric=metric_id, label="값")])
        return definition_choice(data, spec, text)

    vendors = asked(ACTIVE.id, "활성 공급사 몇 곳이야?")
    assert vendors is not None and vendors.term == "활성 공급사"
    assert [o.label.split(" (")[0] for o in vendors.options] == ["문서의 정의", "활성 공급업체 수"]
    # Said as the knowledge names the supplier too.
    assert asked(ACTIVE.id, "활성 공급업체 수 알려줘") is not None
    amount = asked(TOTAL.id, "이번 달 구매 금액 알려줘")
    assert amount is not None and amount.term == "구매 금액"
    # The subtotal metric the document agrees with is read without a question.
    assert asked(SUBTOTAL.id, "이번 달 소계 합계") is None
