"""`knoria_ops knowledge-path`: where a question's traces say each definition went."""

import json
import sys
from pathlib import Path

import pytest

from application.tests.test_knowledge_path import AMOUNT, BIG, FEE, SNAPSHOT, found, given, used

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import knoria_ops
finally:
    sys.path.pop(0)

SPANS = [
    {"kind": "search.knowledge", "start_ms": 0, "indexed": 7, "version": 8},
    found(named=[AMOUNT], searched=[FEE]),
    given("direct", [AMOUNT, BIG]),
    used("direct", computed=[AMOUNT], unheld={BIG: ["number"]}),
]


def run(monkeypatch, capsys, *argv: str) -> str:
    monkeypatch.setattr(sys, "argv", ["knoria_ops", "knowledge-path", *argv])
    knoria_ops.main()
    return capsys.readouterr().out


def test_from_a_file_the_items_are_said_by_their_keys(monkeypatch, capsys, tmp_path):
    kept = tmp_path / "trace.json"
    kept.write_text(json.dumps({"question_id": "q-1", "spans": SPANS}))

    said = run(monkeypatch, capsys, "--traces", str(kept)).splitlines()

    assert said[0] == "question q-1  knowledge v8, its search index of v7  answered by direct"
    assert any("LOST at the calculation" in line and BIG in line for line in said)
    assert any("shown nowhere" in line and "LOST at the prompt" in line for line in said)
    whole = json.loads(run(monkeypatch, capsys, "--traces", str(kept), "--json"))
    assert {i["key"]: i["lost"] for i in whole[0]["items"]} == {
        AMOUNT: "",
        BIG: "calculation",
        FEE: "prompt",
    }

    kept.write_text(json.dumps({"question_id": "q-1", "spans": []}))
    with pytest.raises(SystemExit, match="no trace here"):
        run(monkeypatch, capsys, "--traces", str(kept))


def test_of_a_project_they_are_named_by_the_version_it_was_read_on(monkeypatch, capsys):
    from ops import questions

    asked = []
    monkeypatch.setattr(
        questions, "kept_traces", lambda *of: [{"question_id": of[1], "spans": SPANS}]
    )
    monkeypatch.setattr(
        questions, "knowledge_of", lambda *of: (asked.append(of), (SNAPSHOT, []))[1]
    )

    said = run(monkeypatch, capsys, "p", "q-1")

    assert asked == [("p", 8)]
    assert "computed  shop.orders.amount" in said and "큰 주문" in said
