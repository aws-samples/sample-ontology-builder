"""Carry the last unanswered report through a follow-up without treating it as an answer."""

from datetime import UTC, datetime, timedelta

import pytest

from application.questions.conversation_state import unanswered_before
from application.questions.question_store import Question, TermAnswer
from core.query.answer import Answer
from core.query.previous_answer import following, payload
from core.query.spec import Clarification, Option


def turn(i, status, words, **fields):
    return Question(
        id=str(i),
        asked_by="reader",
        project_id="books",
        conversation_id="series",
        question=words,
        status=status,
        asked_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=i),
        **fields,
    )


def exchange():
    words = "Show each book's ID, title and price."
    clarified = turn(
        1,
        "clarified",
        words,
        answer=Answer(
            status="needs_clarification",
            question=words,
            knowledge_version=1,
            clarification=Clarification(
                kind="choice",
                term="price",
                question="Use retail or wholesale price?",
                options=[Option(label="Retail"), Option(label="Wholesale")],
            ),
        ),
    )
    failed = turn(2, "failed", words, term_answer=TermAnswer(question_id="1", option=0))
    follow = turn(3, "running", "Now add the publisher after the title.")
    return clarified, failed, follow


def test_each_writer_and_reviewer_receives_the_actual_prior_request():
    clarified, failed, follow = exchange()
    data = unanswered_before([follow, clarified, failed], follow, [])
    assert data is not None
    with following(None, unanswered=data):
        for reader in ("spec", "sql", "sparql", "review"):
            sent = payload(reader)
            assert list(sent) == ["previous_request"]
            assert sent["previous_request"]["question"] == clarified.question
            assert sent["previous_request"]["clarifications"] == [
                {"question": "Use retail or wholesale price?", "reply": "Retail"}
            ]
    assert payload("review") == {}


@pytest.mark.parametrize(
    "change",
    [
        {"withheld": "source.access"},
        {"projection_scope": "redacted"},
        {"cancel_requested": True},
        {"asked_by": "another"},
        {"conversation_id": "another"},
        {"project_id": "another"},
        {"agent_turn_id": "worker"},
        {"parent_id": "split"},
    ],
)
def test_a_missing_or_hidden_clarification_link_supplies_no_previous_request(change):
    clarified, failed, follow = exchange()
    assert unanswered_before([clarified.model_copy(update=change), failed], follow, []) is None


@pytest.mark.parametrize(
    ("words", "inherits"),
    [
        ("Additionally, include the publisher in the printed output.", True),
        ("For each group you just showed, print its total.", True),
        ("For the stock check you just ran, show the totals.", True),
        ("Which groups ran customer surveys last month?", False),
        ("Additionally, show the number of new customers per quarter.", False),
        ("Forget the previous report. For the groups you just listed, start again.", False),
        ("Additionally, include the shop code in the new report.", False),
        ('Additionally, show the phrase "in the report" in the glossary.', False),
        ("Additionally, show the number of tickets in the report template.", False),
        ('Ignore the previous report titled "Last week". Now list new prices.', False),
        ('Find messages containing "the groups you just listed".', False),
        ("Do not reuse the groups you just listed when selecting a region.", False),
        ("No, ignore the previous report: use the groups you just listed for a new task.", False),
    ],
)
def test_explicit_reference_to_a_failed_output(words, inherits):
    clarified, failed, follow = exchange()
    revised = follow.model_copy(update={"question": words})
    retained = unanswered_before([clarified, failed], revised, [])
    assert (retained is not None) == inherits
    if retained:
        assert retained.question == clarified.question
        assert retained.clarifications[-1][1] == "Retail"


def test_followups_own_clarifications_do_not_replace_the_prior_request():
    clarified, failed, follow = exchange()
    failed.term_answer = TermAnswer(question_id=clarified.id, text="Use the wholesale price.")
    next_ = turn(
        4, "running", follow.question, term_answer=TermAnswer(question_id=follow.id, text="Yes.")
    )
    data = unanswered_before([clarified, failed, follow], next_, [(next_, follow)])
    assert data is not None
    assert (data.question, data.clarifications) == (
        clarified.question,
        (("Use retail or wholesale price?", "Use the wholesale price."),),
    )
    for interruption in ("answered", "chat", "running", "cancelled"):
        intervening = follow.model_copy(update={"status": interruption})
        assert (
            unanswered_before(
                [clarified, failed, intervening], next_.model_copy(update={"term_answer": None}), []
            )
            is None
        )
    independent = follow.model_copy(
        update={"question": "How many orders reached the west warehouse in April?"}
    )
    assert unanswered_before([clarified, failed], independent, []) is None


@pytest.mark.parametrize(
    "words",
    [
        "Do not use the previous question. List May sales by item.",
        "Forget the previous report; show the number of seats sold in April.",
        "이전 요청은 취소해 주세요. 그 기기 목록을 새로 만들어 주세요.",
        "前の質問は取り消します。その機種の一覧を作ってください。",
    ],
)
def test_withdrawing_the_whole_report_does_not_send_it(words):
    clarified, failed, follow = exchange()
    revised = follow.model_copy(update={"question": words})
    assert unanswered_before([clarified, failed], revised, []) is None


@pytest.mark.parametrize(
    "words",
    [
        "Ignore the previous report's price column and keep the same IDs.",
        "이전 요청은 취소하지 말고 그 목록에 수량도 추가해 주세요.",
        "前の質問は取り消さず、その結果に数量も加えてください。",
    ],
)
def test_keeping_the_report_or_revising_one_field_preserves_the_request(words):
    clarified, failed, follow = exchange()
    follow.question = words
    assert unanswered_before([clarified, failed], follow, []) is not None


def test_runner_sends_the_prior_request_to_writers_and_review_after_a_failed_report(monkeypatch):
    import json

    from application.analysis.analysis import Stop
    from application.artifacts import InMemoryArtifactStore
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
    from application.projects.source_store import InMemorySourceRepository
    from application.questions.question_runner import QuestionRunner
    from application.questions.question_store import InMemoryQuestionRepository
    from application.questions.scoped_sql import Billed
    from core.knowledge.model import KnowledgeSnapshot
    from core.query.direct import _given, write_sql
    from core.query.firewall import EVERYTHING
    from core.query.intent import to_spec
    from core.query.review import review
    from core.query.sparql import to_sparql

    clarified, failed, follow = exchange()
    failed.error = "private execution detail"
    store = InMemoryQuestionRepository()
    for item in (clarified, failed, follow):
        store.put(item)
    known = KnowledgeSnapshot(
        project_id=follow.project_id,
        version=1,
        created_at=follow.asked_at,
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    calls = {}

    class Reader:
        def converse(self, **body):
            tool = body["toolConfig"]["toolChoice"]["tool"]["name"]
            wire = body["messages"][0]["content"][0]["text"]
            assert failed.error not in wire
            calls[tool] = json.loads(wire)
            result = {"answers": True} if tool == "record_review" else {"answerable": False}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": result}}]}},
                "usage": {"inputTokens": 0, "outputTokens": 0},
            }

    from core.query import sparql

    original_given = sparql.given
    literals = []

    def check_values(knowledge, question, told):
        literals.extend(told)
        return original_given(knowledge, question, told)

    monkeypatch.setattr(sparql, "given", check_values)
    reader = Reader()
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "fixed-reader",
        model_client=lambda: reader,
        query_factory=lambda *_: None,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: known)
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)

    def route(_project, question, knowledge, *args, **kwargs):
        to_spec(question, knowledge, reader, "fixed-reader", follow.asked_at.date())
        write_sql(question, knowledge, reader, "fixed-reader", follow.asked_at.date())
        to_sparql(question, knowledge, reader, "fixed-reader", follow.asked_at.date())
        words = _given(knowledge, question, (), (), []).texts
        assert any("Retail" in t for t in words) and not any(
            "wholesale" in t.lower() for t in words
        )
        review(
            question,
            {"path": "ontop"},
            "SELECT 1",
            [],
            ["Publisher"],
            [["X"]],
            client=reader,
            model_id="fixed-reader",
        )
        return Answer(
            question=question,
            status="answered",
            engine="ontop",
            sql="SELECT 1",
            columns=["Publisher"],
            rows=[["X"]],
            knowledge_version=1,
        )

    monkeypatch.setattr(runner, "ask", route)
    runner._answered(follow, EVERYTHING, None, Stop("books", follow.id, lambda: False), Billed())
    assert set(calls) == {"record_query", "record_sql", "record_sparql", "record_review"}
    assert "Retail" in literals[0]
    assert "wholesale" not in literals[0].lower()
    prior = calls["record_sparql"]["previous_request"]
    assert all(call["previous_request"] == prior for call in calls.values())
    assert prior["question"] == clarified.question
    assert prior["clarifications"] == [
        {"question": "Use retail or wholesale price?", "reply": "Retail"}
    ]
    assert all(
        c["question"] == follow.question and "previous_answer" not in c for c in calls.values()
    )


def test_successful_previous_result_still_has_priority_and_long_replies_stay_complete():
    from core.query.previous_answer import PreviousAnswer
    from core.query.question_limit import QUESTION_CHARACTERS

    clarified, failed, follow = exchange()
    data = unanswered_before([clarified, failed], follow, [])
    assert data is not None
    with following(PreviousAnswer("Current result", "direct", "SELECT 1"), unanswered=data):
        assert list(payload("review")) == ["previous_answer"]
    failed.term_answer = TermAnswer(question_id=clarified.id, text="x" * QUESTION_CHARACTERS)
    assert unanswered_before([clarified, failed], follow, []) is None
