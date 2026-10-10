import asyncio
import copy
import json

import httpx
import pytest
from mcp.client import Client

from adapters.execution.mcp.api import ApiError, KnoriaApi
from adapters.execution.mcp.client import McpCallError, ProjectClient
from adapters.execution.mcp.data import CHUNK_BYTES, MAX_DATA_TOOL_BYTES, read
from adapters.execution.mcp.server import build_server


class DataApi:
    def __init__(self, value):
        self.value = value
        self.reads = []
        self.posts = []

    async def get(self, path, params=None):
        self.reads.append(path)
        return copy.deepcopy(self.value)

    async def post(self, path, body):
        self.posts.append((path, body))
        return copy.deepcopy(self.value)


def rich_question():
    # Beyond every old preview bound: rows, columns, SQL, cells, notes, evidence.
    return {
        "id": "q",
        "status": "answered",
        "model_id": "picked",
        "tried": ["ontop"],
        "remembered": [0],
        "verified_id": "example",
        "parts": ["part1", "part2"],
        "answer": {
            "spec": {"period": {"start": "2026-07-01", "end": "2026-08-01"}},
            "read": {"basis": {"tables": ["shop.sales"]}, "diorama": {"nodes": [1, 2]}},
            "sql": "SELECT '" + "긴 값🙂\\n" * 6000 + "'",
            "columns": [f"열{i}" for i in range(51)],
            "column_types": ["varchar"] * 51,
            "rows": [[str(i), None, "셀🙂" * 2001] + ["value"] * 48 for i in range(230)],
            "notes": [{"code": "answer.truncated"}] * 31,
            "evidence": [{"page": i, "blocks": [{"box": [1, 2, 3, 4]}]} for i in range(24)],
            "clarification": {"options": [{"description": "설명", "refers": [{"table": "t"}]}]},
            "fallthrough": [{"engine": "ontop", "reason": "unavailable"}],
            "scanned_bytes": 4200,
            "billed_bytes": 8400,
            "future_public_field": {"日本語": ["English", "한국어"]},
        },
    }


def test_full_question_survives_the_sdk_with_every_ui_field_and_large_cell():
    expected = rich_question()

    async def scenario():
        api = DataApi(expected)
        async with Client(build_server(api), cache=None) as sdk:
            client = ProjectClient(sdk, "p")
            assert await client.data("question", "q") == expected
        assert len(api.reads) > 2
        assert set(api.reads) == {"/projects/p/questions/q"}
        assert not api.posts

    asyncio.run(scenario())


def test_each_large_page_is_bounded_and_an_offset_requires_its_revision():
    async def scenario():
        api = DataApi(rich_question())
        first = await read(api, "p", "question", "q")
        assert len(json.dumps(first).encode()) < MAX_DATA_TOOL_BYTES
        assert first["next_offset"] == CHUNK_BYTES
        with pytest.raises(ApiError, match="422"):
            await read(api, "p", "question", "q", offset=CHUNK_BYTES)
        api.value["answer"] = None
        api.value["withheld"] = "access.narrowed"
        with pytest.raises(ApiError, match="409"):
            await read(api, "p", "question", "q", offset=CHUNK_BYTES, revision=first["revision"])
        fresh = await read(api, "p", "question", "q")
        assert fresh["data"]["withheld"] and fresh["data"]["answer"] is None

    asyncio.run(scenario())


def test_actual_mcp_text_and_structured_page_fit_the_lambda_response_limit():
    async def scenario():
        async with Client(build_server(DataApi(rich_question())), cache=None) as sdk:
            result = await sdk.call_tool(
                "read_project_data", {"project_id": "p", "kind": "question", "object_id": "q"}
            )
            assert not result.is_error
            # Lambda carries MCP JSON in another JSON envelope. Count both copies MCP
            # returns and the escaping in that outer envelope, not just the raw rows.
            response = {
                "statusCode": 200,
                "body": result.model_dump_json(by_alias=True),
                "isBase64Encoded": False,
            }
            assert len(json.dumps(response).encode()) < 6 * 1024**2

    asyncio.run(scenario())


def test_changed_scope_discards_partial_data_instead_of_assembling_a_stale_answer():
    async def scenario():
        class Changed(DataApi):
            async def get(self, path, params=None):
                found = await super().get(path, params)
                if len(self.reads) == 1:
                    self.value = {
                        "id": "q",
                        "status": "answered",
                        "answer": None,
                        "withheld": "access.narrowed",
                    }
                return found

        api = Changed(rich_question())
        async with Client(build_server(api), cache=None) as sdk:
            result = await ProjectClient(sdk, "p").data("question", "q")
            assert result == api.value
            assert result["answer"] is None
        assert len(api.reads) == 3

    asyncio.run(scenario())


def test_knowledge_languages_and_document_evidence_are_not_a_second_lossy_projection():
    value = {
        "snapshot": {"forms": {"ja": {"labels": {"user": "ユーザー"}}}},
        "segments": [{"page": 1, "blocks": [{"text": "quote", "box": [1, 2, 3, 4]}]}],
    }

    async def scenario():
        api = DataApi(value)
        async with Client(build_server(api), cache=None) as sdk:
            client = ProjectClient(sdk, "p")
            assert await client.data("knowledge", version=7) == value
            assert await client.data("document_segments", "doc") == value
        assert api.reads == [
            "/projects/p/knowledge/versions/7",
            "/projects/p/documents/doc/segments",
        ]

    asyncio.run(scenario())


def test_model_selection_goes_to_shared_intake_once_and_a_lost_post_is_not_retried():
    async def scenario():
        api = DataApi({"id": "q", "status": "running", "answer": None})
        async with Client(build_server(api, wait_s=0), cache=None) as sdk:
            client = ProjectClient(sdk, "p")
            await client.ask("sales", "c", "chosen-model")
            await client.reply("q", {"text": "yes", "remember": True, "model_id": "chosen-model"})
        assert api.posts == [
            (
                "/projects/p/questions",
                {"question": "sales", "conversation_id": "c", "model_id": "chosen-model"},
            ),
            (
                "/projects/p/questions/q/reply",
                {"text": "yes", "remember": True, "model_id": "chosen-model"},
            ),
        ]
        requests = []

        def lost(request):
            requests.append(request)
            raise httpx.ReadError("lost response", request=request)

        async with (
            httpx.AsyncClient(
                base_url="http://knoria", transport=httpx.MockTransport(lost)
            ) as http,
            Client(build_server(KnoriaApi(http)), cache=None) as sdk,
        ):
            with pytest.raises(McpCallError):
                await ProjectClient(sdk, "p").ask("sales")
        assert len(requests) == 1

    asyncio.run(scenario())
