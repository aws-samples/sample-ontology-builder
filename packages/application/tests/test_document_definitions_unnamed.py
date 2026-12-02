"""A document's definition of a word no metric names, compared by structure with the
metrics counting or adding up the same thing under another name (application/knowledge/
document_definitions.py, _of_no_metric): the same structure is equivalent (nothing to
decide), one condition apart is the same figure defined otherwise (a card), two or more
apart is another figure of the same rows (no card). Words alone never pair them.
Synthetic tables and wording."""

from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import CONTEXT, Comparer, compared, pending
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.analysis.interpret import Filter
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.definition_structure import DefinedCondition, StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge

NOW = datetime(2026, 12, 2, tzinfo=UTC)
PAYMENT = "club.payment"


def metric(name, label, aggregation, column, *filters, table=PAYMENT, divide_by=None):
    return MetricKnowledge(
        id=f"{table}.{name}",
        name=name,
        label=label,
        table=table,
        aggregation=aggregation,
        target_column=column,
        filters=[Filter(column=c, op=op, value=v) for c, op, v in filters],
        time_column=None,
        divide_by=divide_by,
    )


# The data's figures: none is named 결제 총액 or 결제 건수.
PAID = metric("paid_total", "총 결제 금액", "sum", "amount", ("status", "=", "paid"))
STORE = metric(
    "store_paid",
    "1호 매장 결제 금액",
    "sum",
    "amount",
    ("status", "=", "paid"),
    ("store_id", "=", "1"),
)
TAX = metric("tax_total", "세금 합계", "sum", "tax", ("status", "=", "paid"))
PAID_COUNT = metric("paid_rows", "결제 완료 수", "count", None, ("status", "=", "paid"))


def condition(column, op, value):
    return DefinedCondition(table=PAYMENT, column=column, op=op, value=value)


def summed(*conditions, column="amount"):
    return StructuredDefinition(
        mapped=True, table=PAYMENT, aggregation="sum", column=column, conditions=list(conditions)
    )


PAID_ONLY = condition("status", "=", "paid")
# How the model reads each definition onto the catalog (definition_structure.structured).
SAME = "결제 상태가 완료인 결제의 금액을 모두 더한 값"
REFUNDS_TOO = "완료되거나 환불된 결제의 금액을 모두 더한 값"
NOT_DISPUTED = "완료된 결제 중 분쟁이 없는 결제의 금액을 모두 더한 값"
ANY_STATUS = "모든 결제의 금액을 더한 값"
STORE_WEB = "1호 매장의 온라인 결제 중 완료된 결제의 금액"
TAXED = "완료된 결제의 세금을 더한 값"
COUNTED = "완료된 결제의 건수"
STRUCTURES = {
    SAME: summed(PAID_ONLY),
    REFUNDS_TOO: summed(condition("status", "in", ["paid", "refunded"])),
    NOT_DISPUTED: summed(PAID_ONLY, condition("disputed", "=", "N")),
    ANY_STATUS: summed(),
    STORE_WEB: summed(PAID_ONLY, condition("store_id", "=", "1"), condition("channel", "=", "web")),
    TAXED: summed(PAID_ONLY, column="tax"),
    COUNTED: StructuredDefinition(
        mapped=True, table=PAYMENT, aggregation="count", conditions=[PAID_ONLY]
    ),
}
COMPARER = Comparer(structure=lambda _snapshot, _tables, _word, meaning: STRUCTURES.get(meaning))


def knowledge(*metrics: MetricKnowledge) -> KnowledgeSnapshot:
    columns = ["payment_id", "amount", "tax", "status", "store_id", "channel", "disputed"]
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=PAYMENT,
                database="club",
                name="payment",
                label="결제",
                description="회원의 결제 기록: 금액, 세금, 상태",
                source_id="s",
                columns=[ColumnKnowledge(name=c, type="string") for c in columns],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=list(metrics) or [PAID, STORE, TAX, PAID_COUNT],
    )


def read(word: str, meaning: str, data: KnowledgeSnapshot | None = None) -> DocumentDefinition:
    definition = DocumentDefinition(word=word, meaning=meaning, document_id="guide")
    return compared(data or knowledge(), definition, COMPARER)


def test_the_same_structure_under_another_name_is_equivalent_and_no_card():
    held = read("결제 총액", SAME)
    assert held.usable and held.equivalent == [PAID.id]
    assert held.metrics == []
    # The store's figure is another figure of the same rows; the tax another column.
    assert STORE.id not in held.reasons and TAX.id not in held.reasons


def test_one_condition_apart_under_another_name_is_a_conflict():
    # A value of the same column changed.
    held = read("결제 총액", REFUNDS_TOO)
    assert held.metrics == [PAID.id] and held.equivalent == []
    assert "문서에만 있는 조건" in held.reasons[PAID.id]
    # A condition added.
    held = read("결제 총액", NOT_DISPUTED)
    assert held.metrics == [PAID.id]
    assert "disputed" in held.reasons[PAID.id]
    # A condition dropped.
    held = read("결제 총액", ANY_STATUS)
    assert held.metrics == [PAID.id]
    assert "지표에만 있는 조건" in held.reasons[PAID.id]
    # Each still read with as the document's definition while it is decided.
    assert held.usable and held.structure


def test_two_conditions_apart_is_another_figure_and_no_card():
    held = read("온라인 1호점 결제", STORE_WEB)
    # 1호 매장 결제 금액 is one apart (channel added): the same figure defined otherwise.
    assert held.metrics == [STORE.id]
    # Without that metric, 총 결제 금액 is two apart: no reading of it.
    held = read("온라인 1호점 결제", STORE_WEB, knowledge(PAID, TAX))
    assert held.metrics == [] and held.equivalent == [] and held.reasons == {}
    assert held.usable


def test_another_column_or_a_divided_figure_is_never_paired():
    held = read("결제 세금", TAXED)
    assert held.equivalent == [TAX.id] and held.metrics == []
    share = metric(
        "paid_share", "완료 금액 비율", "sum", "amount", ("status", "=", "paid"),
        divide_by=PAID.id,
    )  # fmt: skip
    held = read("결제 총액", REFUNDS_TOO, knowledge(share))
    assert held.metrics == [] and held.equivalent == []


def test_row_counts_written_either_way_are_compared():
    held = read("결제 건수", COUNTED)
    assert held.equivalent == [PAID_COUNT.id] and held.metrics == []
    open_rows = metric("open_rows", "미완료 수", "count", None, ("status", "=", "open"))
    held = read("결제 건수", COUNTED, knowledge(open_rows))
    assert held.metrics == [open_rows.id]


def test_words_alone_pair_nothing():
    # A definition not read onto the catalog compares with no metric, whatever its words.
    unread = DocumentDefinition(
        word="총 결제 금액 기준", meaning="운영팀이 정한 금액", document_id="guide"
    )
    held = compared(knowledge(), unread, COMPARER)
    assert not held.usable and held.metrics == [] and held.equivalent == []


def registered(meaning: str) -> ExpansionRegistry:
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    document = Document(
        id="guide", project_id="p", name="결제 안내.pdf", media_type="application/pdf",
        uploaded_by="alice", uploaded_at=NOW, status="analyzed", analysis_version=1,
        sha256="g" * 64,
    )  # fmt: skip
    analysis = DocumentAnalysis(
        project_id="p", document_id="guide", version=1, created_at=NOW, model="synthetic",
        prompt_version="1", knowledge_version=1,
        statements=[
            DocumentStatement(
                id="s0", kind="definition", term="결제 총액", text=meaning,
                evidence=Evidence(segment=0, quote=meaning, start=0, end=len(meaning)),
            )
        ],
    )  # fmt: skip
    ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions).document(
        document, analysis, comparer=COMPARER
    )
    return registry


def cards(registry: ExpansionRegistry) -> dict[str, dict]:
    rows = registry.records.page("p", CONTEXT)[0]
    return {r.data["definition"]["word"]: r.data for r in rows if "definition" in r.data}


def test_a_conflict_under_another_name_is_a_decision_card_with_both_definitions():
    registry = registered(REFUNDS_TOO)
    card = cards(registry)["결제 총액"]
    assert f"definition:metric:{PAID.id}" in card["need"]["affected"]
    said = " ".join(card["need"]["alternatives"])
    assert REFUNDS_TOO in said and "총 결제 금액" in said
    [held] = pending(registry.records, "p")
    assert held.metrics == [PAID.id] and held.usable


def test_an_equivalent_under_another_name_is_no_card_and_stays_usable():
    registry = registered(SAME)
    assert "결제 총액" not in cards(registry)
    [held] = pending(registry.records, "p")
    assert held.usable and held.equivalent == [PAID.id] and held.metrics == []
