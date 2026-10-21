"""A document's definition of a word a metric defines otherwise: found by the linker's
word matching (knowledge/document_definitions.py) and, while undecided, asked back when
a question says the word (query/definition_choice.py). Synthetic tables and documents."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.document_definitions import DocumentDefinition, conflicts, named
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.query.definition_choice import definition_choice
from core.query.spec import Measure, QuerySpec
from core.query.terms import term_from_option

VENDOR = table(
    "shop.vendor",
    [
        column("vendor_id", "string", "identifier"),
        column("active_flag", "string", "code", values=["Y", "N"], label="활성 여부"),
    ],
    role="dimension",
    grain_columns=["vendor_id"],
    label="거래처",
)
ORDERS = table(
    "shop.purchase",
    [
        column("order_id", "string", "identifier"),
        column("subtotal", "double", "measure", label="공급가"),
        column("total_amount", "double", "measure", label="합계 금액"),
    ],
    label="구매",
)
# A marketplace's sellers: another subject some documents call vendors too.
SELLER = table(
    "market.seller",
    [column("seller_id", "string", "identifier")],
    role="dimension",
    grain_columns=["seller_id"],
    label="판매자",
)
ACTIVE = MetricKnowledge(
    id="shop.vendor.active_vendors",
    name="active_vendors",
    label="활성 거래처 수",
    synonyms=["active vendors"],
    table="shop.vendor",
    aggregation="count_distinct",
    target_column="vendor_id",
    filters=[Filter(column="active_flag", op="=", value="Y")],
    time_column=None,
)
VENDORS = ACTIVE.model_copy(
    update={
        "id": "shop.vendor.vendors",
        "name": "vendors",
        "label": "거래처 수",
        "synonyms": [],
        "filters": [],
    }
)
AMOUNT = MetricKnowledge(
    id="shop.purchase.purchase_amount",
    name="purchase_amount",
    label="구매 금액",
    synonyms=["purchase amount"],
    table="shop.purchase",
    aggregation="sum",
    target_column="subtotal",
    time_column=None,
)
DOCUMENT = "최근 90일 안에 승인된 발주가 1건 이상 있는 거래처"


def known(**extra) -> KnowledgeSnapshot:
    from core.knowledge.model import Concept, ConceptBinding

    concepts = [
        Concept(
            name="vendor",
            label="거래처",
            bindings=[ConceptBinding(table="shop.vendor", columns=["vendor_id"], identity=True)],
        ),
        Concept(
            name="seller",
            label="판매자",
            bindings=[ConceptBinding(table="market.seller", columns=["seller_id"], identity=True)],
        ),
    ]
    return snapshot([VENDOR, ORDERS, SELLER], metrics=[ACTIVE, VENDORS, AMOUNT]).model_copy(
        update={"concepts": concepts, **extra}
    )


def held(word="활성 거래처", meaning=DOCUMENT) -> DocumentDefinition:
    return DocumentDefinition(
        word=word,
        meaning=meaning,
        document_id="doc-policy",
        document_name="구매 규정.pdf",
        citations=["document:doc-policy#analysis-1/segment-2"],
        metrics=[ACTIVE.id],
    )


def test_a_word_is_matched_as_the_linker_matches_it():
    assert named("활성 거래처", "활성 거래처 수")  # a counter left over
    assert named("Active vendor", "active vendors")  # a plural
    assert not named("거래처", "활성 거래처 수")  # another word, not an ending
    assert not named("ke", "make")  # a short Latin word only as a word of its own


def test_a_definition_the_metric_does_not_state_conflicts_and_one_it_states_does_not():
    data = known()
    # The data counts the flag; the document counts recent approved orders.
    assert conflicts(data, "활성 거래처", DOCUMENT) == ([ACTIVE.id], [])
    # The document says the flag and its value: the metric's own definition.
    assert conflicts(data, "활성 거래처", "활성 여부(active_flag)가 Y인 거래처") == ([], [])
    # The amount adds up the subtotal, as the document says; another column conflicts.
    assert conflicts(data, "구매 금액", "세금 전 공급가(subtotal)의 합") == ([], [])
    total = data.model_copy(
        update={"metrics": [AMOUNT.model_copy(update={"target_column": "total_amount"})]}
    )
    assert conflicts(total, "purchase amount", "the subtotal before tax") == ([AMOUNT.id], [])
    # No metric of the word: nothing to decide.
    assert conflicts(data, "승인 구간", "500만 원 이상은 본부장 승인") == ([], [])
    # A plain count states nothing to compare: a definition of the entity never conflicts.
    assert conflicts(data, "거래처", "물품을 사는 회사") == ([], [])
    assert conflicts(data, "거래처 수", "등록된 회사 수") == ([], [])


def test_a_persons_term_of_another_meaning_conflicts():
    from core.knowledge.model import TermRef

    term = TermKnowledge(
        term="활성 거래처",
        meaning="계약 중인 거래처",
        refers=[TermRef(table="shop.vendor")],
        source="conversation:c",
        added_by="u",
        added_at=datetime.now(UTC),
    )
    data = known(terms=[term])
    assert conflicts(data, "활성 거래처", DOCUMENT)[1] == ["활성 거래처"]
    assert conflicts(data, "활성 거래처", "계약 중인 거래처")[1] == []
    # A term of another subject (the sellers) is no other definition of this one.
    sellers = term.model_copy(update={"refers": [TermRef(table="market.seller")]})
    assert conflicts(known(terms=[sellers]), "활성 거래처", DOCUMENT)[1] == []


def test_like_is_compared_with_like_a_word_of_another_subject_or_period_is_no_conflict():
    data = known()
    # The statement names a seller (its entity linked to the marketplace's concept): the
    # same word, another subject. And one the knowledge does not have at all.
    selling = "이번 달 상품을 1개 이상 등록한 마켓 판매자"
    assert conflicts(data, "활성 거래처", selling, ["seller"]) == ([], [])
    # A concept the knowledge does not have (the document itself, a policy) tells
    # nothing of the subject: the word does ("거래처", the suppliers).
    assert conflicts(data, "활성 거래처", selling, ["document"]) == ([ACTIVE.id], [])
    # Linked to the suppliers' concept: one subject, another scope.
    assert conflicts(data, "활성 거래처", DOCUMENT, ["vendor"]) == ([ACTIVE.id], [])
    # A word naming no subject itself: what its text says decides (the suppliers here).
    other = data.model_copy(
        update={"metrics": [ACTIVE.model_copy(update={"synonyms": ["활성 파트너"]})]}
    )
    assert conflicts(other, "활성 파트너", DOCUMENT) == ([ACTIVE.id], [])
    assert conflicts(other, "활성 파트너", selling) == ([], [])  # the sellers'
    # Another period grain: a monthly figure is not the daily one.
    daily = data.model_copy(
        update={"metrics": [ACTIVE.model_copy(update={"description": "일간 활성 거래처"})]}
    )
    assert conflicts(daily, "활성 거래처", "월간 발주가 있는 거래처") == ([], [])
    assert conflicts(daily, "활성 거래처", "하루 동안 발주가 있는 거래처") == ([ACTIVE.id], [])


def counted(metric_id=ACTIVE.id) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[Measure(metric=metric_id, label="거래처 수")])


def with_held(data: KnowledgeSnapshot, *definitions: DocumentDefinition) -> KnowledgeSnapshot:
    data._document_definitions = list(definitions)
    return data


def test_a_question_saying_the_word_is_asked_which_definition_and_the_choice_is_learned():
    data = with_held(known(), held())
    asking = definition_choice(data, counted(), "활성 거래처 몇 곳이야?")
    assert asking is not None and asking.kind == "choice" and asking.term == "활성 거래처"
    document, metric = asking.options
    assert document.label == "문서의 정의 (구매 규정.pdf)" and DOCUMENT in document.meaning
    assert metric.label.startswith("활성 거래처 수")
    assert [(r.table, r.column, r.values) for r in metric.refers] == [
        ("shop.vendor", "active_flag", ["Y"])
    ]
    # The person picks the document's: a term of the word, which the question reads again.
    term = term_from_option(asking, document, source="conversation:c", added_by="alice")
    assert term.term == "활성 거래처" and DOCUMENT in term.meaning
    taught = data.model_copy(update={"terms": [term]})
    assert taught._document_definitions  # still undecided for everyone else
    assert definition_choice(taught, counted(), "활성 거래처 몇 곳이야?") is None


def test_not_asked_without_the_word_or_the_metric_or_once_decided():
    data = with_held(known(), held())
    assert definition_choice(data, counted(), "거래처 몇 곳이야?") is None
    # The spec reads neither the metric nor its table: the word decided nothing.
    assert definition_choice(data, counted(AMOUNT.id), "활성 거래처 구매 금액") is None
    # Decided (adopted or rejected): no longer held, so not asked.
    assert definition_choice(known(), counted(), "활성 거래처 몇 곳이야?") is None


def test_the_held_definitions_ride_with_the_snapshot_a_question_reads():
    from core.query.firewall import EVERYTHING, visible

    data = with_held(known(), held())
    assert visible(data, EVERYTHING)._document_definitions == [held()]
    assert data.model_copy(update={"version": 2})._document_definitions == [held()]
    assert "document_definitions" not in data.model_dump_json()


def test_through_the_answer_the_question_is_asked_back_before_any_sql():
    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    ran: list[str] = []

    def asked(data: KnowledgeSnapshot, question: str):
        return answer(
            question, data, client=FakeModel(counted().model_dump(mode="json")), model_id="m",
            run_sql=lambda sql, *a: ran.append(sql) or QueryResult(["m0"], [["100"]], 0),
            today=date(2026, 10, 21),
        )  # fmt: skip

    back = asked(with_held(known(), held()), "활성 거래처 몇 곳이야?")
    assert back.status == "needs_clarification" and back.sql == "" and ran == []
    assert [o.label.split(" (")[0] for o in back.clarification.options] == [
        "문서의 정의",
        "활성 거래처 수",
    ]
    # Without a held definition the data's answers, as before.
    assert asked(known(), "활성 거래처 몇 곳이야?").status == "answered"
