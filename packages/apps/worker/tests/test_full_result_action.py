"""The worker's `full_result` action: every row of an answer the screen cut, handed from the
engine's result to the file one at a time, under the scan cap and the session of the one who asked
(application/questions/full_result.py)."""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
from full_result_world import ORDERS, ROWS, World, each_order, fill, rows_of, screens_own
from trino_duckdb import to_duckdb

from adapters.warehouse import analysis as warehouse
from adapters.warehouse.analysis import capped_query, scoped_query
from application.questions.question_runner import QuestionRunner
from application.questions.question_starters import full_result_event
from application.settings import Settings
from core.analysis.athena import QueryResult
from core.query.firewall import EVERYTHING, DataScope
from knoria_worker import analysis_worker

SCOPED = DataScope(tables=frozenset({ORDERS}))


@pytest.mark.parametrize("scope", [EVERYTHING, SCOPED], ids=["everything", "some tables"])
def test_the_rows_are_handed_from_the_engine_to_the_file(monkeypatch, scope):
    asked = []

    def hand_over(session, target, sql, rows, **within):
        """The engine's own result, a row at a time (adapters.warehouse.athena.hand_over)."""
        asked.append((session, sql, within["max_scanned_bytes"], within["stopped"]()))
        found = db.execute(to_duckdb(sql))
        names, types = zip(*((c[0], str(c[1]).lower()) for c in found.description), strict=True)
        rows.begin(list(names), types)
        while (row := found.fetchone()) is not None:
            rows.take([None if v is None else str(v) for v in row])
        return QueryResult(list(names), [], 4_096, types=types)

    settings = Settings(auth_mode="dev", artifact_bucket="kept", question_scan_limit_bytes=5_000)
    limit = settings.question_scan_limit_bytes
    with duckdb.connect(config={"threads": 1}) as db:
        fill(db)
        world = World(db)
        world.scope = scope
        made = world.answered(each_order())
        world.kept(made)
        question, _ = world.ask()

        # As the worker assembles its runner: Athena's own queries, those of one held to some
        # tables in a session held to them too.
        world.runner.query_factory = capped_query(limit)
        world.runner.scoped_query = scoped_query(limit)
        monkeypatch.setattr(QuestionRunner, "policy_for", lambda _self, _source, tables: tables)
        monkeypatch.setattr(warehouse, "_session", lambda _source, policy: policy)
        monkeypatch.setattr(warehouse, "get_settings", lambda: settings)
        monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
        monkeypatch.setattr(warehouse, "hand_over", hand_over)
        monkeypatch.setattr(warehouse, "run_query", lambda *_a, **_k: pytest.fail("rows held"))
        monkeypatch.setattr(analysis_worker, "project_open", lambda _project: True)
        monkeypatch.setattr(analysis_worker, "_questions", lambda: world.runner)
        monkeypatch.setattr(analysis_worker, "S3FullResultFiles", {"kept": world.files}.__getitem__)

        event = {"action": "full_result", **full_result_event(question)}
        assert analysis_worker.handler(event, None) == {"status": "ready"}
        # Delivered twice, it is made once.
        assert analysis_worker.handler(event, None) == {"status": "skipped"}

    [(session, sql, most, stopped)] = asked
    assert session == (None if scope == EVERYTHING else {ORDERS}) and "LIMIT" not in sql
    assert most == limit and stopped is False
    kept = world.questions.get("p", "q").full_result
    assert (kept.status, kept.rows, kept.billed_bytes) == ("ready", ROWS, 4_096)
    text = world.text(kept)
    assert text.startswith(screens_own(made) + "\n") and len(rows_of(text)[1]) == ROWS


def test_nothing_is_made_for_a_project_its_owner_deleted(monkeypatch):
    monkeypatch.setattr(analysis_worker, "project_open", lambda _project: False)
    monkeypatch.setattr(analysis_worker, "_questions", lambda: pytest.fail("read"))
    event = {"action": "full_result", "project_id": "p", "question_id": "q", "run": "full-1"}
    assert analysis_worker.handler(event, None) == {"skipped": "project.deleted"}
