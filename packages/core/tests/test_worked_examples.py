"""Confirmed answers shown to the QuerySpec writer (core.query.worked_examples): the spec
as its writer wrote it, its days as written, the values its own question gave; in the
request alone, only when there are some, and never what the question was given."""

import json
from datetime import UTC, date, datetime

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge, TermKnowledge
from core.query.answer import _spec_unsaid
from core.query.intent import to_spec
from core.query.spec import (
    Condition,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RelativePeriod,
    Top,
    Unlisted,
)
from core.query.worked_examples import (
    UNSHOWN,
    conversation_definitions,
    example,
    parameters,
    payload,
    showing,
    shown,
)

TODAY = date(2026, 12, 10)
WHEN = datetime(2026, 12, 1, tzinfo=UTC)


def snapshot(terms: list[TermKnowledge] | None = None) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=WHEN,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.orders",
                source_id="s",
                database="db",
                name="orders",
                role="event",
                columns=[
                    ColumnKnowledge(name="id", type="bigint", role="identifier"),
                    ColumnKnowledge(name="customer", type="string", role="dimension"),
                    ColumnKnowledge(name="amount", type="double", role="measure"),
                    ColumnKnowledge(name="ordered_at", type="date", role="time"),
                ],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=terms or [],
    )


SALES = Measure(table="db.orders", column="amount", aggregation="sum", label="매출")
# "고객 A의 2026년 10월 매출": a customer named, a month stated.
OF_A = QuerySpec(
    answerable=True,
    measures=[SALES],
    filters=[Condition(table="db.orders", column="customer", op="=", value="A")],
    period=Period(start=date(2026, 10, 1), end=date(2026, 10, 31), quote="2026년 10월"),
    reason="고객 A의 10월 매출",
)


def test_the_spec_shown_is_its_computation_alone_and_its_parameters_its_question_s_values():
    placed = OF_A.model_copy(
        update={
            "filters": [
                *OF_A.filters,
                # A defined concept's rows and a default filter, placed by the code.
                Condition(table="db.orders", column="id", op=">", value="0", defined="vip"),
            ],
            "defaulted": ["주요 고객"],
            "combined": ["db.orders"],
            "top": Top(n=5),
        }
    )
    spec = shown(placed)
    assert not UNSHOWN & spec.keys()
    assert [c["column"] for c in spec["filters"]] == ["customer"]
    assert spec["period"]["quote"] == "2026년 10월"
    assert parameters(placed) == (
        {"at": "filters[0].value", "value": "A"},
        {
            "at": "period",
            "value": {"start": "2026-10-01", "end": "2026-10-31", "quote": "2026년 10월"},
        },
        {"at": "top.n", "value": 5},
    )
    # A metric's own numbers (its formula) are the knowledge's: never a parameter.
    assert all(p["at"] != "measures" for p in parameters(placed))


def test_what_the_code_marks_of_a_table_listing_every_one_is_none_of_what_its_writer_wrote():
    every = Dimension(table="db.shops", column="name", label="매장", fill=True)
    marks = {"blank": True, "unlisted": Unlisted(column="kind", values=["warehouse"])}
    spec = shown(OF_A.model_copy(update={"dimensions": [every.model_copy(update=marks)]}))
    assert spec["dimensions"] == [
        {"table": "db.shops", "column": "name", "label": "매장", "fill": True}
    ]


def test_a_relative_period_is_shown_as_its_kind_never_the_days_it_was_found_to_be():
    last_month = QuerySpec(
        answerable=True,
        measures=[SALES],
        period_relative=RelativePeriod(relative="last_month"),
    )
    spec = shown(last_month)
    assert "period" not in spec and spec["period_relative"] == {"relative": "last_month"}
    assert parameters(last_month) == (
        {"at": "period_relative", "value": {"relative": "last_month"}},
    )


def test_no_example_leaves_the_request_as_it_was_and_one_rides_in_a_block_of_its_own():
    class Model:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def converse(self, **request):
            self.calls.append(request)
            spec = {"answerable": True, "measures": [{"table": "db.orders", "column": "amount",
                    "aggregation": "sum", "label": "매출"}]}  # fmt: skip
            return {
                "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
                "usage": {"inputTokens": 10, "outputTokens": 5},
            }

    plain, empty, shown_one = Model(), Model(), Model()
    to_spec("전체 매출", snapshot(), plain, "test", TODAY)
    with showing(lambda: []):
        to_spec("전체 매출", snapshot(), empty, "test", TODAY)
    # Read when the writer's request is written, never before (a case is picked by a
    # search and a model's reading: a question answered before its writer picks none).
    read: list[int] = []

    def examples() -> list:
        read.append(1)
        return [example("고객 A의 2026년 10월 매출", OF_A)]

    with showing(examples):
        assert read == []
        to_spec("전체 매출", snapshot(), shown_one, "test", TODAY)
        assert read
        assert payload()["worked_examples"]["rule"].startswith("An example shows")
    assert payload() == {}
    assert json.dumps(plain.calls, default=str) == json.dumps(empty.calls, default=str)
    [before], [after] = plain.calls, shown_one.calls
    assert before["system"] == after["system"] and before["toolConfig"] == after["toolConfig"]
    sent = json.loads(after["messages"][-1]["content"][0]["text"])
    [one] = sent["worked_examples"]["examples"]
    assert one["question"] == "고객 A의 2026년 10월 매출" and "reason" not in one["spec"]
    assert {k: v for k, v in sent.items() if k != "worked_examples"} == json.loads(
        before["messages"][-1]["content"][0]["text"]
    )


def test_an_example_s_value_is_none_this_question_gave():
    """With "고객 A의 매출" shown, "전체 매출" written with A's condition is sent back: the
    examples are no evidence of a condition (untold_values reads the question's payload)."""
    copied = QuerySpec(answerable=True, measures=[SALES], filters=OF_A.filters)
    with showing(lambda: [example("고객 A의 매출", copied)]):
        untold, _ = _spec_unsaid(snapshot(), "전체 매출", copied, TODAY, None, None, ())
    assert untold and "A" in untold[0]
    # The question saying it, the same condition is its own.
    untold, _ = _spec_unsaid(snapshot(), "고객 A의 매출", copied, TODAY, None, None, ())
    assert untold == []


def term(word: str, meaning: str, conversation: str) -> TermKnowledge:
    return TermKnowledge(
        term=word,
        meaning=meaning,
        source=f"conversation:{conversation}",
        added_by="alice",
        added_at=WHEN,
    )


def test_two_conversations_defining_a_word_alike_hold_one_definition_otherwise_two():
    one = conversation_definitions(snapshot([term("우수 고객", "구매 3회 이상", "c1")]))
    alike = conversation_definitions(snapshot([term("우수 고객", "구매 3회 이상", "c2")]))
    other = conversation_definitions(snapshot([term("우수 고객", "매출 100만원 이상", "c3")]))
    assert one == alike and one != other and set(one) == {"우수 고객"}
    # The project's own terms are no conversation's.
    approved = term("우수 고객", "구매 3회 이상", "c1").model_copy(update={"source": "approved"})
    assert conversation_definitions(snapshot([approved])) == {}
