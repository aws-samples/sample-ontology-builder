"""A question's time read from its traces: each moment counted once, and when its answer
was in hand, checked, chosen and kept."""

import json
import sys
import threading
from pathlib import Path

import pytest

from application.questions.question_runner import QuestionRunner
from application.questions.timeline import timeline
from core.analysis.athena import QueryResult
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer

sys.path.insert(0, str(Path(__file__).parent))
from test_spend_on_any_exit import beside, world


def trace(*spans, wall=0.0, started="2026-12-22T00:00:00+00:00", question="q-1"):
    """A kept trace of `spans`: (id, parent, kind, start s, end s, its attributes)."""
    kept = [
        {
            "id": i,
            "parent_id": parent,
            "kind": kind,
            "start_ms": start * 1000,
            "status": "running" if end is None else "completed",
            **({} if end is None else {"elapsed_ms": (end - start) * 1000}),
            **attributes,
        }
        for i, parent, kind, start, end, attributes in spans
    ]
    return {"started_at": started, "wall_ms": wall * 1000, "question_id": question, "spans": kept}


# The QuerySpec could not write it; Ontop answered at 8 s, read over by 9 s, while the model
# still wrote SQL (to 25 s) and ran it (to 30 s). Kept before instants were marked.
WAITED = (
    ("q", None, "question", 0, 31, {"outcome": "answered"}),
    ("k", "q", "knowledge.prepare", 0, 1, {}),
    (
        "a",
        "q",
        "attempt",
        1,
        30,
        {"attempt": 1, "outcome": "answered", "failures": [{"path": "queryspec"}]},
    ),
    ("p1", "a", "path", 1, 5, {"path": "queryspec"}),
    ("m1", "p1", "model", 1, 5, {"purpose": "record_query"}),
    ("p2", "a", "path", 5, 8, {"path": "ontop"}),
    ("m2", "p2", "model", 5, 7, {"purpose": "record_sparql"}),
    ("s2", "p2", "sql", 7, 8, {"scanned_bytes": 10}),
    ("p3", "a", "path", 5, 30, {"path": "direct"}),
    ("m3", "p3", "model", 5, 25, {"purpose": "record_sql", "usage": {"outputTokens": 900}}),
    ("s3", "p3", "sql", 25, 30, {"scanned_bytes": 90}),
    ("e3", "s3", "sql.engine", 25, 30, {"engine_statistics": {"QueryQueueTimeInMillis": 400}}),
    ("m4", "a", "model", 8, 9, {"purpose": "record_review"}),
)


def test_each_moment_is_counted_once_and_the_parts_add_up_to_the_whole():
    line = timeline([trace(*WAITED, wall=31)])

    assert line.doing == {
        "model": 23_000.0,  # 1 to 25 s, but for the second a query ran beside it
        "sql": 5_000.0,
        "search": 1_000.0,
        "model+sql": 1_000.0,
        "code": 1_000.0,
    }
    assert sum(line.doing.values()) == line.wall_ms == 31_000


def test_an_answer_held_for_a_path_nobody_reads_is_said_so():
    [question] = timeline([trace(*WAITED, wall=31)]).questions

    assert [(p.path, p.start_ms, p.end_ms) for p in question.paths] == [
        ("queryspec", 1_000, 5_000),
        ("ontop", 5_000, 8_000),
        ("direct", 5_000, 30_000),
    ]
    assert question.together_ms == 3_000
    # In hand at 8 s, read over at 9: chosen only at 30, once the path beside it ended.
    assert (question.ready_ms, question.checked_ms) == (8_000, 9_000)
    assert (question.chosen_ms, question.kept_ms) == (30_000, 31_000)
    assert question.held_ms == 21_000


def test_the_marked_instants_are_the_answer_s_whatever_still_runs_beside_it():
    marked = (
        *WAITED,
        ("i1", "a", "answer.ready", 8, 8, {"path": "ontop"}),
        ("i2", "a", "answer.checked", 9, 9, {"path": "ontop"}),
        ("i3", "a", "answer.chosen", 9.1, 9.1, {"path": "ontop"}),
        ("i4", "q", "answer.kept", 9.2, 9.2, {}),
    )
    [question] = timeline([trace(*marked, wall=31)]).questions

    assert (question.chosen_ms, question.kept_ms) == (9_100, 9_200)
    assert question.paths_ended_ms == 30_000
    assert question.held_ms == pytest.approx(100)


def test_calls_and_queries_are_named_by_the_path_they_ran_for():
    line = timeline([trace(*WAITED, wall=31)])

    assert [(m.purpose, m.path) for m in line.model_calls] == [
        ("record_query", "queryspec"),
        ("record_sparql", "ontop"),
        ("record_sql", "direct"),
        ("record_review", ""),
    ]
    assert line.model_calls[2].output_tokens == 900
    # A query counted once, though its engine's own span lies within it.
    assert [(s.path, s.elapsed_ms, s.scanned_bytes, s.queued_ms) for s in line.queries] == [
        ("ontop", 1_000, 10, None),
        ("direct", 5_000, 90, 400),
    ]


def test_a_look_s_query_is_told_from_the_answer_s():
    looked = (
        ("q", None, "question", 0, 9, {}),
        ("p", "q", "path", 0, 9, {"path": "direct"}),
        ("l", "p", "look", 0, 2, {}),
        ("s1", "l", "sql", 0, 2, {}),
        ("s2", "p", "sql", 6, 9, {}),
    )
    assert [s.purpose for s in timeline([trace(*looked, wall=9)]).queries] == ["look", ""]


def test_a_turn_and_the_questions_it_asked_are_one_line():
    turn = trace(
        ("t", None, "agent", 0, 20, {}),
        ("t1", "t", "model_stream", 0, 2, {"purpose": "agent"}),
        ("t2", "t", "tool", 2, 15, {"tool": "ask"}),
        ("t3", "t", "model_stream", 15, 20, {"purpose": "agent"}),
        wall=20,
        question="turn",
    )
    asked = trace(
        ("q", None, "question", 0, 12, {"outcome": "answered"}),
        ("p", "q", "path", 1, 11, {"path": "queryspec", "outcome": "answered"}),
        ("m", "p", "model", 1, 9, {"purpose": "record_query"}),
        ("s", "p", "sql", 9, 11, {}),
        wall=12,
        started="2026-12-22T00:00:02.500+00:00",
    )
    line = timeline([asked, turn])

    assert line.wall_ms == 20_000
    [question] = line.questions
    assert (question.question_id, question.start_ms, question.end_ms) == ("q-1", 2_500, 14_500)
    assert (question.paths[0].start_ms, question.paths[0].outcome) == (3_500, "answered")
    assert line.doing == {"model": 15_000, "code": 3_000, "sql": 2_000}


def test_a_part_says_how_long_it_waited_for_its_turn():
    """Three calculations, two answered at once: the third began when the second ended, and
    the question took as long as the two one after the other."""

    def part(name, started, wall):
        kept = trace(
            ("q" + name, None, "question", 0, wall, {"outcome": "answered"}),
            ("m" + name, "q" + name, "model", 0, wall, {"purpose": "record_query"}),
            wall=wall,
            started=f"2026-12-22T00:00:{started:02d}+00:00",
            question=name,
        )
        return {**kept, "parent_question_id": "whole"}

    whole = trace(
        ("q", None, "question", 0, 10, {"outcome": "split"}),
        ("k", "q", "answer.kept", 9, 9, {}),
        wall=10,
        question="whole",
    )
    line = timeline([whole, part("a", 9, 30), part("b", 10, 20), part("c", 30, 40)])

    assert {q.question_id: q.waited_ms for q in line.questions} == {
        "whole": None,
        "a": 0,
        "b": 1_000,
        "c": 21_000,
    }
    assert line.wall_ms == 70_000


def test_a_question_asked_after_a_reply_waited_for_no_turn():
    # Its trace names the question replied to, which was not split.
    first = trace(("q", None, "question", 0, 5, {"outcome": "needs_clarification"}), wall=5)
    again = trace(
        ("r", None, "question", 0, 5, {"outcome": "answered"}),
        wall=5,
        started="2026-12-22T00:01:00+00:00",
        question="q-2",
    )
    line = timeline([first, {**again, "parent_question_id": "q-1"}])
    assert [q.waited_ms for q in line.questions] == [None, None]


def test_work_still_open_when_the_trace_was_kept():
    # A model call never answered lasted to the end; a preparation beside the question,
    # whose span never closed, says nothing of the question's time.
    left = (
        ("q", None, "question", 0, 10, {}),
        ("m", "q", "model", 6, None, {"purpose": "record_sql"}),
        ("k", "q", "knowledge.prepare", 2, None, {}),
    )
    assert timeline([trace(*left, wall=10)]).doing == {"code": 6_000, "model": 4_000}


def test_a_run_kept_while_a_path_runs_beside_it_says_so_in_its_own_trace(monkeypatch):
    """The trace a runner keeps, read: the answer reached its asker before the path beside
    it ended, held for nothing (question_runner, answer._Begun)."""
    begun, kept = threading.Event(), threading.Event()

    def factory(source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            if "COUNT" in sql:
                return QueryResult(["n"], [["2"]], 300, types=("bigint",))
            begun.set()
            kept.wait(timeout=5)
            threading.Event().wait(0.05)
            return QueryResult(["n"], [["1"]], 700, types=("bigint",))

        return query

    runner, questions, question = world(factory)
    monkeypatch.setattr(QuestionRunner, "later", beside(runner, begun))
    put = questions.put

    def putting(stored, *rest, **options):
        found = put(stored, *rest, **options)
        if stored.status == "answered":
            kept.set()
        return found

    monkeypatch.setattr(questions, "put", putting)
    runner.run({"project_id": "p", "question_id": question.id})

    [stored] = [json.loads(b) for k, b in runner.artifacts._items.items() if "/traces/" in k]
    [read] = timeline([stored]).questions
    assert {p.path: p.outcome for p in read.paths} == {
        "queryspec": "not_answerable",
        "ontop": "answered",
        "direct": "Cancelled",
    }
    assert read.ready_ms <= read.chosen_ms <= read.kept_ms < read.paths_ended_ms
    assert read.held_ms < 50


def test_a_path_that_answered_alone_is_held_for_nothing(monkeypatch):
    runner, _, question = world(lambda *_a, **_k: None)

    def paths(self, *_, **__):
        given = PathAnswer(
            status="answered", sql="SELECT 1", columns=["n"], column_types=["bigint"], rows=[["1"]]
        )
        return [AnswerPath("direct", lambda *_: given)]

    monkeypatch.setattr(QuestionRunner, "later", paths)
    runner.run({"project_id": "p", "question_id": question.id})

    [stored] = [json.loads(b) for k, b in runner.artifacts._items.items() if "/traces/" in k]
    [read] = timeline([stored]).questions
    assert (read.outcome, read.together_ms) == ("answered", 0)
    assert read.held_ms < 50
