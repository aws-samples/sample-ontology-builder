import asyncio
import json

import pytest

from core.query.execution_trace import Trace, model_input, span, tracing


def test_all_attempts_survive_with_nesting_and_failures_and_no_customer_text():
    trace = Trace({"question_id": "q", "turn_id": "t"})
    with tracing(trace):
        with span("attempt", attempt=1), pytest.raises(ValueError), span("model"):
            raise ValueError("private value")
        with span("attempt", attempt=2), span("sql"):
            pass
    records = trace.payload()["spans"]
    assert len(records) == 4
    assert records[1]["parent_id"] == records[0]["id"]
    assert records[1]["error_type"] == "ValueError"
    assert all("elapsed_ms" in record for record in records)
    assert "private value" not in json.dumps(trace.payload())


def test_context_isolated_between_concurrent_requests_and_carried_to_workers():
    async def task(id):
        trace = Trace({"question_id": id})
        with tracing(trace):
            await asyncio.to_thread(work)
        return trace

    def work():
        with span("model"):
            pass

    async def run():
        return await asyncio.gather(task("a"), task("b"))

    first, second = asyncio.run(run())
    assert len(first.spans) == len(second.spans) == 1
    assert first.spans[0]["id"] != second.spans[0]["id"]


def test_prefix_hash_tracks_tools_and_detail_but_not_the_question_after_checkpoint():
    request = {
        "toolConfig": {"tools": [{"toolSpec": {"name": "read"}}]},
        "system": [
            {"text": "catalog"},
            {"cachePoint": {"type": "default"}},
            {"text": "detail"},
            {"cachePoint": {"type": "default"}},
        ],
        "messages": [{"role": "user", "content": [{"text": "private question"}]}],
    }
    original = model_input(request)
    request["messages"][0]["content"][0]["text"] = "another question"
    assert model_input(request)["checkpoints"] == original["checkpoints"]
    request["system"][2]["text"] = "changed detail"
    changed = model_input(request)
    assert changed["checkpoints"][0] == original["checkpoints"][0]
    assert changed["checkpoints"][1] != original["checkpoints"][1]
    assert "private question" not in json.dumps(original)
