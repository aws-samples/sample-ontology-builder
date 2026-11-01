"""The runner owns reuse; different model/scope/catalog views keep separate entries."""

import sys
from pathlib import Path

from application.questions.question_runner import QuestionRunner
from core.query.answer import Answer
from core.query.firewall import DataScope

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_linking import KNOWLEDGE
from test_table_pick_cache import Choosing


def prepared(monkeypatch, client):
    import application.questions.question_runner as module

    runner = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=None,
        model_id="one",
        models=("one", "two"),
        model_client=lambda: client,
        query_factory=lambda *_: None,
    )
    runner._kept_newest = lambda *_: {}
    runner._measure_on_demand = lambda *_: None
    runner.sql_runner = lambda *_: None
    monkeypatch.setattr(module.linking, "needed", lambda *_: True)
    monkeypatch.setattr(module, "early_choice", lambda *_: None)
    monkeypatch.setattr(module, "early_missing", lambda *_: None)
    answers = []

    def fresh_answer(text, known, **_):
        answers.append(text)
        return Answer(
            question=text,
            status="answered",
            knowledge_version=known.version,
            message=f"fresh answer {len(answers)}",
        )

    monkeypatch.setattr(module, "answer", fresh_answer)
    return runner, answers


def test_runner_copies_share_cache_without_crossing_model_or_permission_boundaries(monkeypatch):
    client = Choosing()
    runner, answers = prepared(monkeypatch, client)
    assert runner.ask("project", "count sales", KNOWLEDGE).message == "fresh answer 1"
    assert runner.ask("project", "count sales", KNOWLEDGE).message == "fresh answer 2"
    assert len(answers) == 2
    assert len(client.calls) == 1
    alternate = runner.with_model("two")
    assert alternate.table_pick_cache is runner.table_pick_cache
    alternate.ask("project", "count sales", KNOWLEDGE)
    runner.ask(
        "project",
        "count sales",
        KNOWLEDGE,
        scope=DataScope(denied_columns=frozenset({"dw.sales.amt"})),
    )
    assert len(client.calls) == 3
    # A different runner gets its own cache even when the provider object is shared.
    independent, _ = prepared(monkeypatch, client)
    assert independent.table_pick_cache is not runner.table_pick_cache
    independent.ask("project", "count sales", KNOWLEDGE)
    assert len(client.calls) == 4


def test_disabling_injected_cache_keeps_every_model_selection_call(monkeypatch):
    client = Choosing()
    runner, _ = prepared(monkeypatch, client)
    runner.table_pick_cache = None
    runner.ask("project", "count sales", KNOWLEDGE)
    runner.ask("project", "count sales", KNOWLEDGE)
    assert len(client.calls) == 2
