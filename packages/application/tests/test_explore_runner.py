"""A question whose SQL writer may look at the data first (settings.explore_sql), through the
runner: its looks run where the question's SQL runs, within its scan and their own time,
billed to it; its calls go through the client that waits longer, stopped and counted as
every other; and what it looked at is kept with the stored answer."""

import copy
import json
import sys
from pathlib import Path

import pytest

from adapters.execution.analysis import worker_query
from adapters.models.bedrock import EXPLORING_CONFIG, QUESTION_CONFIG
from adapters.warehouse import analysis as warehouse
from application.questions.question_store import Question, stored_json
from application.settings import Settings
from core.analysis.athena import QUERY_TIMEOUT_S, QueryResult
from core.bedrock import LONG_OUTPUT_TOKENS
from core.query.explore import Limits

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_query import SHAPE, FakeModel
from test_spend_on_any_exit import SPEC_CALL, world

LOOK = "SELECT COUNT(*) AS n FROM dw.sales"
FINAL = "SELECT SUM(amt) AS total FROM dw.sales"


class Writer:
    """The SQL writer's model: a look, then its SQL."""

    def __init__(self):
        self.sent = []

    def converse(self, **request):
        self.sent.append(copy.deepcopy(request))
        name, given = (
            ("explore_sql", {"why": "how many rows there are", "sql": LOOK})
            if len(self.sent) == 1
            else ("record_sql", {"answerable": True, "sql": FINAL})
        )
        call = {"toolUse": {"toolUseId": f"t{len(self.sent)}", "name": name, "input": given}}
        return {
            "output": {"message": {"role": "assistant", "content": [call]}},
            "stopReason": "tool_use",
            "usage": {"inputTokens": 100, "outputTokens": 20},
        }


def asked_with(**fields):
    ran = []

    def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
        def query(sql):
            ran.append((sql, max_scanned_bytes, options))
            return QueryResult(["n"], [["7"]], 1_000, types=("bigint",))

        return query

    runner, questions, question = world(factory)
    writer, spec = Writer(), FakeModel(SHAPE)
    runner.model_client = lambda: spec
    for name, value in fields.items():
        setattr(runner, name, value)
    if fields.get("explore") is not None:
        runner.patient_client = lambda: writer
    runner.run({"project_id": "p", "question_id": question.id})
    return questions.get("p", question.id), ran, writer, spec


def test_a_look_runs_where_the_question_does_within_its_scan_and_time():
    stored, ran, writer, spec = asked_with(explore=Limits(), explore_scan_bytes=100_000)

    assert (stored.status, stored.answer.engine) == ("answered", "direct")
    assert stored.answer.rows == [["7"]]
    (look, look_cap, look_options), (final, final_cap, final_options) = ran
    assert "COUNT(*)" in look and "SUM(amt)" in final
    assert look_cap == 25_000 and 0 < look_options["timeout_s"] <= Limits().seconds
    # The final SQL has what the look left, and the time any query has.
    assert final_cap == 99_000 and final_options == {}
    assert stored.answer.billed_bytes == 2_000

    # The first call is the QuerySpec's, the two others the writer's: all counted.
    assert len(spec.calls) == 1 and len(writer.sent) == 2
    assert stored.answer.tokens["input"] == SPEC_CALL["input"] + 200
    assert stored.answer.tokens["output"] == SPEC_CALL["output"] + 40
    result = writer.sent[1]["messages"][-1]["content"][0]["toolResult"]
    assert json.loads(result["content"][0]["text"])["rows"] == [["7"]]

    [seen] = stored.answer.explored.looks
    assert (seen.status, seen.rows, seen.scanned_bytes) == ("read", 1, 1_000)
    assert Question.model_validate_json(stored_json(stored)).answer.explored.looks == [seen]


def test_its_words_are_asked_for_in_the_readers_language_as_every_call_is():
    from application.questions.question_store import update

    ran = []

    def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
        return lambda sql: ran.append(sql) or QueryResult(["n"], [["7"]], 0, types=("bigint",))

    runner, questions, question = world(factory)
    writer = Writer()
    runner.explore, runner.patient_client = Limits(), lambda: writer
    update(questions, "p", question.id, lambda q: q.model_copy(update={"response_language": "ja"}))
    runner.run({"project_id": "p", "question_id": question.id})

    assert questions.get("p", question.id).status == "answered"
    systems = [json.dumps(r["system"], ensure_ascii=False) for r in writer.sent]
    assert systems[0] == systems[1] and "Japanese" in systems[0]


def test_with_no_leave_to_look_the_question_is_asked_as_before():
    stored, _, writer, spec = asked_with()
    assert writer.sent == []
    # The writer's request went to the question's own client, its SQL forced.
    direct = spec.calls[-1]
    assert direct["toolConfig"]["toolChoice"] == {"tool": {"name": "record_sql"}}
    assert "explore_sql" not in json.dumps(direct, ensure_ascii=False)
    assert stored.answer is None or stored.answer.explored is None


def test_looking_is_off_unless_the_deployment_turns_it_on(monkeypatch):
    monkeypatch.delenv("KNORIA_EXPLORE_SQL", raising=False)
    assert Settings(auth_mode="dev").explore_sql is False
    monkeypatch.setenv("KNORIA_EXPLORE_SQL", "1")
    assert Settings(auth_mode="dev").explore_sql is True


@pytest.mark.parametrize(
    ("asked", "given"),
    [(None, None), (30.0, 30.0), (0.2, 1.0), (9_999, QUERY_TIMEOUT_S)],
)
def test_a_query_has_the_time_its_asker_gives_within_what_any_has(monkeypatch, asked, given):
    seen = []
    monkeypatch.setattr(warehouse, "source_query", lambda *_a, **options: seen.append(options))
    warehouse.capped_query(10)("source", None, timeout_s=asked)
    warehouse.scoped_query(10)("source", "policy", timeout_s=asked)
    # None: it is told nothing, and has the time any query has.
    assert [s.get("timeout_s") for s in seen] == [given, given]


def test_a_query_run_in_the_worker_is_told_its_time_only_when_it_has_one(monkeypatch):
    from types import SimpleNamespace

    from adapters.execution import lambdas

    sent = []

    def call(_name, event, **_):
        sent.append(event)
        return {"columns": ["n"], "rows": [["1"]], "scanned_bytes": 0}

    monkeypatch.setattr(lambdas, "call", call)
    source = SimpleNamespace(id="s", project_id="p")
    worker_query("worker")(source, lambda _: None)("SELECT 1")
    worker_query("worker")(source, lambda _: None, timeout_s=12.5)("SELECT 1")
    assert "timeout_s" not in sent[0] and sent[1]["timeout_s"] == 12.5


def test_the_longer_wait_is_long_enough_for_the_longest_answer_and_asked_once():
    # Measured on stored answers: about 120 output tokens a second.
    assert EXPLORING_CONFIG.read_timeout >= LONG_OUTPUT_TOKENS / 120
    assert EXPLORING_CONFIG.retries["total_max_attempts"] == 1
    assert QUESTION_CONFIG.read_timeout == 120  # every other call waits as it did
