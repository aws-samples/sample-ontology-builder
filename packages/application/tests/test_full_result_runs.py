"""One run at a time makes the file of an answer's whole result, and says how it ended
(application/questions/full_result.py): asked for twice it is made once, stopped its query is
stopped with it, failed it says why in words of its own, and no file is left that none is given."""

import json
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from full_result_world import (
    ROWS,
    World,
    by,
    each_order,
    figure,
    fill,
    rows_of,
)

from application.analysis import deadlines
from application.questions import full_result
from application.questions.conversation_deletion import _running
from application.questions.question_starters import (
    BackgroundQuestionStarter,
    InlineQuestionStarter,
    full_result_event,
)
from application.questions.question_store import read_stored, stored_json
from core.analysis.athena import (
    QueryFailed,
    QueryResult,
    QueryTimedOut,
    QueryTruncated,
    ScanStopped,
)
from core.query.data_availability import DataUnavailable
from core.query.firewall import EVERYTHING
from core.stopping import Cancelled


@pytest.fixture
def world():
    with duckdb.connect(config={"threads": 1}) as db:
        fill(db)
        made = World(db)
        made.kept(made.answered(each_order()))
        yield made


def told(world, now=None):
    """What the one who asked is told of it."""
    return full_result.state_of(world.questions.get("p", "q"), world.scope, world.files, now)


def test_asked_for_again_while_it_runs_or_within_the_hour_it_is_made_once(world):
    assert told(world).status == "none"
    first, new = world.ask()
    assert new and told(world).status == "running"
    assert world.ask() == (world.questions.get("p", "q"), False)

    assert world.run(first).status == "ready"
    ready = told(world)
    assert (ready.status, ready.rows) == ("ready", ROWS)
    assert ready.filename == "Each order.csv" and ready.url.startswith("data:text/csv")
    assert len(world.asked) == 1
    again, new = world.ask()
    assert not new and again.full_result.id == first.full_result.id
    assert told(world) == ready

    # The hour over, the address is given no longer, and the data is asked anew.
    later = datetime.now(UTC) + full_result.KEPT
    assert told(world, later).status == "none"
    second, new = world.ask(now=later)
    assert new and world.run(second).status == "ready"
    assert len(world.files.items) == 1 and second.full_result.id in next(iter(world.files.items))


def test_other_titles_are_another_file(world):
    first = world.made()
    question, new = world.ask(["a", "b", "c", "d", "e", "f"])
    assert new
    second = world.text(world.run(question))
    assert rows_of(second)[0] == ["a", "b", "c", "d", "e", "f"]
    assert rows_of(second)[1] == rows_of(first)[1]
    # The answer's own titles said are the answer's own.
    question, new = world.ask(question.answer.columns)
    assert new and question.full_result.titles == []


def test_one_event_delivered_twice_is_run_once(world):
    question, _ = world.ask()
    event = full_result_event(question)
    assert world.making.run(event) == {"status": "ready"}
    kept = world.questions.get("p", "q")
    ran = len(world.asked)
    assert world.making.run(event) == {"status": "skipped"}
    assert world.making.run({**event, "run": "another"}) == {"status": "skipped"}
    assert world.making.run({**event, "question_id": "gone"}) == {"status": "skipped"}
    assert len(world.asked) == ran and world.questions.get("p", "q") == kept


def test_one_event_delivered_again_while_it_runs_is_not_run_beside_it(world):
    question, _ = world.ask()
    event = full_result_event(question)
    world.asked.clear()
    again = []
    world.before = lambda *_: again.append(world.making.run(event)) if not again else None
    assert world.making.run(event) == {"status": "ready"}
    assert again == [{"status": "skipped"}] and len(world.asked) == 1


def test_one_asked_for_anew_while_it_runs_keeps_the_newer_file(world):
    first, _ = world.ask()
    newer = []

    def asked_anew(_sql, _stop):
        if not newer:
            question, new = world.ask(["a", "b", "c", "d", "e", "f"])
            assert new
            newer.append(question)
            world.making.run(full_result_event(question))

    world.before = asked_anew
    world.making.run(full_result_event(first))
    kept = world.questions.get("p", "q").full_result
    assert kept.id == newer[0].full_result.id and kept.status == "ready"
    # The first one's was stored after, and is given to no one.
    assert rows_of(world.text(kept))[0] == ["a", "b", "c", "d", "e", "f"]


def test_stopped_before_it_begins_it_reads_nothing(world):
    question, _ = world.ask()
    stopped = full_result.stop(world.questions, question)
    assert stopped.full_result.status == told(world).status == "cancelled"
    assert world.run(question).status == "cancelled"
    assert world.asked == [] and world.files.items == {}
    # Asked for again at once, it is made.
    assert len(rows_of(world.made())[1]) == ROWS


def test_stopped_while_it_reads_its_query_is_stopped_and_its_scan_kept(world):
    question, _ = world.ask()

    def stops(_sql, stop):
        assert not stop.requested()
        full_result.stop(world.questions, question)
        assert told(world).status == "cancelled"
        # As the engine's own runner does at its next look.
        assert stop.requested()
        raise Cancelled(700, billing_known=True)

    world.before = stops
    result = world.run(question)
    assert (result.status, result.billed_bytes, result.error) == ("cancelled", 700, "")
    assert world.files.items == {}


def test_stopped_once_the_file_is_stored_it_is_not_left_behind(world):
    question, _ = world.ask()
    put = world.files.put

    def stored(key, file):
        put(key, file)
        full_result.stop(world.questions, question)

    world.files.put = stored
    result = world.run(question)
    assert result.status == "cancelled" and result.billed_bytes == 100
    assert world.files.items == {}
    # One already made is not undone by a stop that comes late.
    world.files.put = put
    world.made()
    before = world.questions.get("p", "q")
    assert full_result.stop(world.questions, before).full_result.status == "ready"


def test_a_question_deleted_while_its_file_is_made_leaves_none(world):
    question, _ = world.ask()

    def deleted(_sql, _stop):
        world.questions._questions.clear()

    world.before = deleted
    assert world.making.run(full_result_event(question)) == {"status": "ready"}
    assert world.files.items == {}


@pytest.mark.parametrize(
    ("error", "said", "billed"),
    [
        (ScanStopped("scanned past its cap", 9_000), full_result.SCAN_STOPPED, 9_000),
        (QueryTimedOut("over 600s", scanned_bytes=50), full_result.TIMED_OUT, 50),
        # Turned away by the engine, at its time or before: another try may pass.
        (QueryTimedOut("over 600s", transient=True), full_result.FAILED, 0),
        (QueryFailed("SYNTAX_ERROR: column 'secret_name' ..."), full_result.FAILED, 0),
        (QueryTruncated("cut at 1000 rows"), full_result.FAILED, 0),
        (DataUnavailable("empty", "2026-01-01"), full_result.NOT_READABLE, 0),
        (RuntimeError("no such bucket"), full_result.FAILED, 0),
    ],
)
def test_a_run_that_fails_says_why_in_words_of_its_own(world, caplog, error, said, billed):
    question, _ = world.ask()

    def fails(_sql, _stop):
        raise error

    world.before = fails
    with caplog.at_level(logging.INFO):
        result = world.run(question)
    assert (result.status, result.error, result.billed_bytes) == ("failed", said, billed)
    assert (told(world).status, told(world).error, told(world).url) == ("failed", said, "")
    assert world.files.items == {}
    # Not what the engine said of the data, which may name what its asker may not see.
    [ended] = [r.message for r in caplog.records if r.message.startswith("full_result.ended")]
    logged = json.loads(ended.removeprefix("full_result.ended "))
    assert logged["status"] == "failed" and f"[{logged['code']}]" == said.split(" ")[0]
    assert "secret_name" not in "".join(r.message for r in caplog.records)


@pytest.mark.parametrize(
    ("error", "again"),
    [
        (ScanStopped("scanned past its cap", 9_000), False),
        (QueryTimedOut("over 600s"), False),
        (QueryFailed("fails for now"), True),
    ],
)
def test_a_failure_that_would_only_cost_the_same_is_told_again_for_an_hour(world, error, again):
    question, _ = world.ask()

    def fails(_sql, _stop):
        raise error

    world.before = fails
    world.run(question)
    if not again:
        assert world.ask()[1] is False and told(world).status == "failed"
        assert world.ask(now=datetime.now(UTC) + full_result.KEPT)[1] is True
    else:
        assert world.ask()[1] is True and told(world).status == "running"


@pytest.mark.parametrize(
    ("limit", "value"), [("ROWS_MOST", ROWS - 1), ("BYTES_MOST", 50_000)], ids=["rows", "bytes"]
)
def test_more_than_a_file_holds_is_no_file(world, monkeypatch, limit, value):
    question, _ = world.ask()
    monkeypatch.setattr(full_result, limit, value)
    result = world.run(question)
    assert (result.status, result.error) == ("failed", full_result.TOO_LARGE)
    # The query ran to its end all the same, and is billed.
    assert world.files.items == {} and result.billed_bytes == 100
    monkeypatch.setattr(full_result, limit, ROWS if limit == "ROWS_MOST" else 1 << 20)
    world.questions.put(world.questions.get("p", "q").model_copy(update={"full_result": None}))
    assert len(rows_of(world.made())[1]) == ROWS


def test_reading_that_outlasts_the_workers_time_ends_before_it(world, monkeypatch):
    question, _ = world.ask()
    monkeypatch.setattr(full_result, "READING_S", -1.0)
    result = world.run(question)
    assert (result.status, result.error) == ("failed", full_result.TIMED_OUT)
    assert world.files.items == {} and result.billed_bytes == 100


def test_columns_the_engine_names_otherwise_than_its_sql_says_make_no_file(world):
    question, _ = world.ask()
    warehouse = world.runner.query_factory

    def renamed(*asked, **options):
        query = warehouse(*asked, **options)

        def run(sql):
            found = query(sql)
            return QueryResult([*found.columns[:-1], "m9"], found.rows, 100, types=found.types)

        return run

    world.runner.query_factory = renamed
    result = world.run(question)
    assert (result.status, result.error) == ("failed", full_result.UNLIKE)
    assert world.files.items == {} and result.billed_bytes == 100


def test_a_run_left_running_past_its_time_is_failed_and_may_be_asked_again(world):
    question, _ = world.ask()
    assert deadlines.question(question, datetime.now(UTC)) == question
    late = datetime.now(UTC) + deadlines.QUESTION_DEADLINE + timedelta(seconds=1)
    overdue = deadlines.question(question, late)
    assert overdue.full_result.status == "failed"
    assert overdue.full_result.error == deadlines.DEADLINE_PASSED
    # The answer it is of is untouched.
    assert overdue.status == "answered" and overdue.answer == question.answer
    world.questions.put(overdue)
    _, new = world.ask()
    assert new is True


def test_one_that_could_not_be_started_says_so(world):
    question, _ = world.ask()
    full_result.not_started(world.questions, question, deadlines.START_FAILED)
    assert (told(world).status, told(world).error) == ("failed", deadlines.START_FAILED)
    _, new = world.ask()
    assert new is True


def test_the_record_is_kept_with_the_question_and_never_served_with_it(world):
    question, _ = world.ask(["a", "b", "c", "d", "e", "f"])
    world.run(question)
    kept = world.questions.get("p", "q")
    assert read_stored(stored_json(kept)).full_result == kept.full_result
    served = kept.model_dump(mode="json")
    assert "full_result" not in served and kept.full_result.id not in json.dumps(served)
    # A question that never had one is stored as it was.
    bare = kept.model_copy(update={"full_result": None})
    assert "full_result" not in json.loads(stored_json(bare))


def test_a_conversation_is_not_deleted_while_one_is_made(world):
    question, _ = world.ask()
    assert _running(question)
    world.run(question)
    assert not _running(world.questions.get("p", "q"))


@pytest.mark.parametrize("starter", [InlineQuestionStarter, BackgroundQuestionStarter])
def test_with_no_worker_it_is_made_in_the_process(world, starter):
    question, _ = world.ask()
    started = starter(world.runner, full_results=world.making)
    started.full_result(question)
    if starter is BackgroundQuestionStarter:
        started._pool.shutdown(wait=True)
    assert told(world).status == "ready"
    with pytest.raises(LookupError):
        InlineQuestionStarter(world.runner).full_result(question)


def test_a_long_questions_file_is_named_by_its_first_words(world):
    kept = world.questions.get("p", "q")
    world.questions.put(kept.model_copy(update={"question": " 모든 주문의 금액을 보여 줘" * 9}))
    world.made()
    assert told(world).filename == (" 모든 주문의 금액을 보여 줘" * 9)[:40].strip() + ".csv"


def test_two_figures_alike_are_each_their_own_column(world):
    twice = each_order(
        dimensions=[by("id", "Order")],
        measures=[figure("serial", "max", "Newest"), figure("serial", "min", "Oldest")],
    )
    world.kept(world.answered(twice))
    head, rows = rows_of(world.made())
    assert head == ["Order", "Newest", "Oldest"] and all(row[1] == row[2] for row in rows)
    assert world.scope == EVERYTHING
