"""The documents' definitions an answer was read with (core.query.definitions_read): those
of the words its question says, by its word or a metric it is held against, those labelling
or routing the tables its SQL reads, and those their own words say; each by its key and the
digest of what it says, where and how it is said apart."""

import sys
from datetime import date
from pathlib import Path

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import (
    DocumentDefinition,
    concept_names,
    said_at,
)
from core.knowledge.model import Concept, ConceptBinding, MetricKnowledge
from core.query.answer import answer
from core.query.definitions_read import (
    changes,
    definition_digest,
    definition_key,
    held_digest,
    read_with,
)
from core.query.engines import ReplayEngine
from core.query.spec import Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

ORDERS = table(
    "dw.orders",
    [
        column("order_id", "string", "identifier"),
        column("store_id", "string", "identifier"),
        column("status", "string", "code"),
        column("amt", "double", "measure"),
    ],
)
STAFF = table(
    "dw.staff",
    [column("staff_id", "string", "identifier"), column("store_id", "string", "identifier")],
    role="dimension",
)
STORES = table("dw.stores", [column("store_id", "string", "identifier")], role="dimension")
STORE = Concept(
    name="store",
    label="매장",
    synonyms=["지점"],
    bindings=[ConceptBinding(table=t, columns=["store_id"]) for t in ("dw.orders", "dw.stores")],
)
ACTIVE = MetricKnowledge(
    id="m.active",
    name="active_buyers",
    label="활성 구매자 수",
    table="dw.orders",
    aggregation="count_distinct",
    target_column="order_id",
    time_column=None,
)
KNOWN = snapshot(
    [ORDERS, STAFF, STORES],
    joins=[join("dw.orders", "dw.stores", ("store_id", "store_id"))],
    metrics=[ACTIVE],
).model_copy(update={"concepts": [STORE]})
ON_ORDERS = 'SELECT sum(amt) FROM "dw"."orders"'
ON_STAFF = 'SELECT count(*) FROM "dw"."staff"'


def defined(word: str, meaning: str = "", candidate: str = "", **extra) -> DocumentDefinition:
    return DocumentDefinition(
        word=word,
        meaning=meaning or f"{word}의 뜻",
        document_id="doc-1",
        candidate_id=candidate or f"c-{word}",
        **extra,
    )


def read(definitions: list[DocumentDefinition], question: str, sql: str = ON_ORDERS) -> set[str]:
    return set(read_with(KNOWN, definitions, question, sql))


def test_a_word_its_question_says_is_read_and_one_it_does_not_is_not():
    vip = defined("우수 매장")
    other = defined("휴면 고객")
    assert read([vip, other], "우수 매장의 매출") == {definition_key(vip)}
    # Its concept's other name, spacing either way, a particle after it.
    assert read([vip, other], "우수지점은 어디") == {definition_key(vip)}
    # Inside another word it is not said.
    assert read([vip], "비우수 매장들") == set()
    # Every form a text says it by: "Confirmation Confidence Score (CCS)" by "CCS".
    ccs = defined("Confirmation Confidence Score (CCS)")
    assert read([ccs], "average CCS by store") == {definition_key(ccs)}


def test_a_metric_it_is_held_against_said_by_name_reads_it():
    """The word itself unsaid, the metric its comparison is pending of, named: what
    definition_choice holds beside that metric's answer."""
    held = defined("활성 고객", pending=["m.active"])
    assert read([held], "활성 구매자 수 알려줘") == {definition_key(held)}
    assert read([held.model_copy(update={"pending": []})], "활성 구매자 수 알려줘") == set()


def test_code_labels_on_a_table_its_sql_reads_or_holding_their_concept_alike_read_it():
    label = {"table": "dw.stores", "column": "store_id", "value": "1", "label": "본점"}
    labels = {"mapped": True, "code_labels": [label]}
    named = defined("매장 코드", structure=labels)
    # Its SQL reads the orders, whose store_id holds the stores' concept alike: labelled.
    assert read([named], "합계", ON_ORDERS) == {definition_key(named)}
    # The staff's store_id is bound to no concept: nothing of it is labelled.
    assert read([named], "합계", ON_STAFF) == set()


def test_a_route_rule_of_rows_its_sql_reads_reads_it():
    rule = {
        "mapped": True,
        "reads": [
            {"rows": "dw.orders", "table": "dw.staff", "column": "store_id", "concept": "store"}
        ],
    }
    route = defined("주문의 지점", usable=True, structure=rule)
    assert read([route], "합계", ON_ORDERS) == {definition_key(route)}
    assert read([route], "합계", 'SELECT 1 FROM "dw"."stores"') == set()


def test_what_a_definition_read_says_is_followed_three_deep():
    """A formula built of another word the document defines, that one of another: each is
    read, three deep, as definition_choice reads a formula's."""
    chain = [
        defined("위험 점수", "이탈 지수에 0.5를 곱한 값"),
        defined("이탈 지수", "방문 간격 지표를 정규화한 값"),
        defined("방문 간격 지표", "두 방문 사이 일수의 평균, 결제 주기와 비교"),
        defined("결제 주기", "결제 사이 일수, 정산 기준일 기준"),
        defined("정산 기준일", "매월 말일"),
    ]
    found = read(chain, "위험 점수가 높은 매장")
    assert found == {definition_key(d) for d in chain[:4]}
    # A list's figures and the word it is the rest of are its words too.
    listing = defined("핵심 지표", members=[{"word": "환불률", "definition": "환불 비율"}])
    rest = defined("일반 고객", complement_of="우수 고객")
    parts = [defined("환불 비율"), defined("우수 고객")]
    assert read([listing, rest, *parts], "핵심 지표와 일반 고객") == {
        definition_key(d) for d in [listing, rest, *parts]
    }


def test_where_and_how_a_definition_is_said_is_no_change_of_what_it_says():
    held = defined("우수 매장", "매출 상위 10%", citations=["document:doc-1#analysis-1/segment-2"])
    again = held.model_copy(
        update={
            "citations": ["document:doc-1#analysis-4/segment-9"],
            "quotes": ["우수 매장은 매출 상위 10%"],
            "document_name": "매장 정의서 v2",
            "reasons": {"m.active": "다른 기준"},
            "case_id": "case-2",
        }
    )
    assert definition_digest(again) == definition_digest(held)
    # Which reading is a document's newest is told by its citation: every one held reads anew.
    assert held_digest([again]) != held_digest([held])
    assert held_digest([held, again]) == held_digest([again, held])
    for changed in (
        {"meaning": "매출 상위 20%"},
        {"structure": {"mapped": True, "table": "dw.orders"}},
        {"usable": True},
        {"formula": "rank <= 0.1"},
    ):
        assert definition_digest(held.model_copy(update=changed)) != definition_digest(held)
    # Before it is registered its key is its word's digest, never the word: what it says
    # rewritten, the same key changed.
    unregistered = held.model_copy(update={"candidate_id": ""})
    assert "우수" not in definition_key(unregistered)
    rewritten = unregistered.model_copy(update={"meaning": "매출 상위 20%"})
    assert definition_key(rewritten) == definition_key(unregistered)


def test_two_readings_differ_by_what_changed_went_or_came():
    then = {"a": "1", "b": "2", "c": "3"}
    assert changes(then, dict(then)) == ("", [])
    assert changes(then, {"a": "1", "b": "9", "d": "4"}) == ("definition_changed", ["b", "c", "d"])
    assert changes(then, {"a": "1", "b": "2"}) == ("definition_deleted", ["c"])
    assert changes(then, {**then, "d": "4"}) == ("definition_added", ["d"])


def test_said_at_with_the_concept_names_read_once_says_what_it_says_alone():
    names = concept_names(KNOWN)
    for word, text in [
        ("우수 매장", "우수지점은"),
        ("우수 매장", "비우수 매장"),
        ("매장 수", "매장별 매출"),
        ("CCS", "the ccs of"),
    ]:
        assert said_at(KNOWN, word, text, names=names) == said_at(KNOWN, word, text)


def test_an_answer_keeps_the_definitions_its_question_and_sql_were_read_with():
    """answer(), whichever path answered: what a confirmed case of it is held to. One that
    did not answer keeps none."""
    said = defined("상태")
    unsaid = defined("환불 사유")
    known = KNOWN.model_copy()
    known._document_definitions = [said, unsaid]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")],
        dimensions=[Dimension(table="dw.orders", column="status", label="상태")],
    )
    result = QueryResult(columns=["상태", "금액"], rows=[["PAID", "10"]], scanned_bytes=0)
    found = answer(
        "상태별 금액",
        known,
        client=None,
        model_id="m",
        run_sql=lambda *_, **__: result,
        today=date(2026, 9, 27),
        engine=ReplayEngine(spec),
        later=[],
    )
    assert found.status == "answered" and found.sql
    assert found.document_definitions == {definition_key(said): definition_digest(said)}
    # Never served.
    assert "document_definitions" not in found.model_dump()
    refused = answer(
        "상태별 금액",
        known,
        client=None,
        model_id="m",
        run_sql=lambda *_, **__: result,
        today=date(2026, 9, 27),
        engine=ReplayEngine(QuerySpec(answerable=False, reason="없는 수치")),
        later=[],
    )
    assert refused.status != "answered" and refused.document_definitions is None
