"""What the SPARQL writer is sent back, and how it ends: once for each kind of wrong, then
refused by its code with what was wrong, never asked a third time; an answer cut off at
the output limit is never asked again. Seen in release 5's evaluations: a text-date
partition bounded with typed dates in most first answers, now and then twice."""

import hashlib
from datetime import date

from test_query_semantics import column, snapshot, table

from knoria_core.knowledge.rdf import column_property, table_class
from knoria_core.knowledge.semantics import COVERED
from knoria_core.query import intent, sparql
from knoria_core.query.sparql import (
    CONTRADICTORY,
    CUT_OFF,
    EMPTY_ANSWER,
    REPAIR_FAILED,
    SparqlAnswer,
    to_sparql,
)

EVENTS = table(
    "dw.events",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("amount", "bigint", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
SNAPSHOT = snapshot([EVENTS])
DAY = f"<{column_property(SNAPSHOT, 'dw.events', 'base_dt')}>"
AMOUNT = f"<{column_property(SNAPSHOT, 'dw.events', 'amount')}>"


def _july(low: str, high: str) -> str:
    return (
        f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r a <{table_class(SNAPSHOT, 'dw.events')}> . "
        f"?r {DAY} ?d . ?r {AMOUNT} ?a . FILTER(?d >= {low} && ?d < {high}) }}"
    )


TYPED = _july(
    '"2026-07-01"^^<http://www.w3.org/2001/XMLSchema#date>',
    '"2026-08-01"^^<http://www.w3.org/2001/XMLSchema#date>',
)
PLAIN = _july('"2026-07-01"', '"2026-08-01"')


class Model:
    """Answers in turn as given: a tool input, or "cut" for an answer cut off."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def converse(self, **request):
        self.sent.append(request["messages"])
        answer = self.answers.pop(0)
        if answer == "cut":
            return {"stopReason": "max_tokens", "output": {"message": {"content": []}}, "usage": {}}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"content": [{"toolUse": {"input": answer}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def _ask(model: Model):
    written, _ = to_sparql("7월 매출", SNAPSHOT, model, "m", date(2026, 7, 30))
    return written


def test_a_text_date_bounded_with_typed_dates_goes_back_once_and_is_taken_fixed():
    model = Model({"answerable": True, "sparql": TYPED}, {"answerable": True, "sparql": PLAIN})
    written = _ask(model)
    assert written.answerable and written.sparql == PLAIN
    assert "문자로 쓰인 날짜" in model.sent[1][-1]["content"][0]["text"]


def test_the_same_wrong_twice_is_refused_by_its_code_with_what_was_wrong():
    model = Model({"answerable": True, "sparql": TYPED}, {"answerable": True, "sparql": TYPED})
    written = _ask(model)
    assert not written.answerable
    assert written.reason.startswith(f"[{REPAIR_FAILED}]")
    assert "base_dt" in written.reason and "문자로 쓰인 날짜" in written.reason
    assert len(model.sent) == 2


def test_an_answer_said_answerable_with_no_sparql_is_asked_once_as_such_then_refused():
    empty = {"answerable": True, "reason": "7월은 29일까지만 있습니다", "sparql": ""}
    model = Model(empty, dict(empty))
    written = _ask(model)
    assert len(model.sent) == 2
    assert "answerable이 true인데 sparql이 비어 있습니다" in model.sent[1][-1]["content"][0]["text"]
    assert written.reason.startswith(f"[{EMPTY_ANSWER}]")
    assert "29일까지만" in written.reason


def test_an_answer_cut_off_at_the_output_limit_is_never_asked_again():
    model = Model("cut")
    written = _ask(model)
    assert not written.answerable and written.reason.startswith(f"[{CUT_OFF}]")
    assert len(model.sent) == 1


def test_both_writers_read_a_period_the_data_does_not_wholly_hold_by_one_rule():
    # One text, in both prompts; the QuerySpec writer's prompt is byte for byte as it was
    # (with 6.1's terse-join contract, 6.2c's relative periods and "A / B", and the
    # lifecycle rule (STICKY), each measured by prompt-ab).
    assert COVERED in intent.SYSTEM and COVERED in sparql.SYSTEM
    assert (
        hashlib.sha256(intent.SYSTEM.encode()).hexdigest()
        == "86f3a83eef83a01c9cc9d5f6cf2e8d6b6719c9f0511c417679b30f0c58a77d95"
    )


def test_the_sparql_writer_is_told_a_text_date_is_a_plain_string():
    assert "never typed with ^^xsd:date" in sparql.SYSTEM


def test_sparql_written_under_answerable_false_is_asked_once_then_taken_or_refused():
    """The reason went on to answer, the verdict did not: asked once which it is."""
    torn = {"answerable": False, "reason": "7/29까지로 답합니다", "sparql": PLAIN}
    model = Model(dict(torn), {"answerable": True, "sparql": PLAIN})
    assert _ask(model).sparql == PLAIN
    assert "answerable이 false인데 sparql을 썼습니다" in model.sent[1][-1]["content"][0]["text"]
    model = Model(dict(torn), dict(torn))
    written = _ask(model)
    assert written.reason.startswith(f"[{CONTRADICTORY}]") and "7/29까지로" in written.reason


def test_a_plain_refusal_is_taken_at_once():
    model = Model({"answerable": False, "reason": "매핑에 없는 테이블입니다", "sparql": ""})
    assert _ask(model).reason == "매핑에 없는 테이블입니다" and len(model.sent) == 1


def test_the_reason_is_asked_before_the_verdict():
    assert list(SparqlAnswer.model_json_schema()["properties"]) == [
        "reason",
        "answerable",
        "sparql",
    ]
