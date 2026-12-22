"""`knoria_ops timeline`: a question's traces read as one line of time."""

import json
import sys
from pathlib import Path

import pytest

from application.tests.test_timeline import WAITED, trace

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import knoria_ops
finally:
    sys.path.pop(0)


def run(monkeypatch, capsys, *argv: str) -> str:
    monkeypatch.setattr(sys, "argv", ["knoria_ops", "timeline", *argv])
    knoria_ops.main()
    return capsys.readouterr().out


def test_a_kept_trace_is_said_in_seconds_and_adds_up(monkeypatch, capsys, tmp_path):
    kept = tmp_path / "trace.json"
    kept.write_text(json.dumps(trace(*WAITED, wall=31)))

    said = run(monkeypatch, capsys, "--traces", str(kept)).splitlines()

    assert said[0] == "31.0s = model 23.0 + sql 5.0 + search 1.0 + model+sql 1.0 + code 1.0"
    assert said[2] == "  ready 8.0  checked 9.0  chosen 30.0  kept 31.0  paths ended 30.0"
    assert said[3] == "  two paths at once 3.0  held for a path nobody read 21.0"
    assert any("direct" in line and "queued 0.4" in line for line in said)
    # The same, whole, for a program to read.
    whole = json.loads(run(monkeypatch, capsys, "--traces", str(kept), "--json"))
    assert whole["questions"][0]["held_ms"] == 21_000


def test_a_turn_is_read_with_every_question_it_asked(monkeypatch, capsys):
    from types import SimpleNamespace

    import boto3

    from adapters.persistence import artifacts, question_store

    turn = trace(("t", None, "agent", 0, 40, {}), wall=40, question="turn-1")
    asked = trace(*WAITED, wall=31, started="2026-12-22T00:00:05+00:00")
    under = "projects/p/questions/{}/traces/1.json"
    stored = {
        under.format("turn-1"): json.dumps(turn | {"conversation_id": "c"}),
        under.format("q-1"): json.dumps(asked),
    }

    class Pages:
        def paginate(self, Bucket, Prefix):
            assert Bucket == "bucket"
            return [{"Contents": [{"Key": k} for k in stored if k.startswith(Prefix)]}, {}]

    monkeypatch.setattr(
        boto3, "client", lambda _name: SimpleNamespace(get_paginator=lambda _: Pages())
    )
    monkeypatch.setattr(
        knoria_ops,
        "deployed_settings",
        lambda: SimpleNamespace(artifact_bucket="bucket", table_name="table"),
    )
    monkeypatch.setattr(
        artifacts, "S3ArtifactStore", lambda _: SimpleNamespace(get_json=stored.__getitem__)
    )
    questions = [
        SimpleNamespace(id="q-1", agent_turn_id="turn-1", parent_id=""),
        SimpleNamespace(id="q-0", agent_turn_id="turn-0", parent_id=""),
    ]
    monkeypatch.setattr(
        question_store,
        "DynamoQuestionRepository",
        lambda *_: SimpleNamespace(in_conversation=lambda _p, _c: questions),
    )

    said = run(monkeypatch, capsys, "p", "turn-1").splitlines()

    assert said[0].startswith("40.0s = ")
    assert said[1] == "question q-1  5.0 to 36.0  answered"
    with pytest.raises(SystemExit, match="no trace kept"):
        run(monkeypatch, capsys, "p", "turn-2")
