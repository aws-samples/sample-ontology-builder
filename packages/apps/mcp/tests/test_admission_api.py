import asyncio
from datetime import UTC, datetime

import httpx

from application.knowledge.knowledge_store import KnowledgeVersion
from core.query.answer import Answer
from knoria_mcp.remote import create_app
from packages.apps.mcp.tests.test_remote import Tokens


def ready(api):
    version = KnowledgeVersion(
        project_id="alpha",
        version=1,
        created_at=datetime.now(UTC),
        origin="fixture",
        applied="approved",
        snapshot_key="snapshot",
        ontology_key="ontology",
        mapping_key="mapping",
        tables=0,
        joins=0,
        metrics=0,
        valid_metrics=0,
    )
    api.state.knowledge.put_version(version)
    api.state.knowledge.activate(version, None)
    started = []

    class Starter:
        def start(self, question):
            started.append(question.id)

    api.state.question_starter = Starter()
    return started


def test_full_intake_is_429_before_conversation_write_and_before_worker_start(api_app):
    started = ready(api_app)

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_app),
            base_url="http://test",
            headers={"Authorization": "Bearer alice"},
        ) as client:
            for i in range(2):
                response = await client.post(
                    "/projects/alpha/questions", json={"question": f"매출 {i}?"}
                )
                assert response.status_code == 202 and response.json()["status"] == "running"
            count = len(api_app.state.conversations.of_user("alpha", "alice"))
            for _ in range(3):
                refused = await client.post("/projects/alpha/questions", json={"question": "매출?"})
                assert refused.status_code == 429 and refused.headers["retry-after"] == "5"
            assert len(started) == 2
            assert len(api_app.state.conversations.of_user("alpha", "alice")) == count == 2

    asyncio.run(scenario())


def test_full_clarification_reply_leaves_the_original_clarification_available(api_app):
    started = ready(api_app)

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_app),
            base_url="http://test",
            headers={"Authorization": "Bearer alice"},
        ) as client:
            first = (
                await client.post("/projects/alpha/questions", json={"question": "매출?"})
            ).json()
            asked_back = api_app.state.questions.get("alpha", first["id"])
            answer = Answer.model_validate(
                {
                    "question": "매출?",
                    "knowledge_version": 1,
                    "status": "needs_clarification",
                    "clarification": {
                        "term": "범위",
                        "question": "어느 범위인가요?",
                        "options": [{"label": "전체", "meaning": "all"}],
                    },
                }
            )
            api_app.state.questions.put(
                asked_back.model_copy(update={"status": "needs_clarification", "answer": answer})
            )
            for _ in range(2):
                assert (
                    await client.post("/projects/alpha/questions", json={"question": "매출?"})
                ).status_code == 202
            refused = await client.post(
                f"/projects/alpha/questions/{first['id']}/reply", json={"option": 0}
            )
            assert refused.status_code == 429
            assert api_app.state.questions.get("alpha", first["id"]).status == "needs_clarification"
            assert len(started) == 3

    asyncio.run(scenario())


def test_mcp_uses_the_same_slots_as_the_api_and_reports_the_intake_refusal(api_app, auth_config):
    started = ready(api_app)

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Tokens(auth_config))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
                headers={
                    "Authorization": "Bearer alice",
                    "Accept": "application/json, text/event-stream",
                },
            ) as mcp,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=api_app),
                base_url="http://test",
                headers={"Authorization": "Bearer alice"},
            ) as api,
        ):
            assert (
                await api.post("/projects/alpha/questions", json={"question": "매출?"})
            ).status_code == 202
            payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "ask",
                    "arguments": {"project_id": "alpha", "question": "매출?"},
                },
            }
            okay = await mcp.post("/api/mcp", json=payload)
            assert not okay.json()["result"].get("isError")
            refused = await mcp.post("/api/mcp", json=payload | {"id": 2})
            # MCP tool failures retain the protocol's isError envelope; the embedded
            # API refusal is HTTP 429, not a successful third question.
            result = refused.json()["result"]
            assert result["isError"] and "429" in str(result)
            assert len(started) == 2

    asyncio.run(scenario())
