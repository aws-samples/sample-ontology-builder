"""knoria_ops fallthroughs: why the QuerySpec did not answer, from the stored questions,
counted by refusal code and then shape, ids to look at. It replaces the plan shadow's
report (5b, 2026-10-07): what to plan next is read from the fall-throughs."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from knoria_api.question_store import Question
from knoria_core.query.answer import Answer
from knoria_core.query.path import Fallthrough

sys.path.insert(0, str(Path(__file__).parents[4] / "scripts"))
try:
    import knoria_ops
finally:
    sys.path.pop(0)

NOW = datetime(2026, 10, 7, 12, tzinfo=UTC)


def _asked(n: int, *fell: Fallthrough) -> Question:
    return Question(
        id=f"q{n}",
        project_id="p",
        question="?",
        asked_by="u",
        asked_at=NOW - timedelta(hours=n),
        status="answered",
        answer=Answer(question="?", status="answered", knowledge_version=1, fallthrough=list(fell)),
    )


def _fell(code: str, shape: str = "", engine: str = "queryspec") -> Fallthrough:
    return Fallthrough(engine=engine, kind="compile", reason="r", code=code, shape=shape)


STORED = [
    _asked(1, _fell("plan.unplanned", "measures[0].gap")),
    _asked(2, _fell("plan.unplanned", "measures[0].gap"), _fell("x", engine="ontop")),
    _asked(3, _fell("plan.unplanned", "over")),
    _asked(4, _fell("plan.crash")),
    _asked(5, _fell("rows_in.tie")),
    _asked(6),
]


def test_the_plan_s_fall_throughs_are_counted_by_code_then_place_with_ids(monkeypatch, capsys):
    asked = []

    def stored(project, since):
        asked.append((project, since))
        return STORED

    monkeypatch.setattr(knoria_ops, "asked_questions", stored)
    monkeypatch.setattr(knoria_ops.time, "time", lambda: NOW.timestamp())
    monkeypatch.setattr(sys, "argv", ["knoria_ops", "fallthroughs", "p", "--code", "plan.*"])
    knoria_ops.main()
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "4 of 6 questions since 7d were passed on"
    groups = [line.split("(")[0].split() for line in out if not line.startswith("        ")]
    assert groups[1:] == [
        ["2", "compile", "plan.unplanned", "measures[0].gap"],
        ["1", "compile", "plan.crash", "-"],
        ["1", "compile", "plan.unplanned", "over"],
    ]
    assert "        q1  ?" in out
    # Seven days back by default, of the project named.
    assert asked == [("p", int((NOW - timedelta(days=7)).timestamp() * 1000))]


def test_every_code_by_default_and_every_project_when_none_is_named(monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(
        knoria_ops, "asked_questions", lambda project, since: asked.append(project) or STORED
    )
    monkeypatch.setattr(sys, "argv", ["knoria_ops", "fallthroughs", "--since", "24h"])
    knoria_ops.main()
    out = capsys.readouterr().out
    assert asked == [None] and "5 of 6" in out and "rows_in.tie" in out
    monkeypatch.setattr(sys, "argv", ["knoria_ops", "fallthroughs", "--code", "cost.*"])
    knoria_ops.main()
    assert capsys.readouterr().out.strip() == "0 of 6 questions since 7d were passed on"


def test_since_reads_days_hours_or_a_time():
    now = NOW.timestamp()
    assert knoria_ops.since_ms("2d", now) == int((now - 2 * 86400) * 1000)
    assert knoria_ops.since_ms("6h", now) == int((now - 6 * 3600) * 1000)
    assert knoria_ops.since_ms("2026-10-07T00:00:00+00:00", now) == int(
        datetime(2026, 10, 7, tzinfo=UTC).timestamp() * 1000
    )
