"""A person whose scope keeps tables or columns from them reads the documents' definitions
of the documents they were granted, of what their view holds, and no other
(question_runner.snapshot, core/knowledge/document_definitions.scoped). Before, a scoped
person read none: no definition, label or route of the documents at all. A definition
reading a table or column kept from them, through any part of it (its table, a condition, a
related row, a code label, a route's rows, column or relation, a listed metric), is left
out whole, and a term adopted from one leaves their view too: its words name what it reads.
A definition of a document they were not granted is left out the same, though they may read
every table it is about: the two permissions say nothing of one another. Synthetic tables
and wording."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from application.projects.source_store import InMemorySourceRepository
from application.questions.conversation_state import with_documents
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository
from core.knowledge.document_definitions import DocumentDefinition, within_view
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)
from core.query.firewall import EVERYTHING, DataScope

NOW = datetime(2026, 12, 2, tzinfo=UTC)
PAYMENT, MEMBER, STORE = "club.payment", "club.member", "club.store"
TO_MEMBER = "club.payment->club.member"
TO_STORE = "club.payment->club.store"
# The person's scope: the payments and stores, not the members; nor the card's grade. They
# were granted the document the definitions are said in.
SCOPE = DataScope(
    tables=frozenset({PAYMENT, STORE}),
    denied_columns=frozenset({f"{PAYMENT}.card_grade"}),
    documents=frozenset({"document:guide"}),
)


def table(id_, *columns):
    database, name = id_.split(".")
    return TableKnowledge(
        id=id_, database=database, name=name, source_id="s",
        columns=[ColumnKnowledge(name=c, type="string") for c in columns],
    )  # fmt: skip


def join(id_, child, parent, column):
    return JoinKnowledge(
        id=id_, child_table=child, parent_table=parent, pairs=[(column, column)],
        cardinality="N:1", inner_safe=True,
    )  # fmt: skip


PAID = MetricKnowledge(
    id=f"{PAYMENT}.paid", name="paid", label="결제 금액", table=PAYMENT, aggregation="sum",
    target_column="amount", time_column=None,
)  # fmt: skip
MEMBERS = MetricKnowledge(
    id=f"{MEMBER}.members", name="members", label="회원 수", table=MEMBER,
    aggregation="count", target_column=None, time_column=None,
)  # fmt: skip


def knowledge() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            table(PAYMENT, "payment_id", "amount", "status", "card_grade", "member_id", "store_id"),
            table(MEMBER, "member_id", "tier"),
            table(STORE, "store_id", "region"),
        ],
        joins=[
            join(TO_MEMBER, PAYMENT, MEMBER, "member_id"),
            join(TO_STORE, PAYMENT, STORE, "store_id"),
        ],
        code_domains=[],
        concepts=[],
        metrics=[PAID, MEMBERS],
    )


def defined(word, **structure) -> DocumentDefinition:
    return DocumentDefinition(
        word=word,
        meaning=f"{word}의 문서 정의",
        document_id="guide",
        document_name="결제 안내",
        usable=True,
        structure={"mapped": True, **structure},
    )


def condition(table_, column, value):
    return {"table": table_, "column": column, "op": "=", "value": value}


def label(table_, column, value, said):
    return {"table": table_, "column": column, "value": value, "label": said}


OPEN = defined(
    "완료 결제", table=PAYMENT, aggregation="sum", column="amount",
    conditions=[condition(PAYMENT, "status", "paid")],
)  # fmt: skip
STATUS = defined("결제 상태", code_labels=[label(PAYMENT, "status", "paid", "완료")])
REGION = defined(
    "지점 지역", reads=[
        {"rows": PAYMENT, "table": STORE, "column": "region", "name": "결제 지역",
         "via": [TO_STORE], "concept": "store"},
    ],
)  # fmt: skip
# Each reads something the scope keeps from the person, through one part.
OUT = {
    "denied column, a condition": defined(
        "VIP 결제", table=PAYMENT, aggregation="sum", column="amount",
        conditions=[condition(PAYMENT, "card_grade", "VIP")],
    ),
    "denied column, counted": defined(
        "카드 등급 합", table=PAYMENT, aggregation="count_distinct", column="card_grade"
    ),
    "table out of scope, counted": defined("회원", table=MEMBER, aggregation="count"),
    "table out of scope, related rows": defined(
        "활성 결제", table=PAYMENT, aggregation="sum", column="amount",
        related_rows=[{"table": MEMBER, "conditions": [condition(MEMBER, "tier", "gold")]}],
    ),
    "denied column, a comparison": defined(
        "등급 비교", table=PAYMENT, aggregation="count",
        comparisons=[{"table": PAYMENT, "column": "amount", "op": ">", "factor": 1.0,
                      "other": "card_grade"}],
    ),
    "denied column, a code label": defined(
        "카드 등급", code_labels=[label(PAYMENT, "card_grade", "V", "VIP카드")]
    ),
    "table out of scope, a code label": defined(
        "회원 등급", code_labels=[label(MEMBER, "tier", "g", "골드회원")]
    ),
    "table out of scope, a route": defined(
        "회원 지역", reads=[
            {"rows": PAYMENT, "table": MEMBER, "column": "tier", "name": "결제 회원",
             "via": [TO_MEMBER], "concept": "member"},
        ],
    ),
}  # fmt: skip
LISTING = DocumentDefinition(
    word="핵심 지표",
    meaning="핵심 지표는 결제 금액과 회원 수",
    document_id="guide",
    usable=True,
    members=[{"word": "결제 금액", "metric": PAID.id}, {"word": "회원 수", "metric": MEMBERS.id}],
)
HELD = [OPEN, STATUS, REGION, LISTING, *OUT.values()]


def adopted(word: str, definition: DocumentDefinition) -> TermKnowledge:
    return TermKnowledge(
        term=word, meaning=f"채택, {definition.meaning}", source="document:guide",
        added_by="bob", added_at=NOW, document_definition=definition.model_dump(mode="json"),
    )  # fmt: skip


@pytest.fixture
def runner() -> QuestionRunner:
    data = knowledge().model_copy(
        update={
            "terms": [
                adopted("완료 결제 금액", OPEN),
                adopted("VIP 카드 등급", OUT["denied column, a code label"]),
            ]
        }
    )
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, versions, data, origin="t", applied="automatic", replaces=None)
    return QuestionRunner(
        InMemoryQuestionRepository(),
        versions,
        artifacts,
        InMemorySourceRepository(),
        "unused",
        model_client=unused,
        query_factory=unused,
        definitions=lambda _project: HELD,
    )


def unused(*_args, **_kwargs):
    pytest.fail("reading the knowledge asks no model and runs no query")


def words(snapshot: KnowledgeSnapshot) -> set[str]:
    return {d.word for d in snapshot._document_definitions}


def test_a_scoped_person_reads_the_definitions_of_what_they_may_read(runner):
    view = runner.snapshot("p", scope=SCOPE)
    assert words(view) == {"완료 결제", "결제 상태", "지점 지역", "완료 결제 금액"}
    # The whole data's reader reads every one, as before.
    whole = runner.snapshot("p", scope=EVERYTHING)
    assert words(whole) >= {d.word for d in HELD}


@pytest.mark.parametrize("why", sorted(OUT))
def test_a_definition_reading_anything_out_of_the_view_is_left_out(runner, why):
    view = runner.snapshot("p", scope=SCOPE)
    assert not within_view(view, OUT[why])
    assert OUT[why].word not in words(view)


def test_a_listing_naming_a_metric_out_of_the_view_is_left_out(runner):
    view = runner.snapshot("p", scope=SCOPE)
    assert not within_view(view, LISTING) and "핵심 지표" not in words(view)
    assert within_view(runner.snapshot("p", scope=EVERYTHING), LISTING)


def test_no_label_of_a_hidden_column_or_table_is_shown(runner):
    view = with_documents(runner.snapshot("p", scope=SCOPE), "VIP카드 골드회원 결제 상태")
    shown = {
        label.display or label.meaning
        for t in view.tables
        for c in t.columns
        for label in c.value_labels.values()
    }
    assert shown == {"완료"}
    assert "card_grade" not in {c.name for t in view.tables for c in t.columns}


def test_a_term_adopted_from_a_definition_out_of_the_view_leaves_it(runner):
    view = runner.snapshot("p", scope=SCOPE)
    assert {t.term for t in view.terms} == {"완료 결제 금액"}
    whole = runner.snapshot("p", scope=EVERYTHING)
    assert {t.term for t in whole.terms} == {"완료 결제 금액", "VIP 카드 등급"}


# Kept unread: their document was analysed before any table's knowledge was published.
UNREAD = [
    DocumentDefinition(
        word="순결제액", meaning="net equals amount minus discount", document_id="guide"
    ),
    DocumentDefinition(
        word="등급 결제액", meaning="graded equals amount times card_grade", document_id="guide"
    ),
]


def reading(held: list[DocumentDefinition]) -> QuestionRunner:
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    return QuestionRunner(
        InMemoryQuestionRepository(),
        versions,
        artifacts,
        InMemorySourceRepository(),
        "unused",
        model_client=unused,
        query_factory=unused,
        definitions=lambda _project: held,
    )


def test_a_definition_its_document_read_before_the_tables_is_read_on_the_whole_knowledge():
    """Read on the whole knowledge, the columns its formula names (as had the tables come
    first), then held to a person's view as every other: one whose formula names a column
    kept from them is not theirs, though it names one they may read beside it."""
    runner = reading(UNREAD)
    whole = {d.word: d for d in runner.snapshot("p", scope=EVERYTHING)._document_definitions}
    assert whole["순결제액"].read_as_words
    assert whole["순결제액"].named == [(PAYMENT, "amount")]
    assert whole["등급 결제액"].named == [(PAYMENT, "amount"), (PAYMENT, "card_grade")]
    assert words(runner.snapshot("p", scope=SCOPE)) == {"순결제액"}


def test_a_definition_kept_with_anothers_formula_is_held_to_a_view_by_its_own():
    """Kept with the formula of another score of the same short name, and the column that
    one names: read with the formula its document quotes, it is theirs who may read what
    that names, and not theirs where that is what is kept from them."""

    def score(own: str, others: str) -> DocumentDefinition:
        return DocumentDefinition(
            word=f"{own} 점수", meaning=f"점수(CAS)는 {own}에 3을 곱한 값", document_id="guide",
            formula=f"CAS = {others} * 2", quotes=[f"CAS = {own} * 3"],
            named=[(PAYMENT, own), (PAYMENT, others)], read_as_words=True,
        )  # fmt: skip

    runner = reading([score("amount", "card_grade"), score("card_grade", "amount")])
    whole = {d.word: d for d in runner.snapshot("p", scope=EVERYTHING)._document_definitions}
    assert whole["amount 점수"].formula == "CAS = amount * 3"
    assert whole["amount 점수"].named == [(PAYMENT, "amount")]
    assert words(runner.snapshot("p", scope=SCOPE)) == {"amount 점수"}


def test_what_tells_an_answer_is_in_a_documents_words_reads_a_version_once_and_fails_closed():
    """QuestionRunner.relations: what a stored answer is held to its reader by."""
    reads = {"evidence": 0}
    held = [OPEN]
    given = reading(held)
    real = given.artifacts.get_json

    def counted(key: str) -> str:
        reads["evidence"] += key.endswith("evidence.json")
        return real(key)

    given.artifacts.get_json = counted
    nobody = replace(SCOPE, documents=frozenset())
    told = given.relations("p")
    assert [told.spoken(1, nobody) for _ in range(3)] == [True] * 3
    assert reads["evidence"] == 1
    # The knowledge says nothing of a document; the definition held beside it is of one
    # they may read, or of none.
    assert not given.relations("p").spoken(1, SCOPE)
    held.clear()
    assert not given.relations("p").spoken(1, nobody)
    # A version gone, evidence that cannot be read, a runner given no definitions to read.
    assert given.relations("p").spoken(7, nobody)
    given.artifacts.put_json("projects/p/knowledge/v0001/evidence.json", "{")
    assert given.relations("p").spoken(1, nobody)
    assert replace(reading([]), definitions=None).relations("p").spoken(1, nobody)
