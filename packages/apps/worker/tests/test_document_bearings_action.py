"""The worker's `document_bearings` action: what a published document's rules bear on, read in
an invocation of its own (application/documents/statement_bearings.py), the next round started
when time ran out with some left, up to ROUNDS; and a publish told what is left of its own,
which its calculations and the start of this end within."""

from types import SimpleNamespace

import pytest

from application.documents.statement_bearings import ROUNDS
from knoria_worker import analysis_worker

CONTEXT = SimpleNamespace(get_remaining_time_in_millis=lambda: 321_000)


@pytest.fixture
def started(monkeypatch) -> list[tuple[str, dict]]:
    """What the worker started, by function: the deployed worker itself."""
    found: list[tuple[str, dict]] = []
    monkeypatch.setattr(analysis_worker, "project_open", lambda _project: True)
    monkeypatch.setattr(analysis_worker, "start", lambda name, asked: found.append((name, asked)))
    settings = SimpleNamespace(question_function_name="worker")
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    return found


def documents(monkeypatch, done: dict, told: list) -> None:
    def bearings_round(project, document, remaining_s):
        told.append((project, document, remaining_s()))
        return {"document": document, **done}

    held = SimpleNamespace(bearings_round=bearings_round)
    monkeypatch.setattr(analysis_worker, "_documents", lambda: held)


def test_a_round_that_ran_out_of_time_starts_the_next_until_the_last(monkeypatch, started):
    told: list = []
    documents(monkeypatch, {"more": True}, told)
    asked = {"action": "document_bearings", "project_id": "p", "document_id": "d"}
    done = analysis_worker._handle(dict(asked), CONTEXT)
    assert done == {"document": "d", "more": True} and told == [("p", "d", 321.0)]
    assert started == [("worker", {**asked, "round": 1})]
    analysis_worker._handle({**asked, "round": ROUNDS - 1}, CONTEXT)
    assert len(started) == 1


@pytest.mark.parametrize("done", [{"more": False}, {"skipped": "not analyzed"}])
def test_a_finished_round_starts_nothing(monkeypatch, started, done):
    documents(monkeypatch, done, [])
    asked = {"action": "document_bearings", "project_id": "p", "document_id": "d"}
    assert analysis_worker._handle(asked, CONTEXT) == {"document": "d", **done}
    assert started == []


def test_a_publish_starts_the_first_round_and_is_told_what_is_left_of_its_time(
    monkeypatch, started
):
    analysis_worker._start_bearings("p", "d")
    asked = {"action": "document_bearings", "project_id": "p", "document_id": "d", "round": 0}
    assert started == [("worker", asked)]
    told = []
    held = SimpleNamespace(publish=lambda event, remaining_s: told.append((event, remaining_s())))
    monkeypatch.setattr(analysis_worker, "_documents", lambda: held)
    event = {"project_id": "p", "document_id": "d", "version": 2}
    analysis_worker._handle({"action": "document_publish", **event}, CONTEXT)
    assert told == [(event, 321.0)]
