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
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.change_store import ChangeSet, InMemoryChangeRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from application.projects.source_store import InMemorySourceRepository
from application.questions.conversation_state import with_documents
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository
from application.questions.verified_examples import PickedCases
from core.analysis.json_text import JsonField
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    within_view,
)
from core.knowledge.edit import TermAdd
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TextForm,
)
from core.query.document_held import document_id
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


def computed_by(word: str, of: list[str], value: str = "8462") -> DocumentDefinition:
    """The guide's figure of the payments, its calculation leaving out a value that `of` said."""
    held = {
        "id": document_id("guide", word), "term": word, "kind": "measures", "table": PAYMENT,
        "words": "-", "whole": True,
        "measures": [{"table": PAYMENT, "aggregation": "sum", "column": "amount", "label": word,
                      "filters": [{**condition(PAYMENT, "status", value), "op": "!="}]}],
    }  # fmt: skip
    return defined(word, table=PAYMENT, aggregation="sum", column="amount").model_copy(
        update={
            "kind": "metric",
            "calculation": ReadCalculation(
                held=held,
                rules_of=dict.fromkeys(["guide", *of], 1),
                taken_from=of,
            ),
        }
    )


@pytest.mark.parametrize("of", [["memo"], []])
def test_how_an_adopted_definition_is_computed_is_given_a_question_alone(of):
    """A person kept to part of the data reads a term adopted from the guide. By what another
    document said of it their question is computed where they may read that one too; the
    knowledge chat, whose runner reads no definitions, and every page of the knowledge are told
    none of it, of whichever document it is, nor of a term of theirs that waits for review."""
    term = adopted("결제 합계", computed_by("결제 합계", of))
    waiting = adopted("결제 총액", computed_by("결제 총액", of))
    data = knowledge().model_copy(update={"terms": [term]})
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, versions, data, origin="t", applied="automatic", replaces=None)
    changes = InMemoryChangeRepository()
    changes.put(
        ChangeSet(
            id="c", project_id="p", title="t", changes=[TermAdd(term=waiting)], author="bob",
            created_at=NOW, status="pending", base_version=1,
        )
    )  # fmt: skip
    both = replace(SCOPE, documents=SCOPE.documents | {"document:memo"})

    def told(scope: DataScope, definitions: Any) -> dict[str, bool]:
        """Each term, and whether how it is computed is with it."""
        snapshot = QuestionRunner(
            InMemoryQuestionRepository(),
            versions,
            artifacts,
            InMemorySourceRepository(),
            "unused",
            model_client=unused,
            query_factory=unused,
            changes=changes,
            scopes=lambda _project, _user: scope,
            definitions=definitions,
        ).snapshot("p", "bob")
        assert ("8462" in snapshot.model_dump_json()) == any(
            (t.document_definition or {}).get("calculation") for t in snapshot.terms
        )
        return {t.term: "calculation" in (t.document_definition or {}) for t in snapshot.terms}

    every = {term.term: True, waiting.term: True}
    none = dict.fromkeys(every, False)
    for scope in (SCOPE, both):
        assert told(scope, None) == none
        assert told(scope, lambda _project: []) == (none if of and scope is SCOPE else every)
    # Who reads all of the data reads every document.
    assert told(EVERYTHING, None) == told(EVERYTHING, lambda _project: []) == every


def test_a_confirmed_case_is_read_with_what_its_asker_s_question_was(monkeypatch, runner):
    """How an adopted definition is computed among it: without, every case of a person kept to
    part of the data was read otherwise than its question had been, and shown to nobody."""
    seen: list[Any] = []

    class Cases:
        def __init__(self, *_of: Any) -> None: ...

        def picked(self, _project: str, _text: str, _asker: Any, now: Any, *_: Any, **__: Any):
            seen.append(now())
            return PickedCases()

    monkeypatch.setattr("application.questions.question_runner.VerifiedExamples", Cases)
    runner.knowledge_search = SimpleNamespace(index_records=None, embed=None)
    runner.cases("p", "결제 합계", knowledge(), SCOPE, None, object())
    [now] = seen
    term = adopted("결제 합계", computed_by("결제 합계", []))
    whole = knowledge().model_copy(update={"terms": [term]})
    assert now.view(whole, SCOPE).terms == [term]


def test_what_a_document_says_beside_a_synonym_is_theirs_who_may_read_the_document():
    """The word is a metric's synonym the analysis wrote, and the document says another thing of
    it. Who may read the document is given what it says; who may not is told of neither."""
    word = "완료 결제"
    paid = PAID.model_copy(update={"synonyms": [word]})
    data = knowledge().model_copy(update={"metrics": [paid, MEMBERS]})
    beside_it = OPEN.model_copy(update={"usable": False, "metrics": [paid.id]})
    no_guide = replace(SCOPE, documents=frozenset())

    def given(data: KnowledgeSnapshot, scope: DataScope) -> list[tuple[str, str]]:
        artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
        publish_version(artifacts, versions, data, origin="t", applied="automatic", replaces=None)
        runner = QuestionRunner(
            InMemoryQuestionRepository(), versions, artifacts, InMemorySourceRepository(),
            "unused", model_client=unused, query_factory=unused,
            definitions=lambda _project: [beside_it],
        )  # fmt: skip
        view = with_documents(runner.snapshot("p", scope=scope), f"{word}?")
        return [(t.term, t.source) for t in view.terms]

    assert given(data, EVERYTHING) == given(data, SCOPE) == [(word, "document:guide")]
    assert given(data, no_guide) == []
    # A person has touched the metric: no question of anyone's is, and a view holding no record
    # of the change says so too.
    edits = [{"kind": "metric.update", "metric": paid.id, "synonyms": [word]}]
    touched = data.model_copy(update={"edits": edits})
    assert given(touched, EVERYTHING) == given(touched, SCOPE) == given(touched, no_guide) == []


# Kept unread: their document was analysed before any table's knowledge was published.
UNREAD = [
    DocumentDefinition(
        word="순결제액", meaning="net equals amount minus discount", document_id="guide"
    ),
    DocumentDefinition(
        word="등급 결제액", meaning="graded equals amount times card_grade", document_id="guide"
    ),
]


def reading(
    held: list[DocumentDefinition], whole: KnowledgeSnapshot | None = None
) -> QuestionRunner:
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, whole or knowledge(), origin="t", applied="automatic", replaces=None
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


def beside(word: str, said: str, what: str = "usual") -> DocumentDefinition:
    """One read whole to what they may read, with the words of its document that are no part
    of what it counts."""
    kept = {"table": PAYMENT, "aggregation": "count"}
    left = [{"words": said, "what": what}]
    of = [condition(PAYMENT, "status", "held")]
    return defined(word, **kept, conditions=of, left_out=left)


def saying(word: str, **said) -> DocumentDefinition:
    """OPEN, its document saying more of it."""
    return OPEN.model_copy(update={"word": word, **said})


NAMING = [
    beside("보류 결제", "대개 card_grade가 낮은 회원의 것이다"),
    beside("held payment", "mostly of a low card_grade", "remark"),
    beside("保留決済", "多くはcard_gradeが低い会員のもの"),
    saying("뜻", meaning="상태가 paid인 결제. CARD_GRADE와는 상관없다"),
    saying("식", formula="식 = sum(amount) * card_grade"),
    saying("card_grade 결제"),
]


@pytest.mark.parametrize("held", NAMING, ids=lambda d: d.word)
def test_one_whose_words_name_a_column_kept_from_them_is_left_out_whatever_it_was_read_to(held):
    """2026-12-25: a definition read to a structure was asked of its structure alone, and
    "usually with a fee_amt above 500" stood beside it."""
    assert words(reading([held]).snapshot("p", scope=SCOPE)) == set()
    assert words(reading([held]).snapshot("p", scope=EVERYTHING)) == {held.word}
    # A name of theirs too, by another table, says nothing of the one kept from them.
    both = knowledge()
    both.tables[2].columns.append(ColumnKnowledge(name="Card_Grade", type="string"))
    assert words(reading([held], both).snapshot("p", scope=SCOPE)) == {held.word}
    # The words of one a person adopted are held to a view as they are.
    taken = knowledge().model_copy(update={"terms": [adopted("그 말", held)]})
    assert reading([], taken).snapshot("p", scope=SCOPE).terms == []


def translated(word: str, said: str) -> DocumentDefinition:
    form = TextForm(label=said, description=said, origin="generated", basis="b")
    return saying(word, i18n={"en": form})


@pytest.mark.parametrize(
    "theirs, held",
    [
        # A word of a sentence, and a column of the members' alone.
        (True, saying("등급 말", meaning="상태가 paid인 결제. 한 단계(tier)씩 센다")),
        (True, saying("TIER 결제", meaning="Paid, whatever the Tier. A tier is 5%")),
        (True, translated("번역", "Paid, of any card_grade")),
        # No word of a sentence: by the catalog's spelling, by the text's, with its table.
        (False, saying("포인트 말", meaning="상태가 paid인 결제. POINTSUM은 보지 않는다")),
        (False, saying("합 말", meaning="상태가 paid인 결제. netTotal은 보지 않는다")),
        (False, saying("표와 함께", meaning="Paid, whatever club.member.tier says")),
        # The payments' own column is what a word said of them is, whatever word it is.
        (False, saying("비고 말", meaning="상태가 paid인 결제. note는 보지 않는다")),
        # What no structure says: the words beside it or its calculation, a formula's names,
        # words alone, and those of a definition read in part.
        (False, beside("곁말", "mostly of a low tier")),
        (False, saying("계산 곁말", calculation=ReadCalculation(
            held={"kind": "measures", "table": PAYMENT}, left_out=["of a tier above 5"]))),
        (False, saying("일부만", meaning="상태가 paid인 결제 가운데 tier가 낮은 것",
                       structure=OPEN.structure | {"mapped": False, "unmapped": ["낮은 것"]})),
        (False, saying("식", formula="식 = amount * tier")),
        (False, saying("말뿐", structure=None, read_as_words=True, named=[(PAYMENT, "amount")],
                       meaning="amount를 tier로 나눈 것")),
    ],
    ids=lambda x: getattr(x, "word", None),
)  # fmt: skip
def test_a_word_of_a_sentence_is_no_column_of_a_table_its_structure_does_not_read(theirs, held):
    """2026-12-25: "불합격 수량(Rejected Quantity)이 발주 수량의 5%를 넘는", read whole to the
    order lines, left a buyer whose view held no stock: `quantity` is the stock's."""
    whole = knowledge()
    whole.tables[0].columns.append(ColumnKnowledge(name="note", type="string"))
    whole.tables[1].columns += [
        ColumnKnowledge(name=name, type="string") for name in ("PointSum", "nettotal")
    ]
    scope = replace(SCOPE, denied_columns=SCOPE.denied_columns | {f"{PAYMENT}.note"})
    assert words(reading([held], whole).snapshot("p", scope=scope)) == (
        {held.word} if theirs else set()
    )
    assert words(reading([held], whole).snapshot("p", scope=EVERYTHING)) == {held.word}


def test_a_view_that_does_not_say_what_it_leaves_out_holds_no_definition(runner):
    view = runner.snapshot("p", scope=SCOPE)
    assert within_view(view, OPEN)
    view._columns_kept = None
    assert not within_view(view, OPEN)
    # The whole knowledge leaves nothing out.
    assert within_view(knowledge(), OPEN)


def test_a_field_of_a_column_kept_from_them_is_named_where_a_formula_is_written_of_it():
    """A field's key is as often a word of any sentence: "the total of the day", "Status". It
    is one too in the words beside a structure."""
    fields = [JsonField(path=[key], kind="number", seen=1) for key in ("total", "pts")]
    whole = knowledge()
    whole.tables[0].columns.append(ColumnKnowledge(name="card", type="string", json_fields=fields))
    scope = replace(SCOPE, denied_columns=frozenset({f"{PAYMENT}.card"}))
    held = [
        saying(
            "평균", meaning="The total of the day, whatever the pts", formula="평균 = amount / 2"
        ),
        saying("점수", formula="점수 = amount * pts"),
        saying("합", formula="합 = 0.5 * (amount + total)"),
        saying("카드", meaning="As the card says"),
        beside("보류", "usually with pts above 500"),
    ]
    assert words(reading(held, whole).snapshot("p", scope=scope)) == {"평균"}
    assert len(words(reading(held, whole).snapshot("p", scope=EVERYTHING))) == 5


def counting(word: str, column: str, **more) -> DocumentDefinition:
    """One given in its document's words, read in part to a count of a column's values."""
    part = {"mapped": False, "table": PAYMENT, "aggregation": "count_distinct", "column": column}
    return DocumentDefinition(
        word=word, meaning=f"{word}: status가 paid인 것", document_id="guide", partial=part,
        read_as_words=True, named=[(PAYMENT, "status")], **more,
    )  # fmt: skip


def keyed() -> KnowledgeSnapshot:
    whole = knowledge()
    whole.tables[0].key_columns = ["payment_id"]
    whole.tables[0].columns[4].role = "identifier"  # member_id
    return whole


@pytest.mark.parametrize("key", ["payment_id", "member_id"])
def test_a_key_the_rows_are_only_counted_by_keeps_no_words_from_them(key):
    """Its words say who is a prime customer, and nothing of the reference one is told by."""
    scope = replace(SCOPE, denied_columns=frozenset({f"{PAYMENT}.{key}"}))
    whole = [
        counting("그 결제", key),
        # A structure is read as it is: by a column they cannot read, it is none of theirs.
        defined("그 구조", table=PAYMENT, aggregation="count_distinct", column=key),
        counting("이름", key).model_copy(update={"meaning": f"status가 paid인 {key}의 수"}),
    ]
    assert words(reading(whole, keyed()).snapshot("p", scope=scope)) == {"그 결제"}
    # Another column's values are what the words speak of, counted or not.
    grades = [counting("등급 수", "card_grade"), counting("금액 수", "amount")]
    assert words(reading(grades, keyed()).snapshot("p", scope=SCOPE)) == {"금액 수"}


def calculated(word: str, *measures: dict, **held) -> DocumentDefinition:
    """One given in its document's words, whose calculation was read."""
    kind = {"kind": "measures", "measures": [*measures]} if measures else {}
    read = ReadCalculation(held={"table": PAYMENT, **kind, **held})
    return saying(word, structure=None, read_as_words=True, calculation=read,
                  named=[(PAYMENT, "amount")], meaning="amount를 세는 법")  # fmt: skip


def test_what_a_calculation_reads_is_theirs_or_the_definition_is_not():
    def total(column: str, **more) -> dict:
        return {"aggregation": "sum", "table": PAYMENT, "column": column, **more}

    def ref(table_: str, column: str) -> dict:
        return {"column": {"table": table_, "column": column}}

    def classes(*each: tuple[str, dict | None]) -> dict:
        """Its rows by name, and those of none of these: what it is called by reads nothing."""
        rows = [{"label": name, "when": when} for name, when in each if when]
        rest = next((name for name, when in each if when is None), None)
        return {"kind": "classes", "labels": {"branches": rows, "otherwise": rest}}

    def over(column: str, value: str) -> dict:
        return {"table": PAYMENT, "column": column, "op": ">", "value": value}

    def took(start: dict, end: dict) -> dict:
        """How long it is from one moment of its row to another."""
        return {"elapsed": {"start": start, "end": end, "unit": "hour"}}

    def either(*moments: dict) -> dict:
        return {"first_of": [ref(PAYMENT, "status"), {"latest_of": list(moments)}]}

    grade = condition(PAYMENT, "card_grade", "VIP")
    kept = [
        calculated("합", total("amount")),
        calculated("걸린 시간", kind="figure", figure=took(
            ref(PAYMENT, "amount"), either(ref(PAYMENT, "status"), ref(STORE, "region")))),
        calculated("몫", kind="figure", figure={"op": "/", "left": ref(PAYMENT, "amount"),
                                                "right": ref(STORE, "region")}),
        calculated("건수", {"aggregation": "count_distinct", "table": PAYMENT,
                            "column": "payment_id"}),
        calculated("금액대", **classes(("큰", over("amount", "100")), ("작은", None))),
    ]  # fmt: skip
    left = [
        calculated("등급대", **classes(("좋은", grade), ("나머지", None))),
        calculated("섞인 구간", **classes(("큰", over("amount", "100")), ("좋은", grade))),
        calculated("등급 합", total("card_grade")),
        calculated("VIP 합", total("amount", filters=[{"all": [grade]}])),
        calculated("등급 곱", kind="figure", figure={"op": "*", "left": ref(PAYMENT, "amount"),
                                                    "right": ref(PAYMENT, "card_grade")}),
        calculated("회원 곱", kind="figure", figure=ref(MEMBER, "tier")),
        calculated("회원 수", {"aggregation": "count", "table": MEMBER}),
        calculated("등급까지", kind="figure", figure=took(
            ref(PAYMENT, "amount"), ref(PAYMENT, "card_grade"))),
        calculated("늦은 결제", kind="condition", condition={"compared": {
            "expression": took(ref(PAYMENT, "amount"), either(
                ref(PAYMENT, "status"), ref(MEMBER, "tier"))), "op": "<=", "value": 24}}),
        calculated("마지막", total("amount", aggregation="last", by="card_grade")),
        calculated("견줌", kind="condition", condition={"columns": {
            **ref(PAYMENT, "amount"), "op": ">",
            "other": {"table": PAYMENT, "column": "card_grade"}}}),
        calculated("등급 수", {"aggregation": "count_distinct", "table": PAYMENT,
                               "column": "card_grade"}),
    ]  # fmt: skip
    denied = frozenset({f"{PAYMENT}.card_grade", f"{PAYMENT}.payment_id"})
    view = reading([*kept, *left], keyed()).snapshot(
        "p", scope=replace(SCOPE, denied_columns=denied)
    )
    assert words(view) == {d.word for d in kept}


def test_a_part_of_a_date_is_theirs_who_may_read_the_date_and_nobody_else_s():
    """The hour, the weekday or the month of a date is what the date says: one kept from the date
    is not given a definition that tells its rows by any of them."""
    whole = keyed()
    moments = [ColumnKnowledge(name=n, type="timestamp", role="time") for n in ("paid_at", "at")]
    whole.tables[0].columns += moments

    def of(part: str, op: str, value: str) -> dict:
        return {"table": PAYMENT, "column": part, "op": op, "value": value}

    night = {"any_of": [of("paid_at.hour_of_day", ">=", "22"), of("paid_at.hour_of_day", "<", "6")]}
    kept = [
        calculated("밤 결제", kind="condition", condition=night),
        calculated("주말 결제", kind="condition", condition=of("paid_at.day_of_week", ">=", "6")),
        calculated("결제한 날 수", {"aggregation": "count_distinct", "table": PAYMENT,
                                    "column": "paid_at.date"}),
        calculated("월초 금액", {"aggregation": "sum", "table": PAYMENT, "column": "amount",
                                 "filters": [of("paid_at.day_of_month", "<=", "5")]}),
    ]  # fmt: skip
    left = [
        calculated("없는 부분", kind="condition", condition=of("paid_at.shift", "=", "1")),
        calculated("금액의 시", kind="condition", condition=of("amount.hour_of_day", "=", "1")),
        calculated("없는 시각", kind="condition", condition=of("made_at.hour_of_day", "=", "1")),
    ]

    def given(*denied: str) -> set[str]:
        columns = frozenset(f"{PAYMENT}.{name}" for name in ("card_grade", *denied))
        view = reading([*kept, *left], whole).snapshot(
            "p", scope=replace(SCOPE, denied_columns=columns)
        )
        return words(view)

    assert given() == given("at") == {d.word for d in kept}
    assert given("paid_at") == set()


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
