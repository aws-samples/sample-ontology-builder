"""A question is billed every path's spend however it ends (db2943084 review 6): stopped
while two later paths run, it is kept once both ended, with all they scanned and every
model call's tokens; failed, its spend is kept with the failure."""

import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository, Source
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question, update
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer
from core.stopping import Cancelled

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query import PATH_DAY, SHAPE, SNAPSHOT, FakeModel

# One FakeModel call: what the QuerySpec path spends before the later paths begin.
SPEC_CALL = {"input": 10, "cached": 900, "written": 0, "output": 5}


def world(query_factory):
    now = datetime.now(UTC)
    questions = InMemoryQuestionRepository()
    question = Question(
        id="q-1",
        project_id="p",
        conversation_id="c",
        question="질문",
        asked_by="owner",
        asked_at=now,
        reference_day=PATH_DAY,
        status="running",
    )
    questions.put(question)
    sources = InMemorySourceRepository()
    sources.put(
        Source(
            id="s",
            project_id="p",
            kind="athena_glue",
            name="Synthetic warehouse",
            config={
                "role_arn": "arn:aws:iam::123456789012:role/Synthetic",
                "region": "ap-northeast-2",
                "databases": ["dw", "meta"],
                "output_location": "s3://synthetic/athena/",
            },
            created_at=now,
            updated_at=now,
        )
    )
    model = FakeModel(SHAPE)
    runner = QuestionRunner(
        questions=questions,
        knowledge=InMemoryKnowledgeRepository(),
        artifacts=InMemoryArtifactStore(),
        sources=sources,
        model_id="m",
        model_client=lambda: model,
        query_factory=query_factory,
        review=False,
        operational=False,
    )
    runner.snapshot = lambda *_: SNAPSHOT
    runner.relations = lambda *_: {}
    runner._kept_newest = lambda *_: {}
    runner._measure_on_demand = lambda *_: None
    return runner, questions, question


def test_a_question_stopped_while_two_paths_run_is_kept_with_both_their_scans():
    entered = {n: threading.Event() for n in ("ontop", "direct")}
    released = {n: threading.Event() for n in ("ontop", "direct")}

    def factory(source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            name = "direct" if "SUM" in sql else "ontop"
            entered[name].set()
            assert released[name].wait(timeout=5)
            raise Cancelled(700 if name == "direct" else 300, billing_known=True)

        return query

    runner, questions, question = world(factory)

    def paths(project, scope, history=None, today=None, billed=None, stop=None):
        run_sql = runner.sql_runner(project, SNAPSHOT, scope, billed, stop)

        def path(name, sql):
            def run(*_):
                got = run_sql("dw.sales", sql)
                return PathAnswer(status="answered", sql=sql, columns=got.columns, rows=got.rows)

            return AnswerPath(name, run)

        return [
            path("ontop", "SELECT COUNT(*) AS n FROM dw.sales"),
            path("direct", "SELECT SUM(amt) AS n FROM dw.sales"),
        ]

    runner.later = paths
    done = threading.Event()
    worker = threading.Thread(
        target=lambda: (runner.run({"project_id": "p", "question_id": question.id}), done.set())
    )
    worker.start()
    try:
        assert entered["ontop"].wait(timeout=5) and entered["direct"].wait(timeout=5)
        update(
            questions, "p", question.id, lambda q: q.model_copy(update={"cancel_requested": True})
        )
        released["ontop"].set()
        # Ontop's stop ends the paths: the question is not kept while direct still scans.
        assert not done.wait(timeout=0.2)
        released["direct"].set()
        assert done.wait(timeout=5)
    finally:
        released["ontop"].set()
        released["direct"].set()
        worker.join(timeout=5)

    stored = questions.get("p", question.id)
    assert stored.status == "cancelled"
    assert stored.answer.billed_bytes == 1000
    assert stored.answer.tokens == SPEC_CALL


def test_a_failed_question_is_kept_with_what_it_spent(monkeypatch):
    runner, questions, question = world(lambda *_a, **_k: None)

    def failing(self, question, scope, watch, stop, billed):
        self.model_client().converse(messages=[])
        billed.add(500)
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(QuestionRunner, "_answered", failing)

    runner.run({"project_id": "p", "question_id": question.id})

    stored = questions.get("p", question.id)
    assert stored.status == "failed" and "synthetic failure" in (stored.error or "")
    # Kept beside the error, never as an answer: every reader still reads a failure.
    assert stored.answer is None
    assert (stored.spent.billed_bytes, stored.spent.tokens) == (500, SPEC_CALL)


def test_spent_adds_every_call_from_every_thread():
    from core.stopping import Spent

    spent = Spent()
    response = {"usage": {"inputTokens": 1, "outputTokens": 2}}
    threads = [
        threading.Thread(target=lambda: [spent.add(response) for _ in range(100)]) for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    spent.add({"output": {}})  # a response with no usage adds nothing

    assert spent.tokens == {"input": 400, "cached": 0, "written": 0, "output": 800}


def test_an_answer_carries_every_response_its_paths_received_even_one_set_aside(monkeypatch):
    # A later path whose model response is refused for its form (no tool input) says
    # nothing of its tokens; the path after it answers. The answer is billed both
    # (2b385c754 review 3: only the answering path's were kept).
    runner, questions, question = world(lambda *_a, **_k: None)
    received = []

    def paths(self, project, scope, history=None, today=None, billed=None, stop=None):
        def refused(*_):
            received.append(self.model_client().converse(messages=[]))
            return PathAnswer(status="failed", message="no tool input")  # its tokens unsaid

        def answering(*_):
            return PathAnswer(
                status="answered",
                sql="SELECT 1",
                columns=["n"],
                column_types=["bigint"],
                rows=[["1"]],
            )

        return [AnswerPath("ontop", refused), AnswerPath("direct", answering)]

    monkeypatch.setattr(QuestionRunner, "later", paths)

    runner.run({"project_id": "p", "question_id": question.id})

    stored = questions.get("p", question.id)
    assert stored.status == "answered" and len(received) == 1
    # The QuerySpec's call and the refused path's: two FakeModel responses.
    assert stored.answer.tokens == {k: 2 * v for k, v in SPEC_CALL.items()}


def test_an_error_carrying_a_response_is_counted():
    from core.stopping import Spent, StoppedClient

    class Failing(Exception):
        def __init__(self) -> None:
            super().__init__("throttled after a response")
            self.response = {"usage": {"inputTokens": 7, "outputTokens": 1}}

    class Model:
        def converse(self, **_):
            raise Failing()

    spent = Spent()
    client = StoppedClient(Model(), lambda: False, spent)
    with pytest.raises(Failing):
        client.converse(messages=[])

    assert spent.tokens == {"input": 7, "cached": 0, "written": 0, "output": 1}
