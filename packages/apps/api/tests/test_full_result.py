"""A cut answer's whole result over HTTP (knoria_api/full_results.py): given to the one who asked
the question, while the answer itself is theirs to read, and to no one else; asked for twice it is
made once; and what there is no file of is said, not guessed."""

import csv
import io
import json
import sys
from base64 import b64decode
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from application.analysis import deadlines
from application.projects.access import Role
from application.questions import full_result
from core.analysis.athena import QueryResult, ScanStopped

sys.path.insert(0, str(Path(__file__).parent))
from test_questions import (
    answers_in_knowledge_ids,  # noqa: F401  (autouse: the fake model answers in ids)
    ask,
    by_tool,
    connected,
)

TABLE = "game_dw.sales_txn"
WHOLE = 1500


class Warehouse:
    """A table of WHOLE users: as many as a query asks for, or how many there are."""

    def __init__(self):
        self.sql: list[str] = []
        self.fails: Exception | None = None

    def __call__(self, source, consume, max_scanned_bytes=None, *, stop=None, **_):
        def query(sql):
            self.sql.append(sql)
            if self.fails is not None:
                raise self.fails
            if "COUNT(" in sql.upper():
                return QueryResult(["row_count"], [[str(WHOLE)]], 0, types=("bigint",))
            shown = 1001 if "LIMIT 1001" in sql else WHOLE
            rows = [[f"user {i:04d}, a"] for i in range(shown)]
            return QueryResult(["유저"], rows, 10, types=("varchar",))

        return query


@pytest.fixture
def warehouse_of(app):
    app.state.question_runner.query_factory = warehouse = Warehouse()
    return warehouse


class Asked:
    """The question of a viewer, vera, whose answer the screen cut, and its routes."""

    def __init__(self, app, client, as_user, project_id, model):
        self.app, self.client, self.as_user = app, client, as_user
        self.project_id = project_id
        by_tool(
            model,
            record_query={
                "answerable": False,
                "reason": "표현 못 함",
                "unsupported": "집계한 값을 다시 집계",
            },
            record_sql={
                "answerable": True,
                "sql": f'SELECT guid AS "유저" FROM {TABLE} ORDER BY 1',
            },
        )
        self.question = ask(client, project_id, as_user("vera"), "모든 유저").json()
        assert self.question["status"] == "answered", self.question
        assert len(self.question["answer"]["rows"]) == 1000
        assert self.question["answer"]["total_rows"] == WHOLE

    def _path(self, tail="/full-result"):
        return f"/projects/{self.project_id}/questions/{self.question['id']}{tail}"

    def ask(self, user="vera", columns=()):
        asked = {"columns": list(columns)}
        return self.client.post(self._path(), json=asked, headers=self.as_user(user))

    def state(self, user="vera"):
        return self.client.get(self._path(), headers=self.as_user(user))

    def stop(self, user="vera"):
        return self.client.delete(self._path(), headers=self.as_user(user))

    def kept(self):
        return self.app.state.questions.get(self.project_id, self.question["id"])

    def scope(self, **held):
        """vera is held to this from now on, its tables named as the knowledge names them."""
        said = json.dumps(held)
        for table in self.app.state.question_runner.snapshot(self.project_id).tables:
            said = said.replace(f"{table.database}.{table.name}", table.id)
        put = self.client.put(
            f"/projects/{self.project_id}/members/vera/scope",
            json=json.loads(said),
            headers=self.as_user("alice"),
        )
        assert put.status_code == 200, put.text


@pytest.fixture
def asked(app, client, as_user, model, warehouse_of):
    project_id = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    connected(client, project_id, as_user)
    for user, role in (("vera", Role.VIEWER), ("ed", Role.EDITOR)):
        app.state.projects.add_member(project_id, user, role)
    return Asked(app, client, as_user, project_id, model)


def test_the_one_who_asked_downloads_every_row_titled_as_their_screen_has_it(asked, warehouse_of):
    assert asked.state().json()["status"] == "none"
    warehouse_of.sql.clear()
    made = asked.ask(columns=["User"])
    assert made.status_code == 202, made.text
    said = made.json()
    assert (said["status"], said["rows"], said["filename"]) == ("ready", WHOLE, "모든 유저.csv")
    [ran] = warehouse_of.sql
    assert "LIMIT" not in ran

    text = b64decode(said["url"].partition("base64,")[2]).decode()
    head, *rows = csv.reader(io.StringIO(text.removeprefix("\ufeff")))
    assert head == ["User"] and rows == [[f"user {i:04d}, a"] for i in range(WHOLE)]
    assert rows[:1000] == asked.question["answer"]["rows"]

    # Pressed again, and looked at again: the same file, no query.
    assert asked.ask(columns=["User"]).json() == asked.state().json() == said
    assert len(warehouse_of.sql) == 1
    # The question as it is served says nothing of it.
    body = asked.client.get(asked._path(""), headers=asked.as_user("vera")).json()
    assert "full_result" not in body and body["answer"] == asked.question["answer"]


@pytest.mark.parametrize("user", ["alice", "ed", "stranger"])
def test_another_persons_question_is_not_there_to_download(asked, warehouse_of, user):
    """Not to the owner, who reads all of the data, nor to an editor: it is not theirs to read."""
    asked.ask()
    before, ran = asked.kept(), len(warehouse_of.sql)
    for answer in (asked.ask(user), asked.state(user), asked.stop(user)):
        assert answer.status_code == 404 and "url" not in answer.text
    assert asked.kept() == before and len(warehouse_of.sql) == ran


@pytest.mark.parametrize(
    "narrowed",
    [
        {"tables": []},
        {"tables": ["game_dw.user_mst"]},
        {"tables": [TABLE], "denied_columns": [f"{TABLE}.guid"]},
        {"rows": [{"table": TABLE, "column": "guid", "values": ["user 0001, a"]}]},
    ],
    ids=["no table", "another table", "column", "rows"],
)
@pytest.mark.parametrize("made", [False, True], ids=["not made", "made"])
def test_one_who_may_read_less_since_is_refused_it_as_the_answer_is(
    asked, warehouse_of, narrowed, made
):
    if made:
        assert asked.ask().json()["status"] == "ready"
    asked.scope(**narrowed)
    before, ran = asked.kept(), len(warehouse_of.sql)
    for answer in (asked.ask(), asked.state(), asked.stop()):
        assert answer.status_code == 403
        assert answer.json() == {"detail": "이 답이 읽은 데이터를 지금 권한으로는 볼 수 없습니다."}
    assert asked.kept() == before and len(warehouse_of.sql) == ran


def test_one_kept_to_some_tables_that_cover_the_answer_downloads_it(asked):
    first = asked.ask().json()
    # Read within all of the data: a file of that is not given to who reads some of it.
    asked.scope(tables=[TABLE])
    assert asked.state().json()["status"] == "none"
    again = asked.ask().json()
    assert (again["status"], again["rows"]) == ("ready", WHOLE)
    assert first["status"] == "ready"


def test_an_answer_withdrawn_since_gives_no_file_nor_one_made_before(asked, warehouse_of):
    assert asked.ask().json()["status"] == "ready"
    # The edition of the document it was read by is the project's no more.
    kept = asked.kept()
    read_by = {"document:guide#analysis-1/sales.guid": "edition-1"}
    answer = kept.answer.model_copy(update={"document_definitions": read_by})
    asked.app.state.questions.put(kept.model_copy(update={"answer": answer}))
    ran = len(warehouse_of.sql)
    for refused in (asked.ask(), asked.state(), asked.stop()):
        assert refused.status_code == 403 and "url" not in refused.text
    assert len(warehouse_of.sql) == ran


def test_what_no_file_is_made_of_is_said_and_costs_no_query(asked, warehouse_of):
    kept = asked.kept()
    ran = len(warehouse_of.sql)

    def with_answer(**changed):
        current = asked.kept()
        answer = kept.answer.model_copy(update=changed) if "status" not in changed else None
        asked.app.state.questions.put(
            current.model_copy(update={"answer": answer or kept.answer, **_status(changed)})
        )

    def _status(changed):
        return {"status": changed["status"]} if "status" in changed else {}

    with_answer(notes=[])
    assert (asked.ask().status_code, asked.ask().json()["detail"]) == (409, full_result.NOT_CUT)
    with_answer(total_rows=None)
    assert (asked.ask().status_code, asked.ask().json()["detail"]) == (409, full_result.UNPROVED)
    with_answer(status="failed")
    assert asked.ask().status_code == asked.state().status_code == 409
    with_answer(status="answered")
    # Titles that are not one to a column, or longer than any title.
    assert asked.ask(columns=["User", "Other"]).status_code == 422
    assert asked.ask(columns=["x" * 301]).status_code == 422
    assert len(warehouse_of.sql) == ran and asked.kept().full_result is None


def test_a_run_that_fails_says_why_and_may_be_asked_again(asked, warehouse_of):
    warehouse_of.fails = RuntimeError("SYNTAX_ERROR: column 'guid' of customer-lake")
    said = asked.ask().json()
    assert (said["status"], said["error"], said["url"]) == ("failed", full_result.FAILED, "")
    warehouse_of.fails = ScanStopped("past its cap", 10)
    assert asked.ask().json()["error"] == full_result.SCAN_STOPPED
    # The same again would cost the same: told, not run.
    ran = len(warehouse_of.sql)
    warehouse_of.fails = None
    assert asked.ask().json()["error"] == full_result.SCAN_STOPPED and len(warehouse_of.sql) == ran


class Elsewhere:
    """The worker: it was told, and has not begun."""

    def __init__(self, error=None):
        self.told, self.error = [], error

    def full_result(self, question):
        self.told.append(question.full_result.id)
        if self.error is not None:
            raise self.error


def test_while_it_is_made_elsewhere_it_is_running_once_and_may_be_stopped(asked, warehouse_of):
    asked.app.state.question_starter = worker = Elsewhere()
    ran = len(warehouse_of.sql)
    assert asked.ask().json()["status"] == asked.ask().json()["status"] == "running"
    assert asked.state().json() == {
        "status": "running",
        "rows": None,
        "size_bytes": None,
        "url": "",
        "filename": "",
        "error": "",
    }
    assert worker.told == [asked.kept().full_result.id] and len(warehouse_of.sql) == ran
    assert asked.stop().json()["status"] == asked.state().json()["status"] == "cancelled"
    # Stopped twice is stopped; asked for again is another run.
    assert asked.stop().json()["status"] == "cancelled"
    assert asked.ask().json()["status"] == "running" and len(worker.told) == 2


def test_a_worker_that_was_not_reached_or_ended_unsaid_is_a_failure_said(asked):
    asked.app.state.question_starter = worker = Elsewhere(RuntimeError("no such function"))
    said = asked.ask().json()
    assert (said["status"], said["error"]) == ("failed", deadlines.START_FAILED)
    worker.error = None
    assert asked.ask().json()["status"] == "running"
    # Its worker ended without a word: past its deadline it is failed, and may be asked for again.
    kept = asked.kept()
    late = datetime.now(UTC) - deadlines.QUESTION_DEADLINE - timedelta(minutes=1)
    overdue = kept.full_result.model_copy(update={"started_at": late})
    asked.app.state.questions.put(kept.model_copy(update={"full_result": overdue}))
    said = asked.state().json()
    assert (said["status"], said["error"]) == ("failed", deadlines.DEADLINE_PASSED)
    assert asked.ask().json()["status"] == "running" and len(worker.told) == 3
