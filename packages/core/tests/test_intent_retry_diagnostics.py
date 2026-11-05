"""Malformed tool inputs return field diagnostics separately from their original values."""

import json
from datetime import UTC, date, datetime

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import answer
from core.query.intent import MAX_DIAGNOSTIC, IntentError, _sent_back, to_spec, tool_spec
from core.query.spec import QuerySpec

TODAY = date(2026, 11, 5)
SECRET = "customer-value-that-must-not-be-a-diagnostic"
COUNT = {
    "answerable": True,
    "measures": [{"table": "db.items", "aggregation": "count", "label": "items"}],
}


def snapshot():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 11, 5, tzinfo=UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.items",
                source_id="s",
                database="db",
                name="items",
                role="event",
                columns=[ColumnKnowledge(name="id", type="bigint", role="identifier")],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


class Model:
    def __init__(self, *inputs):
        self.inputs = iter(inputs)
        self.calls = []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": next(self.inputs)}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def result_text(request):
    return request["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]


def test_answer_retry_passes_nested_field_path_to_the_next_model_request(caplog):
    malformed = {
        **COUNT,
        "measures": [{**COUNT["measures"][0], "filter": {"value": SECRET}}],
    }
    model = Model(malformed, COUNT)
    with caplog.at_level("INFO"):
        result = answer(
            "How many items?",
            snapshot(),
            client=model,
            model_id="test",
            today=TODAY,
            check=False,
            run_sql=lambda *_: QueryResult(["m0"], [["2"]], 0),
        )
    assert result.status == "answered", result.message
    assert len(model.calls) == 2
    retried = model.calls[1]
    assert retried["messages"][-2]["content"][0]["toolUse"]["input"] == malformed
    assert "measures.0.filter: extra_forbidden" in result_text(retried)
    assert SECRET not in result_text(retried)
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "records_from,field",
    [
        (None, "records_from.table: missing"),
        ({"table": "db.items", "filter": SECRET}, "records_from.filter: extra_forbidden"),
    ],
)
def test_record_source_refusal_keeps_its_field_diagnostic(records_from, field):
    malformed = {
        "answerable": True,
        "dimensions": [{"table": "db.items", "column": "id", "label": "item"}],
        "records_from": records_from,
    }
    with pytest.raises(IntentError) as caught:
        to_spec("Which items?", snapshot(), Model(malformed), "test", TODAY)
    turns = _sent_back(None, caught.value.retry)
    diagnostic = turns[-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert field in diagnostic
    assert SECRET not in diagnostic
    assert json.loads(caught.value.raw) == malformed


def test_diagnostics_are_bounded_and_do_not_repeat_values_or_arbitrary_object_keys():
    malformed = {
        **COUNT,
        "<customer/key>": SECRET,
        **{f"unknown_{index}_{'x' * 48}": SECRET for index in range(30)},
    }
    with pytest.raises(IntentError) as caught:
        to_spec("How many items?", snapshot(), Model(malformed), "test", TODAY)
    error = caught.value
    assert len(error.retry.diagnostic) <= MAX_DIAGNOSTIC
    assert error.retry.diagnostic.count("\n- ") <= 8
    assert SECRET not in str(error.retry)
    assert "<customer/key>" not in str(error)
    assert "<customer/key>" not in str(error.retry)
    assert "<field>: extra_forbidden" in str(error.retry)
    assert SECRET in error.raw
    assert len(IntentError("failed", diagnostic="x" * (MAX_DIAGNOSTIC + 1)).retry.diagnostic) == (
        MAX_DIAGNOSTIC
    )


def test_relationship_choice_metadata_is_exposed_to_api_readers_but_not_the_model_tool():
    api = QuerySpec.model_json_schema()
    tool = tool_spec()["toolSpec"]["inputSchema"]["json"]
    assert "join_path" in api["$defs"]["Option"]["properties"]
    assert "JoinPathChoice" in api["$defs"]
    assert "join_path" not in tool["$defs"]["Option"]["properties"]
    assert "join_path" not in tool["$defs"]["Option"].get("required", [])
    assert "JoinPathChoice" not in tool["$defs"]
    assert "#/$defs/JoinPathChoice" not in json.dumps(tool)
