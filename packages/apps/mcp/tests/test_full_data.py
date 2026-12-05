import asyncio
import copy
import json
import re

import httpx
import pytest
from mcp.client import Client
from mcp_contract.api import ApiError, KnoriaApi
from mcp_contract.client import McpCallError, ProjectClient
from mcp_contract.data import (
    CHUNK_BYTES,
    MAX_DATA_TOOL_BYTES,
    TEMPLATES,
    data_uri,
    encoded,
    page,
    read,
)
from mcp_contract.server import build_server, instructions

from application.questions.question_intake import ClarificationReply, QuestionInput
from core.query.question_limit import QUESTION_CHARACTERS


class DataApi:
    def __init__(self, value, knowledge_page=3_000_000):
        self.value = value
        self.reads = []
        self.posts = []
        self.knowledge_page = knowledge_page

    async def get(self, path, params=None):
        params = params or {}
        if path.endswith("/knowledge/pages"):
            # The API pages the knowledge (knoria_api.knowledge /pages); only its first
            # page is a read here, as a read of any other kind is one.
            if "offset" not in params:
                self.reads.append(path + (f"?version={params['version']}" if params else ""))
            return page(
                "knowledge",
                encoded(self.value),
                params.get("offset", 0),
                params.get("revision", ""),
                chunk_bytes=self.knowledge_page,
            )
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


@pytest.mark.parametrize("kind", ["question", "conversation"])
@pytest.mark.parametrize("large", [False, True])
def test_full_resources_preserve_answer_roles_cells_and_the_exact_api_json(kind, large):
    cell = {"column_schema": {"role": "customer-data"}, "answer": {"column_schema": "keep"}}
    answer = {
        "status": "answered",
        "columns": ["value", "text"],
        "rows": [[cell, json.dumps(cell)]],
        "column_schema": {"version": 1, "columns": [{"role": "unknown"}] * 2},
        "message": "long " * (300_000 if large else 1),
    }
    q = {
        "id": "q",
        "status": "answered",
        "answer": answer,
        "ontop": copy.deepcopy(answer),
        "calculation_preview": {"id": "preview", "answer": copy.deepcopy(answer)},
    }
    source = q if kind == "question" else {"questions": [q]}
    before = copy.deepcopy(source)
    expected = copy.deepcopy(source)
    expected_page = page(kind, encoded(expected), 0, "")

    async def scenario():
        api = DataApi(source)
        async with Client(build_server(api), cache=None) as sdk:
            client = ProjectClient(sdk, "p")
            # The UI and chat REST adapter consume this lossless resource contract.
            first = await client.page(data_uri("p", kind, "q"))
            assert first == expected_page
            assert await client.data(kind, "q") == expected
        # REST responses, shared HTTP JSON/page helpers, and saved objects stay complete.
        assert await api.get("/unchanged-rest-response") == before
        assert api.value == before
        assert json.loads(encoded(source)) == before
        assert page(kind, encoded(source), 0, "", chunk_bytes=100_000_000)["data"] == before

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["knowledge", "document_analysis"])
def test_non_answer_resources_preserve_business_fields_named_column_schema(kind):
    value = {
        "column_schema": {"version": "business-data"},
        "answer": {"column_schema": "ordinary source content"},
    }

    async def scenario():
        api = DataApi(value)
        assert (await read(api, "p", kind, "source"))["data"] == value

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


def test_an_actual_resource_page_fits_the_lambda_response_limit():
    async def scenario():
        async with Client(build_server(DataApi(rich_question())), cache=None) as sdk:
            result = await sdk.read_resource("knoria://projects/p/questions/q")
            # Lambda carries MCP JSON in another JSON envelope. Count the escaping in that
            # outer envelope, not just the raw rows.
            response = {
                "statusCode": 200,
                "body": result.model_dump_json(by_alias=True),
                "isBase64Encoded": False,
            }
            assert len(json.dumps(response).encode()) < 6 * 1024**2

    asyncio.run(scenario())


def test_later_pages_are_resource_uris_with_the_first_pages_revision():
    async def scenario():
        api = DataApi(rich_question())
        async with Client(build_server(api), cache=None) as sdk:
            client = ProjectClient(sdk, "p")
            first = await client.page("knoria://projects/p/questions/q")
            assert first["next_offset"] == CHUNK_BYTES
            uri = data_uri(
                "p", "question", "q", offset=first["next_offset"], revision=first["revision"]
            )
            assert uri == (
                f"knoria://projects/p/questions/q?offset={CHUNK_BYTES}&revision={first['revision']}"
            )
            second = await client.page(uri)
            assert second["offset"] == CHUNK_BYTES and second["revision"] == first["revision"]
            # An offset without its revision, and a changed revision, are the API's refusals.
            with pytest.raises(McpCallError) as missing:
                await client.page(f"knoria://projects/p/questions/q?offset={CHUNK_BYTES}")
            assert missing.value.status == 422
            with pytest.raises(McpCallError) as changed:
                await client.page(data_uri("p", "question", "q", offset=1, revision="0" * 64))
            assert changed.value.status == 409
        assert not api.posts

    asyncio.run(scenario())


def test_no_tool_hands_a_model_whole_datasets_and_every_kind_is_a_resource():
    async def scenario():
        async with Client(build_server(DataApi({})), cache=None) as sdk:
            tools = {tool.name for tool in (await sdk.list_tools()).tools}
            templates = {
                t.uri_template for t in (await sdk.list_resource_templates()).resource_templates
            }
        assert "read_project_data" not in tools
        assert set(TEMPLATES.values()) <= templates
        # The instructions name only tools that exist.
        named = set(
            re.findall(r"\b(?:list|get|read|describe|search|cancel)_[a-z_]+\b", instructions())
        )
        assert named and named <= tools, named - tools
        assert (
            "Do not load whole" in instructions() and "not for a model's context" in instructions()
        )

    asyncio.run(scenario())


def test_each_kind_reads_the_scoped_api_path_through_its_resource():
    async def scenario():
        api = DataApi({"value": 1})
        async with Client(build_server(api), cache=None) as sdk:
            client = ProjectClient(sdk, "p")
            for kind, object_id in [
                ("question", "q"),
                ("question_progress", "q"),
                ("knowledge", ""),
                ("conversations", ""),
                ("conversation", "c"),
                ("question_options", ""),
                ("document", "d"),
                ("document_segments", "d"),
                ("document_analysis", "d"),
            ]:
                assert await client.data(kind, object_id) == {"value": 1}
        assert api.reads == [
            "/projects/p/questions/q",
            "/projects/p/questions/q/progress",
            "/projects/p/knowledge/pages",
            "/projects/p/conversations",
            "/projects/p/conversations/c/questions",
            "/projects/p/question-options",
            "/projects/p/documents/d",
            "/projects/p/documents/d/segments",
            "/projects/p/documents/d/analysis",
        ]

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
            "/projects/p/knowledge/pages?version=7",
            "/projects/p/documents/doc/segments",
        ]

    asyncio.run(scenario())


def test_model_selection_goes_to_shared_intake_once_and_a_lost_post_is_not_retried():
    async def scenario():
        api = DataApi({"id": "q", "status": "running", "answer": None})
        async with Client(build_server(api, wait_s=0), cache=None) as sdk:
            client = ProjectClient(sdk, "p")
            await client.ask(
                QuestionInput(question="sales", conversation_id="c", model_id="chosen-model")
            )
            await client.reply(
                "q", ClarificationReply(text="yes", remember=True, model_id="chosen-model")
            )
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
                await ProjectClient(sdk, "p").ask(QuestionInput(question="sales"))
        assert len(requests) == 1

    asyncio.run(scenario())


def test_ask_and_reply_take_exactly_intakes_fields_and_pass_every_one():
    """A field intake's QuestionInput or ClarificationReply gains is an argument of the MCP
    tool and reaches the API's route; none is copied, so none is dropped."""
    asked = QuestionInput(
        question="sales", conversation_id="c", model_id="chosen-model", response_language="en"
    )
    replied = ClarificationReply(
        option=1,
        text="mine",
        remember=True,
        model_id="other",
        response_language="ja",
        scope_selection_id=None,
        selected_parts=None,
    )
    scoped = ClarificationReply(
        option=None,
        text=None,
        remember=False,
        model_id=None,
        response_language=None,
        scope_selection_id="c" * 64,
        selected_parts=[4, 1],
    )
    # Every field set: a field added to intake without a value here fails this test.
    for value in (asked, replied, scoped):
        assert value.model_fields_set == set(type(value).model_fields), type(value)

    async def scenario():
        api = DataApi({"id": "q", "status": "running", "answer": None})
        async with Client(build_server(api, wait_s=0), cache=None) as sdk:
            tools = {tool.name: tool for tool in (await sdk.list_tools()).tools}
            ask, reply = tools["ask"].input_schema, tools["reply"].input_schema
            assert set(ask["properties"]) == {"project_id", *QuestionInput.model_fields}
            assert set(reply["properties"]) == {
                "project_id",
                "question_id",
                *ClarificationReply.model_fields,
            }
            # Intake's own limits, not a copy: the question limit's characters, the model's 200.
            question = ask["properties"]["question"]
            assert (question["minLength"], question["maxLength"]) == (1, QUESTION_CHARACTERS)
            assert set(ask["required"]) == {"project_id", "question"}
            client = ProjectClient(sdk, "p")
            await client.ask(asked)
            await client.reply("q", replied)
            await client.reply("q", scoped)
            too_long = await sdk.call_tool(
                "ask", {"project_id": "p", "question": "x" * (QUESTION_CHARACTERS + 1)}
            )
            assert too_long.is_error
        assert api.posts == [
            ("/projects/p/questions", asked.model_dump(mode="json")),
            ("/projects/p/questions/q/reply", replied.model_dump(mode="json", exclude_none=True)),
            ("/projects/p/questions/q/reply", scoped.model_dump(mode="json", exclude_none=True)),
        ]

    asyncio.run(scenario())


def test_knowledge_paged_by_the_api_is_joined_and_paged_again_by_the_resource():
    # Larger than a resource page, read from the API in smaller pages of its own.
    value = {"snapshot": {"tables": [{"id": f"t{i}", "label": "매출 " * 40} for i in range(9000)]}}
    assert len(encoded(value)) > CHUNK_BYTES

    async def scenario():
        api = DataApi(value, knowledge_page=400_000)
        async with Client(build_server(api), cache=None) as sdk:
            assert await ProjectClient(sdk, "p").data("knowledge") == value
        # Each resource page joins the API's pages again; each join begins at its first.
        assert set(api.reads) == {"/projects/p/knowledge/pages"}
        assert len(api.reads) == -(-len(encoded(value)) // CHUNK_BYTES)

    asyncio.run(scenario())


def test_knowledge_that_changes_between_the_apis_pages_is_read_again_from_the_first():
    from mcp_contract.data import api_pages

    class Changing(DataApi):
        async def get(self, path, params=None):
            if params and params.get("offset") and not self.changed:
                self.changed = True
                self.value = {"snapshot": {"tables": ["v2"] * 40_000}}
            return await super().get(path, params)

    api = Changing({"snapshot": {"tables": ["v1"] * 40_000}}, knowledge_page=100_000)
    api.changed = False
    value, _ = asyncio.run(api_pages(api, "/projects/p/knowledge/pages"))
    assert value == {"snapshot": {"tables": ["v2"] * 40_000}}
    assert len(api.reads) == 2


def test_knowledge_read_again_as_the_same_bytes_is_sent_its_first_page_only(monkeypatch):
    # A large project's knowledge tools read it whole on every call (5-12 s
    # a call); the bytes the first page names, joined before, are not
    # sent again. The first page is read every time: what the reader may see is the API's.
    from mcp_contract import data
    from mcp_contract.data import api_pages

    class Paged(DataApi):
        pages = 0

        async def get(self, path, params=None):
            self.pages += 1
            return await super().get(path, params)

    monkeypatch.setattr(data, "KNOWLEDGE_JOINED", data.Joined(most=2))
    api = Paged({"snapshot": {"tables": ["t"] * 40_000}}, knowledge_page=100_000)
    first, _ = asyncio.run(api_pages(api, "/projects/p/knowledge/pages"))
    read = api.pages
    assert read > 1

    again, _ = asyncio.run(api_pages(api, "/projects/p/knowledge/pages"))

    assert again == first
    assert api.pages - read == 1
    # Other bytes (the knowledge changed, or what the reader may see) are read whole.
    api.value = {"snapshot": {"tables": ["u"] * 40_000}}
    changed, _ = asyncio.run(api_pages(api, "/projects/p/knowledge/pages"))
    assert changed == api.value
    assert api.pages - read - 1 == read
