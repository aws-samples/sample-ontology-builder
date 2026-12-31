"""The answers a question's ids are held to (core.query.whose_ids): what the runner says is shown
beside it. The other parts of its request as they are by then, then the newest before it, each as
its person may see it now. Synthetic conversation only."""

import sys
from contextlib import contextmanager
from pathlib import Path

from application.analysis.analysis import Stop
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions import question_runner
from application.questions.question_runner import ANSWERS_BEFORE, QuestionRunner
from application.questions.question_store import (
    AnsweredScope,
    InMemoryQuestionRepository,
    Question,
    update,
)
from application.questions.scoped_sql import Billed
from core.query.firewall import EVERYTHING, DataScope

sys.path.insert(0, str(Path(__file__).parent))
from test_follow_up_base import answered, snapshot, turn


def beside(monkeypatch, turns: list[Question], asked: Question, scope: DataScope = EVERYTHING):
    """What is shown beside `asked`, read when it is asked: the store, and the SQL of each."""
    store = InMemoryQuestionRepository()
    for question in turns:
        store.put(question)
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
        translate=lambda *_: {"sql": "SELECT 1"},
    )
    reads = []

    @contextmanager
    def held_to(read):
        reads.append(read)
        yield

    monkeypatch.setattr(question_runner, "answers_beside", held_to)
    monkeypatch.setattr(runner, "snapshot", lambda *_: snapshot())
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)
    monkeypatch.setattr(runner, "ask", lambda *_args, **_options: answered(0, "SELECT 1").answer)
    runner._answered(asked, scope, None, Stop("p", asked.id, lambda: False), Billed())
    [read] = reads
    return store, lambda: [answer.sql for answer in read()]


def test_a_part_is_shown_beside_the_parts_that_have_answered_by_then(monkeypatch):
    request = turn(1, status="answered", parts=["q2", "q3", "q4", "q5"])
    ended = answered(5, "SELECT 5", parent_id="q1")
    parts = [
        answered(2, "SELECT 2", parent_id="q1"),
        asked := turn(3, status="running", parent_id="q1"),
        turn(4, status="not_answerable", parent_id="q1"),
        ended.model_copy(update={"status": "running", "answer": None}),
    ]
    store, sqls = beside(monkeypatch, [request, *parts], asked)
    assert sqls() == ["SELECT 2"]
    # One that ends while this one is written is shown beside it from then on.
    now = {"status": "answered", "answer": ended.answer}
    update(store, "p", "q5", lambda q: q.model_copy(update=now))
    assert sqls() == ["SELECT 2", "SELECT 5"]


def test_the_newest_before_it_come_after_the_parts_and_are_no_more_than_so_many(monkeypatch):
    before = [answered(i, f"SELECT {i}") for i in range(1, ANSWERS_BEFORE + 3)]
    request = turn(20, parts=["q21", "q22"])
    part = answered(21, "SELECT 21", parent_id="q20")
    asked = turn(22, status="running", parent_id="q20")
    others = [
        answered(10, "SELECT 10", asked_by="bob"),
        turn(11, status="failed"),
        answered(30, "SELECT 30"),
    ]
    _, sqls = beside(monkeypatch, [*before, *others, request, part, asked], asked)
    newest = [f"SELECT {i}" for i in range(ANSWERS_BEFORE + 2, 2, -1)]
    assert sqls() == ["SELECT 21", *newest]
    assert len(newest) == ANSWERS_BEFORE
    # Of a question of its own, no request's part: those before it alone.
    alone = turn(23, status="running")
    _, sqls = beside(monkeypatch, [*before, *others, alone], alone)
    assert sqls() == newest


def test_nothing_is_shown_beside_it_that_its_person_may_not_see_now(monkeypatch):
    then = AnsweredScope.of(DataScope(tables=frozenset({"dw.pay", "dw.trips"})))
    request = turn(2, parts=["q3", "q4", "q5"])
    asked = turn(5, status="running", parent_id="q2")
    turns = [
        answered(0, "SELECT a FROM dw.pay", answered_within=then),
        answered(1, "SELECT a FROM dw.trips", answered_within=then),
        request,
        answered(3, "SELECT b FROM dw.pay", parent_id="q2", answered_within=then),
        answered(4, "SELECT b FROM dw.trips", parent_id="q2", answered_within=then),
        asked,
    ]
    _, every = beside(monkeypatch, turns, asked, then.as_scope())
    pay, trips = "SELECT {} FROM dw.pay", "SELECT {} FROM dw.trips"
    assert every() == [pay.format("b"), trips.format("b"), trips.format("a"), pay.format("a")]
    now = DataScope(tables=frozenset({"dw.trips"}))
    _, some = beside(monkeypatch, turns, asked, now)
    assert some() == [trips.format("b"), trips.format("a")]
