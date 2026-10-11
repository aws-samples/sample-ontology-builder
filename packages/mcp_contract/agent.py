"""First-party model tools. Remote MCP's discovery and schemas are unchanged."""

import asyncio
import copy
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from application.questions.agent_models import AgentTurn, ClarifyInput, ToolCall
from mcp_contract.client import McpCallError, ProjectClient

ALLOWED = frozenset(
    {
        "list_metrics",
        "get_metric",
        "describe_knowledge",
        "get_source_context",
        "list_documents",
        "search_documents",
        "get_document_knowledge",
        "get_document_evidence",
        "ask",
        "get_question",
    }
)
HIDDEN = frozenset({"project_id", "conversation_id", "model_id", "version", "remember"})


def clarification_schema() -> dict[str, Any]:
    return {
        "toolSpec": {
            "name": "clarify",
            "description": (
                "Ask the person to choose the shared service or business definition before "
                "querying any part. Offer 2-4 distinct choices grounded in the knowledge you "
                "read. Use labels and plain meanings, never IDs or SQL. This ends the turn "
                "with clickable choices. Call clarify alone, with no other tool in that response."
            ),
            "inputSchema": {"json": ClarifyInput.model_json_schema()},
        }
    }


def model_schema(source: dict[str, Any]) -> dict[str, Any]:
    schema = copy.deepcopy(source["inputSchema"])
    schema["properties"] = {
        k: v for k, v in schema.get("properties", {}).items() if k not in HIDDEN
    }
    schema["required"] = [k for k in schema.get("required", []) if k not in HIDDEN]
    schema["additionalProperties"] = False
    return {
        "toolSpec": {
            "name": source["name"],
            "description": source["description"][:2000],
            "inputSchema": {"json": schema},
        }
    }


class ModelTools:
    def __init__(
        self,
        client: ProjectClient,
        bind: Callable[[ToolCall], None],
        check: Callable[[AgentTurn], Awaitable[None]],
        checkpoint: Callable[[AgentTurn], Awaitable[None]],
        *,
        poll_seconds: float = 0.5,
    ) -> None:
        self.client, self.bind, self.check, self.checkpoint = client, bind, check, checkpoint
        self.poll_seconds = poll_seconds
        self._specs: dict[str, dict[str, Any]] = {}

    async def schemas(self) -> list[dict[str, Any]]:
        if not self._specs:
            self._specs = {
                s["name"]: model_schema(s)
                for s in await self.client.tool_schemas()
                if s["name"] in ALLOWED
            }
            self._specs["clarify"] = clarification_schema()
        return list(self._specs.values())

    async def execute(self, turn: AgentTurn, call: ToolCall) -> dict[str, Any]:
        await self.schemas()
        args = dict(call.arguments)
        if call.name == "reply" and call.id == "user-reply" and turn.reply is not None:
            args = turn.reply.model_dump(mode="json")
            args["question_id"] = turn.reply_to
        else:
            spec = self._specs.get(call.name)
            if spec is None or any(
                Draft202012Validator(spec["toolSpec"]["inputSchema"]["json"]).iter_errors(args)
            ):
                return {"tool_error": True, "message": "도구 이름 또는 인자가 허용되지 않습니다."}
            if call.name == "get_question" and args.get("question_id") not in turn.question_ids:
                return {"tool_error": True, "message": "이 턴의 데이터 질문만 조회할 수 있습니다."}
        await self.check(turn)
        if call.name == "clarify":
            turn.clarification = ClarifyInput.model_validate(args).clarification()
            return {
                "status": "needs_clarification",
                "clarification": turn.clarification.model_dump(mode="json"),
            }
        self.bind(call)
        if call.name in {"ask", "reply"}:
            args.update(model_id=turn.model_id)
            if call.name == "ask":
                args["conversation_id"] = turn.conversation_id
            deadline = time.monotonic() + turn.limits.admission_wait_seconds
            while True:
                await self.check(turn)
                try:
                    result = await self.client.call(call.name, **args)
                    break
                except McpCallError as error:
                    if error.status != 429 or time.monotonic() >= deadline:
                        # A lost POST has a pre-recorded ID. Never resubmit with a new ID.
                        if error.status >= 500:
                            try:
                                result = await self.client.call(
                                    "get_question", question_id=call.question_id
                                )
                                break
                            except McpCallError:
                                pass
                        return {
                            "tool_error": True,
                            "status_code": error.status,
                            "message": error.detail,
                        }
                    call.status, turn.status = "waiting", "waiting"
                    turn.advance("wait", call.id)
                    await self.checkpoint(turn)
                    await asyncio.sleep(min(2, max(self.poll_seconds, 0.01)))
            if result["question_id"] != call.question_id:
                raise ValueError("질문 ID가 턴 기록과 다릅니다.")
            if call.question_id not in turn.question_ids:
                turn.question_ids.append(call.question_id)
            call.status, turn.status = "running", "running"
            turn.advance("query", call.id)
            await self.checkpoint(turn)
            return await self._wait_question(turn, call)
        if call.name in {"list_metrics", "get_metric", "describe_knowledge", "get_source_context"}:
            args["version"] = turn.knowledge_version
        try:
            return await self.client.call(call.name, **args)
        except McpCallError as error:
            return {"tool_error": True, "status_code": error.status, "message": error.detail}

    async def _wait_question(self, turn: AgentTurn, call: ToolCall) -> dict[str, Any]:
        # Observe this user's questions, including split children whose IDs arrive later.
        # Only durable reads follow a wake-up; ask/reply is never repeated by this loop.
        async with self.client.watch("question", "", self.poll_seconds) as changes:
            while True:
                await self.check(turn)
                result = await self.client.call("get_question", question_id=call.question_id)
                if result.get("withheld"):
                    return result
                advanced = turn.advance(
                    "review" if result.get("step") == "review" else "query",
                    call.id,
                    stage=str(result.get("stage", "")),
                    step=str(result.get("step", "")),
                )
                # Keeping a worker lease is independent of how often UI progress changes.
                if advanced or (
                    turn.lease_until and (turn.lease_until - datetime.now(UTC)).total_seconds() < 60
                ):
                    await self.checkpoint(turn)
                if result["status"] == "split":
                    parts = [
                        await self.client.call("get_question", question_id=part)
                        for part in result.get("parts", [])
                    ]
                    if any(p["status"] == "running" for p in parts):
                        await changes.wait(
                            max(0, (turn.deadline - datetime.now(UTC)).total_seconds())
                        )
                        continue
                    result["part_results"] = parts
                    return result
                if result["status"] != "running":
                    return result
                await changes.wait(max(0, (turn.deadline - datetime.now(UTC)).total_seconds()))
