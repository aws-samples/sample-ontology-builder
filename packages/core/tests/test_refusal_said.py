"""No refusal is said in no words: a question not answered, or failed, always carries why,
in the reader's language (answer._refusal_said). Some `not_answerable` answers came back
with an empty message and no SQL (a question back the server had settled asked again, a
plan-only hold of a run that said nothing): the person read a blank refusal.

Synthetic tables only."""

from datetime import date

import pytest
from test_query import FakeModel
from test_query_semantics import column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.analysis.json_text import JsonField
from core.query import answer as answering
from core.query.answer import Answer, _held, answer
from core.query.asked_words import READER
from core.query.asked_words import asked as asked_sentence
from core.query.path import Fallthrough, Path, PathAnswer
from core.query.spec import Dimension, QuerySpec

ORDERS = table("dw.orders", [column("member_id", "string", "identifier")])
MEMBERS = table(
    "dw.members",
    [
        column("member_id", "string", "identifier"),
        column(
            "profile",
            "string",
            "dimension",
            json_fields=[JsonField(path=["level"], kind="text", seen=5, values=["a"])],
        ),
    ],
    "dimension",
)
ONE = join("dw.orders", "dw.members", ("member_id", "member_id"))
OTHER = join("dw.orders", "dw.members", ("referrer_id", "member_id")).model_copy(
    update={"id": "dw.orders->dw.members#referrer"}
)
SHOT = snapshot([ORDERS, MEMBERS], [ONE, OTHER])
QUESTION = {
    "ko": "회원 등급별 회원 수는?",
    "en": "How many members hold each level?",
    "ja": "会員レベルごとの会員数は?",
}


class Later:
    def __init__(self, given: PathAnswer):
        self.given = given

    def __call__(self, question, seen, periods):
        return self.given


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
@pytest.mark.parametrize("status", ["not_answerable", "failed"])
def test_a_refusal_said_in_no_words_is_said_refused_in_the_reader_s_language(
    monkeypatch, language, status
):
    question = QUESTION[language]
    monkeypatch.setattr(
        answering,
        "_answer",
        lambda q, s, **o: Answer(question=q, status=status, message=" ", knowledge_version=1),
    )
    found = answer(question, SHOT, client=FakeModel({}), model_id="m", run_sql=None)
    kind = "path_failed" if status == "failed" else "refused_not_answerable"
    assert found.message == asked_sentence(kind, options="", language=language)


@pytest.mark.parametrize("status", ["answered", "needs_clarification", "chat", "split"])
def test_an_answer_that_is_no_refusal_is_said_as_it_is(monkeypatch, status):
    monkeypatch.setattr(
        answering,
        "_answer",
        lambda q, s, **o: Answer(question=q, status=status, message="", knowledge_version=1),
    )
    found = answer(QUESTION["en"], SHOT, client=FakeModel({}), model_id="m", run_sql=None)
    assert found.message == ""


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_plan_only_hold_of_a_run_that_said_nothing_says_why(language):
    # A relationship a person picked among two (plan-only): no later path is told the pick,
    # and the plan's own failure, said in no words, is held refused, said so.
    dimension = Dimension(table="dw.members", column="member_id", via=[ONE.id], label="Member")
    spec = QuerySpec(answerable=True, dimensions=[dimension])
    first = Answer(
        question=QUESTION[language], status="failed", message="", spec=spec, knowledge_version=1,
        spec_engine="replay",
    )  # fmt: skip
    fell = Fallthrough(engine="queryspec", kind="compile", reason="")
    reading = READER.set(language)
    try:
        held, why = _held(first, fell, SHOT, QUESTION[language])
    finally:
        READER.reset(reading)
    assert why is not None and why.kind == "plan_refused"
    assert held.status == "not_answerable"
    assert held.message == asked_sentence("refused_not_answerable", options="", language=language)


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_every_path_refusing_in_no_words_still_ends_with_a_reason(language):
    # The spec refuses with no reason over a catalog narrower than a later path reads (a
    # JSON column: it goes on); each later path refuses, or fails, with no words either.
    paths = [
        Path("ontop", Later(PathAnswer(status="failed", message=""))),
        Path("direct", Later(PathAnswer(status="not_answerable", message=""))),
    ]
    found = answer(
        QUESTION[language], SHOT, client=FakeModel({"answerable": False, "reason": ""}),
        model_id="m", run_sql=lambda *a: QueryResult(["n"], [["1"]], 0),
        today=date(2026, 12, 4), later=paths, response_language=language,
    )  # fmt: skip
    assert found.status in {"not_answerable", "failed"}
    assert found.message.strip()
    assert found.message == asked_sentence("refused_not_answerable", options="", language=language)
