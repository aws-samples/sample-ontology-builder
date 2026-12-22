"""A question is billed every path's spend however it ends: stopped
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
from core.analysis.athena import QueryResult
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


def beside(runner, begun):
    """The runner's later paths: Ontop's answer, given once the model's path has begun
    (`begun`), and the model's: one query, then a model call of its own."""

    def paths(self, project, scope, history=None, today=None, billed=None, stop=None):
        run_sql = runner.sql_runner(project, SNAPSHOT, scope, billed, stop)

        def ontop(*_):
            assert begun.wait(timeout=5)
            got = run_sql("dw.sales", "SELECT COUNT(*) AS n FROM dw.sales")
            return PathAnswer(
                status="answered",
                sql="SELECT COUNT(*) AS n FROM dw.sales",
                columns=got.columns,
                column_types=["bigint"],
                rows=got.rows,
            )

        def direct(*_):
            self.model_client().converse(messages=[])
            run_sql("dw.sales", "SELECT SUM(amt) AS n FROM dw.sales")
            self.model_client().converse(messages=[])
            raise AssertionError("a path wanted no longer went on")

        return [AnswerPath("ontop", ontop), AnswerPath("direct", direct)]

    return paths


@pytest.mark.parametrize("looks", [True, False], ids=["stopped", "ran to its end"])
def test_an_answer_is_kept_while_a_query_beside_it_runs_and_billed_it_after(
    monkeypatch, caplog, looks
):
    """Ontop's answer is read by its asker while the model's query still runs. That query is
    stopped where it is looked at while it runs (run_query's `stopped`), or runs to its end;
    either way what it scanned is on the answer once the run ends, and nothing is begun
    after it."""
    begun, kept, over = threading.Event(), threading.Event(), threading.Event()
    first: list[tuple[int, dict]] = []

    def factory(source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            if "COUNT" in sql:
                return QueryResult(["n"], [["2"]], 300, types=("bigint",))
            begun.set()
            assert kept.wait(timeout=5), "the answer was kept waiting for this query"
            over.set()
            if looks:
                assert stop.requested()
                raise Cancelled(700, billing_known=True)
            return QueryResult(["n"], [["1"]], 700, types=("bigint",))

        return query

    runner, questions, question = world(factory)
    monkeypatch.setattr(QuestionRunner, "later", beside(runner, begun))

    def watching():
        for _ in range(500):
            stored = questions.get("p", question.id)
            if stored is not None and stored.status == "answered":
                first.append((stored.answer.billed_bytes, dict(stored.answer.tokens)))
                kept.set()
                return
            threading.Event().wait(0.01)

    watch = threading.Thread(target=watching)
    watch.start()
    with caplog.at_level("INFO"):
        ran = runner.run({"project_id": "p", "question_id": question.id})
    watch.join(5)

    stored = questions.get("p", question.id)
    assert ran == {"status": "answered"} and over.is_set()
    assert (stored.answer.engine, stored.answer.rows) == ("ontop", [["2"]])
    # Kept with Ontop's own scan; the one beside it is added once it ended. The model's
    # first call had returned by then: both answers say it.
    both = {k: 2 * v for k, v in SPEC_CALL.items()}
    assert first == [(300, both)]
    assert (stored.answer.billed_bytes, stored.answer.tokens) == (1000, both)
    assert "question.late_bytes question=q-1 700" in caplog.text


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
    # nothing of its tokens; the path after it answers. The answer is billed both, not
    # only the answering path's.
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


def late_world(monkeypatch, release_when_kept: bool):
    """A question whose answering path begins a model call of its own and does not wait
    for it (as a reading of its cases past their time is not waited for), the call held in
    the model until the question is kept (`release_when_kept`; else past the run). The
    runner, its questions, the question, the tokens it was first kept with (once the watch
    ends), the watch and the call's release."""
    import time

    from core.stopping import StoppedClient

    runner, questions, question = world(lambda *_a, **_k: None)
    began, release = threading.Event(), threading.Event()
    kept_first: list[dict] = []

    class Held:
        def __init__(self, model):
            self.model = model

        def converse(self, **request):
            began.set()
            release.wait(5)
            return self.model.converse(**request)

    def paths(self, project, scope, history=None, today=None, billed=None, stop=None):
        asking = self.model_client()  # the question's: its stop, its spend
        held = StoppedClient(Held(asking.client), asking.stopped, asking.spent)

        def answering(*_):
            threading.Thread(target=lambda: held.converse(messages=[])).start()
            assert began.wait(5)
            return PathAnswer(
                status="answered",
                sql="SELECT 1",
                columns=["n"],
                column_types=["bigint"],
                rows=[["1"]],
            )

        return [AnswerPath("direct", answering)]

    def watching():
        for _ in range(500):
            stored = questions.get("p", question.id)
            if stored is not None and stored.status == "answered":
                kept_first.append(dict(stored.answer.tokens))
                if release_when_kept:
                    release.set()
                return
            time.sleep(0.01)

    monkeypatch.setattr(QuestionRunner, "later", paths)
    watch = threading.Thread(target=watching)
    watch.start()
    return runner, questions, question, kept_first, watch, release


def test_a_call_still_answered_when_its_question_is_kept_is_billed_to_it_once_it_ends(
    monkeypatch, caplog
):
    """The answer is kept without waiting for it; the run then waits for the call and bills
    what it spent to the question: its answer's tokens, its trace, the cost said (no use
    counted again: QuestionRunner._billed_late; 2026-12-10 review §5)."""
    runner, questions, question, kept_first, watch, _ = late_world(monkeypatch, True)
    with caplog.at_level("INFO"):
        runner.run({"project_id": "p", "question_id": question.id})
    watch.join(5)

    stored = questions.get("p", question.id)
    assert stored.status == "answered"
    # Kept with the QuerySpec's call alone, then billed the call that ended after.
    assert kept_first == [SPEC_CALL]
    assert stored.answer.tokens == {k: 2 * v for k, v in SPEC_CALL.items()}
    assert "question.late_tokens question=q-1" in caplog.text


def test_a_call_past_the_run_s_wait_is_logged_never_counted(monkeypatch, caplog):
    from application.questions import question_runner

    monkeypatch.setattr(question_runner, "LATE_CALLS_S", 0.05)
    runner, questions, question, kept_first, watch, release = late_world(monkeypatch, False)
    with caplog.at_level("INFO"):
        runner.run({"project_id": "p", "question_id": question.id})
    watch.join(5)
    release.set()

    assert questions.get("p", question.id).answer.tokens == SPEC_CALL
    assert kept_first == [SPEC_CALL]
    assert "question.calls_unsettled question=q-1" in caplog.text
    assert "question.late_tokens" not in caplog.text


def test_spent_waits_for_the_calls_still_answered():
    from core.stopping import Spent, StoppedClient

    entered, release = threading.Event(), threading.Event()

    class Model:
        def converse(self, **_):
            entered.set()
            release.wait(5)
            return {"usage": {"inputTokens": 3, "outputTokens": 1}}

    spent = Spent()
    client = StoppedClient(Model(), lambda: False, spent)
    assert spent.idle(0)
    call = threading.Thread(target=lambda: client.converse(messages=[]))
    call.start()
    assert entered.wait(5)
    assert not spent.idle(0.05) and spent.tokens == {}
    release.set()
    assert spent.idle(5) and spent.tokens["input"] == 3
    call.join(5)
