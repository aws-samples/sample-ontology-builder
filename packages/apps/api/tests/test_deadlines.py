"""Jobs past their deadline read as failed: where they are shown, and by every check that
waits for them to end. What is stored stays as it was."""

from datetime import UTC, datetime, timedelta

import pytest

from application.analysis import deadlines
from application.analysis.analysis import AlreadyRunning, start_run
from application.analysis.analysis_store import AnalysisRun, InMemoryAnalysisRepository
from application.analysis.deadlines import (
    DEADLINE_PASSED,
    PIPELINE_DEADLINE,
    QUESTION_DEADLINE,
    UPLOAD_DEADLINE,
    Overdue,
)
from application.documents.document_store import InMemoryDocumentRepository
from application.projects.project_deletion import busy_with
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    CsvTable,
    InMemorySourceRepository,
    Source,
)
from application.questions.question_store import InMemoryQuestionRepository, OntopRun, Question
from core.documents.model import Document
from core.sources.athena_glue import AthenaGlueConfig
from core.sources.csv_files import CsvColumn, CsvTableSpec

NOW = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)


def question(asked: timedelta, **update) -> Question:
    return Question(
        id="question-1",
        project_id="p",
        conversation_id="c",
        question="매출",
        asked_by="alice",
        asked_at=NOW - asked,
        status="running",
        **update,
    )


def run(started: timedelta, status="running", stage="profile") -> AnalysisRun:
    return AnalysisRun(
        id="run-1",
        project_id="p",
        source_id="s",
        catalog_key="k",
        status=status,
        stage=stage,
        budget_bytes=1,
        table_count=1,
        started_at=NOW - started,
    )


def document(status: str, uploaded: timedelta, started: timedelta | None = None) -> Document:
    return Document(
        id="document-1",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="alice",
        uploaded_at=NOW - uploaded,
        status=status,
        started_at=None if started is None else NOW - started,
    )


def table(name: str, status: str) -> CsvTable:
    return CsvTable(
        table_name=name,
        upload_id="u",
        file_name=f"{name}.csv",
        spec=CsvTableSpec(table_name=name, columns=[CsvColumn(name="id", type="string")]),
        encoding="utf-8",
        delimiter=",",
        status=status,
    )


def csv_source(status: str, updated: timedelta, tables=()) -> Source:
    return Source(
        id="source-1",
        project_id="p",
        kind="csv_upload",
        name="판매 CSV",
        config=CsvConfig(glue_database="g", tables=list(tables)),
        status=status,
        created_at=NOW - updated,
        updated_at=NOW - updated,
    )


# Just within and just past each deadline, from the clock it counts from.
def test_a_question_fails_past_its_deadline_from_when_the_worker_began_it():
    assert deadlines.question(question(QUESTION_DEADLINE), NOW).status == "running"
    past = deadlines.question(question(QUESTION_DEADLINE + SECOND), NOW)
    assert (past.status, past.error) == ("failed", DEADLINE_PASSED)
    # Waited in Lambda's queue, then begun: its deadline counts from when it began.
    begun = question(QUESTION_DEADLINE * 3, started_at=NOW - QUESTION_DEADLINE + SECOND)
    assert deadlines.question(begun, NOW).status == "running"


def test_a_part_waiting_its_turn_fails_only_past_its_question_s_run_and_the_turns_before():
    """A part not yet handed to a run is asked at its question's time and waits for its
    question's run and the parts before it: read at a question's deadline it is still
    waiting; handed on, its deadline counts from then."""
    waits = deadlines.PART_WAITING_DEADLINE
    # Its question's run, three turns of two before the last of eight, and its own.
    assert waits == QUESTION_DEADLINE * 5
    waiting = question(QUESTION_DEADLINE * 2, parent_id="question-0")
    assert deadlines.question(waiting, NOW).status == "running"
    past = deadlines.question(question(waits + SECOND, parent_id="question-0"), NOW)
    assert (past.status, past.error) == ("failed", DEADLINE_PASSED)
    handed = question(QUESTION_DEADLINE * 2, parent_id="q0", started_at=NOW - QUESTION_DEADLINE)
    assert deadlines.question(handed, NOW).status == "running"
    late = handed.model_copy(update={"started_at": NOW - QUESTION_DEADLINE - SECOND})
    assert deadlines.question(late, NOW).status == "failed"


@pytest.mark.parametrize("status", ["answered", "failed", "needs_clarification", "chat"])
def test_a_question_that_ended_is_as_it_ended(status):
    ended = question(QUESTION_DEADLINE * 10).model_copy(update={"status": status})

    assert deadlines.question(ended, NOW) == ended


def test_a_comparison_fails_past_its_deadline_and_the_answer_stays():
    answered = question(timedelta(days=1)).model_copy(
        update={"status": "answered", "finished_at": NOW - timedelta(days=1)}
    )
    fresh = answered.model_copy(
        update={"ontop": OntopRun(status="running", started_at=NOW - QUESTION_DEADLINE)}
    )
    stale = answered.model_copy(
        update={"ontop": OntopRun(status="running", started_at=NOW - QUESTION_DEADLINE - SECOND)}
    )
    # A comparison stored before it kept when it started: from when the answer finished.
    before = answered.model_copy(update={"ontop": OntopRun(status="running")})

    assert deadlines.question(fresh, NOW).ontop.status == "running"
    for found in (stale, before):
        settled = deadlines.question(found, NOW)
        assert (settled.status, settled.ontop.status) == ("answered", "failed")
        assert settled.ontop.message == DEADLINE_PASSED


def test_a_run_fails_past_its_deadline():
    assert deadlines.run(run(PIPELINE_DEADLINE), NOW).status == "running"
    past = deadlines.run(run(PIPELINE_DEADLINE + SECOND), NOW)
    assert (past.status, past.error) == ("failed", DEADLINE_PASSED)
    ended = run(PIPELINE_DEADLINE * 5, status="succeeded", stage="done")
    assert deadlines.run(ended, NOW) == ended


def test_a_document_fails_past_its_analysis_deadline_or_after_its_upload_could_end():
    # Uploaded long ago, analyzed again just now: from when this analysis started.
    again = document("processing", timedelta(days=30), started=PIPELINE_DEADLINE)
    assert deadlines.document(again, NOW).status == "processing"
    stale = document("processing", timedelta(days=30), started=PIPELINE_DEADLINE + SECOND)
    assert deadlines.document(stale, NOW).status == "failed"
    # Its upload URL expired unused: it can never be completed.
    assert deadlines.document(document("uploaded", UPLOAD_DEADLINE), NOW).status == "uploaded"
    unfinished = deadlines.document(document("uploaded", UPLOAD_DEADLINE + SECOND), NOW)
    assert (unfinished.status, unfinished.error) == ("failed", DEADLINE_PASSED)
    analyzed = document("analyzed", timedelta(days=30))
    assert deadlines.document(analyzed, NOW) == analyzed


def test_a_csv_import_fails_past_its_deadline_with_the_tables_it_was_importing():
    tables = [table("sales", "ready"), table("refunds", "importing")]

    assert deadlines.source(csv_source("importing", PIPELINE_DEADLINE, tables), NOW).status == (
        "importing"
    )
    past = deadlines.source(csv_source("importing", PIPELINE_DEADLINE + SECOND, tables), NOW)
    assert (past.status, past.last_error) == ("failed", DEADLINE_PASSED)
    assert [(t.status, t.error) for t in past.config.tables] == [
        ("ready", ""),
        ("failed", DEADLINE_PASSED),
    ]
    ready = csv_source("ready", timedelta(days=9))
    assert deadlines.source(ready, NOW) == ready


def test_the_deadlines_outlast_what_the_platform_lets_each_job_live():
    from knoria_api.documents import URL_TTL_S

    assert timedelta(seconds=deadlines.WORKER_TIMEOUT_SECONDS) < QUESTION_DEADLINE
    assert timedelta(seconds=deadlines.PIPELINE_TIMEOUT_SECONDS) < PIPELINE_DEADLINE
    assert timedelta(seconds=URL_TTL_S) < UPLOAD_DEADLINE


def test_what_is_read_through_overdue_is_settled_and_what_is_stored_is_not():
    stored = InMemoryQuestionRepository()
    read = Overdue(stored, deadlines.question, clock=lambda: NOW)
    read.put(question(QUESTION_DEADLINE + SECOND))

    assert read.get("p", "question-1").status == "failed"
    assert [q.status for q in read.list("p", 10)] == ["failed"]
    assert [q.status for q in read.in_conversation("p", "c")] == ["failed"]
    assert read.get("p", "question-missing") is None
    assert stored.get("p", "question-1").status == "running"
    # A result that came after all is read as it came.
    read.put(stored.get("p", "question-1").model_copy(update={"status": "answered"}))
    assert read.get("p", "question-1").status == "answered"


def test_a_stale_run_no_longer_keeps_its_source_from_being_analyzed_again():
    stored = InMemoryAnalysisRepository()
    runs = Overdue(stored, deadlines.run)
    now = datetime.now(UTC)
    source = Source(
        id="s",
        project_id="p",
        kind="athena_glue",
        name="DW",
        config=AthenaGlueConfig(
            role_arn="arn:aws:iam::123456789012:role/R",
            region="ap-northeast-2",
            databases=["d"],
            output_location="s3://r/",
        ),
        created_at=now,
        updated_at=now,
        capture=CaptureSummary(captured_at=now, table_count=1, catalog_key="k"),
    )

    class Starter:
        def start(self, run):
            pass

    stored.put(run(timedelta(minutes=5)).model_copy(update={"started_at": now}))
    with pytest.raises(AlreadyRunning):
        start_run(runs, Starter(), source, 1)
    stored.put(run(timedelta(0)).model_copy(update={"started_at": now - PIPELINE_DEADLINE * 2}))

    again = start_run(runs, Starter(), source, 1)

    assert again.status == "running" and again.id != "run-1"


def test_a_project_is_busy_only_with_what_can_still_be_running():
    sources = InMemorySourceRepository()
    runs = InMemoryAnalysisRepository()
    documents = InMemoryDocumentRepository()
    read = (
        Overdue(sources, deadlines.source),
        Overdue(runs, deadlines.run),
        Overdue(documents, deadlines.document),
    )
    now = datetime.now(UTC)
    ago = now - NOW

    def busy():
        return busy_with("p", *read)

    sources.put(csv_source("importing", timedelta(minutes=5) - ago))
    assert "가져오는 중" in busy()
    sources.put(csv_source("importing", PIPELINE_DEADLINE * 2 - ago))
    assert busy() == ""

    runs.put(run(timedelta(minutes=5) - ago).model_copy(update={"source_id": "source-1"}))
    assert "분석이 진행 중" in busy()
    runs.put(run(PIPELINE_DEADLINE * 2 - ago).model_copy(update={"source_id": "source-1"}))
    assert busy() == ""

    for status, age in (("processing", PIPELINE_DEADLINE), ("uploaded", UPLOAD_DEADLINE)):
        documents.put(document(status, timedelta(minutes=5) - ago, timedelta(minutes=5) - ago))
        assert "문서" in busy()
        documents.put(document(status, age * 2 - ago, age * 2 - ago))
        assert busy() == ""


def test_every_job_the_api_serves_is_read_through_its_deadline(app):
    for name in ("questions", "analyses", "documents", "sources"):
        assert isinstance(getattr(app.state, name), Overdue), name


def test_the_worker_reads_questions_through_their_deadline(monkeypatch):
    from application.settings import get_settings
    from knoria_worker import analysis_worker

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setenv("KNORIA_TABLE_NAME", "t")
    get_settings.cache_clear()
    analysis_worker._questions.cache_clear()
    try:
        assert isinstance(analysis_worker._questions().questions, Overdue)
    finally:
        analysis_worker._questions.cache_clear()
        get_settings.cache_clear()


def test_a_question_that_waited_past_its_deadline_is_shown_failed_and_not_answered(
    app, client, as_user, model
):
    project_id = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    waited = question(QUESTION_DEADLINE * 2).model_copy(
        update={"project_id": project_id, "asked_at": datetime.now(UTC) - QUESTION_DEADLINE * 2}
    )
    app.state.questions.put(waited)

    shown = client.get(
        f"/projects/{project_id}/questions/{waited.id}", headers=as_user("alice")
    ).json()
    assert (shown["status"], shown["error"]) == ("failed", DEADLINE_PASSED)
    # Its invoke arrives at last: the worker reads it failed and does not answer it.
    got = app.state.question_runner.run({"project_id": project_id, "question_id": waited.id})
    assert got == {"status": "failed"} and model.calls == []


# A job that could not be started is failed at once, not left for its deadline.


class Refused:
    def start(self, *_):
        raise RuntimeError("throttled")

    compare = start

    def ticket(self):  # a document's place in the analysis queue is given; its job refused
        return 1


def test_a_document_analysis_that_cannot_start_is_failed_not_left_processing():
    from application.analysis.deadlines import START_FAILED
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
    from knoria_api.documents import _start

    documents = InMemoryDocumentRepository()
    uploaded = document("uploaded", timedelta(minutes=1))
    documents.put(uploaded)  # a document is started from what is stored

    with pytest.raises(RuntimeError):
        _start(documents, Refused(), uploaded, InMemoryKnowledgeRepository())

    stored = documents.get("p", "document-1")
    assert (stored.status, stored.error) == ("failed", START_FAILED)


def test_a_csv_import_that_cannot_start_is_failed_with_the_tables_it_was_importing():
    from application.analysis.deadlines import START_FAILED
    from application.projects.file_sources import start_import

    sources = InMemorySourceRepository()
    importing = csv_source("importing", timedelta(0), [table("sales", "importing")])

    with pytest.raises(RuntimeError):
        start_import(sources, Refused(), importing)

    stored = sources.get("p", "source-1")
    assert (stored.status, stored.last_error) == ("failed", START_FAILED)
    assert [t.status for t in stored.config.tables] == ["failed"]


def test_an_analysis_that_cannot_start_says_so_by_its_code():
    from application.analysis.deadlines import START_FAILED

    runs = InMemoryAnalysisRepository()
    now = datetime.now(UTC)
    source = csv_source("ready", timedelta(0)).model_copy(
        update={"capture": CaptureSummary(captured_at=now, table_count=1, catalog_key="k")}
    )

    with pytest.raises(RuntimeError):
        start_run(runs, Refused(), source, 1)

    [stored] = runs.list("p", "source-1")
    assert (stored.status, stored.error) == ("failed", START_FAILED)


def test_a_question_and_a_comparison_that_cannot_start_are_failed(app, client, as_user):
    from application.analysis.deadlines import START_FAILED

    project_id = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    answered = question(timedelta(0)).model_copy(
        update={
            "project_id": project_id,
            "asked_at": datetime.now(UTC),
            "status": "answered",
            "finished_at": datetime.now(UTC),
        }
    )
    app.state.questions.put(answered)
    app.state.question_starter = Refused()

    with pytest.raises(RuntimeError):
        client.post(
            f"/projects/{project_id}/questions/{answered.id}/compare", headers=as_user("alice")
        )
    stored = app.state.questions.get(project_id, answered.id)
    assert (stored.status, stored.ontop.status, stored.ontop.message) == (
        "answered",
        "failed",
        START_FAILED,
    )


def test_a_question_that_cannot_start_is_failed_unless_a_worker_has_it_already():
    """One begun ahead of its question (questions.ahead) may have taken it by the time the
    question's own will not start: it is answered, not failed."""
    from application.analysis.deadlines import START_FAILED
    from knoria_api.questions import _start

    questions = InMemoryQuestionRepository()
    asked = question(timedelta(0))
    questions.put(asked)
    with pytest.raises(RuntimeError):
        _start(questions, Refused(), asked)
    failed = questions.get("p", asked.id)
    assert (failed.status, failed.error) == ("failed", START_FAILED)

    from application.questions.question_store import claim

    taken = question(timedelta(0)).model_copy(update={"id": "question-2"})
    questions.put(taken)
    assert claim(questions, "p", taken.id, timedelta(minutes=5))
    assert _start(questions, Refused(), taken).status == "running"
    expired = question(timedelta(0), started_at=NOW).model_copy(update={"id": "question-3"})
    questions.put(expired)
    with pytest.raises(RuntimeError):
        _start(questions, Refused(), expired)
    ended = question(timedelta(0)).model_copy(update={"id": "question-4", "status": "cancelled"})
    questions.put(ended)
    assert _start(questions, Refused(), ended).status == "cancelled"


def test_a_failed_import_fails_the_run_it_made_that_never_began():
    from application.analysis.deadlines import START_FAILED
    from application.artifacts import InMemoryArtifactStore
    from application.projects.csv_import import CsvImportPipeline

    sources = InMemorySourceRepository()
    runs = InMemoryAnalysisRepository()
    finalized = datetime.now(UTC)
    sources.put(csv_source("ready", timedelta(0)).model_copy(update={"updated_at": finalized}))
    earlier = run(timedelta(0), status="succeeded", stage="done").model_copy(
        update={"id": "run-0", "source_id": "source-1", "started_at": finalized - SECOND}
    )
    made = run(timedelta(0), stage="queued").model_copy(
        update={"source_id": "source-1", "started_at": finalized}
    )
    for r in (earlier, made):
        runs.put(r)
    pipeline = CsvImportPipeline(sources, None, None, InMemoryArtifactStore(), runs, 1)

    pipeline.fail({"project_id": "p", "source_id": "source-1", "error": {"Cause": "x"}})

    assert runs.get("p", "run-1").status == "failed"
    assert runs.get("p", "run-1").error == START_FAILED
    assert runs.get("p", "run-0") == earlier


def test_a_project_whose_erasure_cannot_start_is_its_owners_again(app, client, as_user):
    from botocore.exceptions import ClientError, ReadTimeoutError

    from application.projects.access import Role
    from core.query.firewall import DataScope

    projects = app.state.projects
    project_id = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    projects.add_member(project_id, "vera", Role.VIEWER)
    projects.set_scope(project_id, "vera", DataScope(tables=frozenset({"d.t"})))
    before = projects.members(project_id)

    def refused(status: int):
        class Refused:
            def start(self, _):
                raise ClientError(
                    {
                        "Error": {"Code": "TooManyRequestsException"},
                        "ResponseMetadata": {"HTTPStatusCode": status},
                    },
                    "Invoke",
                )

        return Refused()

    def delete():
        return client.request(
            "DELETE", f"/projects/{project_id}", json={"confirm": "p"}, headers=as_user("alice")
        )

    # Refused before it was delivered (4xx): the project is its owner's again.
    app.state.project_eraser = refused(429)
    assert delete().status_code == 503
    assert projects.members(project_id) == before and not projects.closed(project_id)

    # A partial reopen leaves it closed: the members return before it opens.
    add_member = projects.add_member

    def fails_on_vera(project, sub, role):
        if sub == "vera":
            raise RuntimeError("write failed")
        add_member(project, sub, role)

    projects.add_member = fails_on_vera
    with pytest.raises(RuntimeError):
        delete()
    assert projects.closed(project_id)
    projects.add_member = add_member
    projects.reopen(project_id, before)

    class TimedOut:
        def start(self, _):
            raise ReadTimeoutError(endpoint_url="lambda")

    # Perhaps delivered (a 5xx, a timeout): it stays closed, for the erasure that may run.
    for eraser, error in ((refused(503), ClientError), (TimedOut(), ReadTimeoutError)):
        app.state.project_eraser = eraser
        with pytest.raises(error):
            delete()
        assert projects.closed(project_id) and projects.members(project_id) == []
        projects.reopen(project_id, before)


def test_a_comparison_is_begun_once_and_not_at_all_after_its_deadline(app, monkeypatch):
    from knoria_worker import analysis_worker

    runner = app.state.question_runner
    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    stored = app.state.questions
    now = datetime.now(UTC)
    answered = question(timedelta(0)).model_copy(
        update={"asked_at": now - timedelta(hours=1), "status": "answered", "finished_at": now}
    )

    def compared(started_at):
        was = stored._repository.get("p", "question-1")  # written over as it is now
        asked = answered.model_copy(
            update={"ontop": OntopRun(status="running", started_at=started_at)}
        )
        stored.put(asked.at_rev(was.rev) if was else asked)
        return analysis_worker._compare({"project_id": "p", "question_id": "question-1"})

    # Waited in Lambda's queue past its deadline: not run, what is stored left as it was.
    waited = now - QUESTION_DEADLINE - SECOND
    assert compared(waited) == {"status": "failed"}
    assert stored._repository.get("p", "question-1").ontop.started_at == waited

    # Within it: begun now, its deadline counted from when the worker began it.
    asked = now - timedelta(minutes=10)
    compared(asked)
    ran = stored.get("p", "question-1").ontop
    assert ran.status == "failed" and ran.started_at > asked  # no Ontop here: it fails
    # Delivered again after it ended: not run again.
    assert analysis_worker._compare({"project_id": "p", "question_id": "question-1"}) == {
        "status": "failed"
    }
    assert stored.get("p", "question-1").ontop == ran


@pytest.mark.parametrize(
    "stored, record, settle, done",
    [
        (
            InMemoryQuestionRepository,
            lambda: question(QUESTION_DEADLINE + SECOND),
            "question",
            "answered",
        ),
        (InMemoryAnalysisRepository, lambda: run(PIPELINE_DEADLINE + SECOND), "run", "succeeded"),
        (
            InMemoryDocumentRepository,
            lambda: document("processing", PIPELINE_DEADLINE + SECOND, PIPELINE_DEADLINE + SECOND),
            "document",
            "analyzed",
        ),
    ],
    ids=["question", "run", "document"],
)
def test_what_overdue_settles_is_kept_where_asked_and_a_late_result_is_not_taken_back(
    stored, record, settle, done, caplog
):
    import logging

    kept = stored()
    read = Overdue(kept, getattr(deadlines, settle), clock=lambda: NOW, keep=True)
    kept.put(record())
    assert read.get("p", record().id).status == "failed"
    assert kept.get("p", record().id).status == "failed"  # kept, as settled

    # Read past its deadline; its result is written before the write-back.
    kept.put(record().model_copy(update={"id": "late"}))
    caplog.set_level(logging.INFO, logger="application.analysis.deadlines")
    raw_get = kept.get

    def result_first(project_id, record_id):
        found = raw_get(project_id, record_id)
        if record_id == "late" and found.status != done:
            kept.put(found.model_copy(update={"status": done}))
        return found

    kept.get = result_first
    assert read.get("p", "late").status == "failed"  # what was read, settled
    kept.get = raw_get
    assert kept.get("p", "late").status == done  # the late result stays
    assert "overdue.raced" in caplog.text
