"""First-party model tools. Remote MCP's discovery and schemas are unchanged."""

import asyncio
import copy
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from application.questions.agent_choices import asked_back
from application.questions.agent_evidence import kept_from
from application.questions.agent_models import AgentTurn, BeginAnswerInput, ClarifyInput, ToolCall
from application.questions.agent_service import renew_due
from application.questions.agent_steps import narrate_plan, note_ready, split_done
from application.questions.answer_grounding import GroundedAnswer, references, rendered, resolve
from application.questions.outside_parts import settled
from mcp_contract.client import McpCallError, ProjectClient

ALLOWED = frozenset(
    {
        "list_metrics",
        "get_metric",
        "describe_knowledge",
        "explore_project_knowledge",
        "get_source_context",
        "list_document_collections",
        "get_document_collection",
        "read_collection_table",
        "list_documents",
        "search_documents",
        "get_document_knowledge",
        "get_document_evidence",
        "ask",
        "get_question",
    }
)
HIDDEN = frozenset(
    {
        "project_id",
        "conversation_id",
        "model_id",
        "response_language",
        "version",
        "remember",
        "manifest",
    }
)


# What the first-screen model is told of a tool beyond its shared MCP description.
FIRST_SCREEN = {
    "ask": (
        " Pass operational database calculations here, even when a word matches no definition "
        "exactly: the engine asks the person back with choices. For a question explicitly about "
        "an uploaded collection's CSV records, use read_collection_table for supported "
        "calculations."
    ),
}


def clarification_schema() -> dict[str, Any]:
    return {
        "toolSpec": {
            "name": "clarify",
            "description": (
                "Ask the person back with choice buttons, for what is not a calculation: which "
                "meaning a word they asked about has (kind term), or which document, item or "
                "shared service a request is about (kind choice). A calculation goes to ask "
                "instead, which asks back itself. Offer 2-6 distinct candidates from this "
                "turn's tool results: each with its label, one line on what it is, and as ref "
                "the id a tool result gave it. Never IDs or SQL in the words. This ends the turn; "
                "the person's pick (or their own words) comes back as the next input. Call "
                "clarify alone, with no other tool in that response."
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
    note = FIRST_SCREEN.get(source["name"], "")
    return {
        "toolSpec": {
            "name": source["name"],
            "description": source["description"][: 2000 - len(note)] + note,
            "inputSchema": {"json": schema},
        }
    }


def model_schemas(listed: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The tools the first-screen model is sent, by name: the shared MCP tools it may use,
    their hidden arguments taken out, and the host's own clarify."""
    found = {s["name"]: model_schema(s) for s in listed if s["name"] in ALLOWED}
    found["clarify"] = clarification_schema()
    found["begin_answer"] = {
        "toolSpec": {
            "name": "begin_answer",
            "description": (
                "Finish evidence gathering and start the final source-based answer. "
                "Call this alone with empty input after reading enough evidence. "
                "Do not write the answer or a draft before this call. The next dedicated "
                "response writes the complete cited answer. Do not skip requested calculations."
            ),
            "inputSchema": {"json": BeginAnswerInput.model_json_schema()},
        }
    }
    found["compose_answer"] = {
        "toolSpec": {
            "name": "compose_answer",
            "description": (
                "Finish a grounded answer in sections. Use exact IDs from host_answer_references "
                "or returned document/graph/question IDs. Put source explanations and project "
                "definitions or calculations in separate sections. The host adds basis labels; "
                "do not invent approval status. Call this alone, after all reads/calculations."
            ),
            "inputSchema": {"json": GroundedAnswer.model_json_schema()},
        }
    }
    return found


class ModelTools:
    def __init__(
        self,
        client: ProjectClient,
        bind: Callable[[ToolCall], None],
        check: Callable[[AgentTurn], Awaitable[None]],
        checkpoint: Callable[[AgentTurn], Awaitable[None]],
        *,
        poll_seconds: float = 0.5,
        same: Callable[[AgentTurn, int | None], Awaitable[bool]] | None = None,
    ) -> None:
        self.client, self.bind, self.check, self.checkpoint = client, bind, check, checkpoint
        # Whether a version a result was read from is the turn's knowledge (a
        # translation of it); None: only the turn's own version is.
        self.same = same
        self.poll_seconds = poll_seconds
        self._specs: dict[str, dict[str, Any]] = {}

    async def schemas(self) -> list[dict[str, Any]]:
        if not self._specs:
            self._specs = model_schemas(await self.client.tool_schemas())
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
        if call.name == "begin_answer":
            if sum("toolUse" in block for block in turn.messages[-1]["content"]) != 1:
                return {"tool_error": True, "message": "begin_answer must be the only final call"}
            if not turn.source_revisions:
                return {"tool_error": True, "message": "Read the requested source evidence first"}
            return {"status": "begin_answer", "message": "Write the final cited answer now."}
        if call.name == "compose_answer":
            if sum("toolUse" in block for block in turn.messages[-1]["content"]) != 1:
                return {"tool_error": True, "message": "compose_answer must be the only final call"}
            try:
                sections = resolve(turn, args)
            except ValueError as error:
                return {"tool_error": True, "message": str(error)}
            return {
                "status": "grounded_answer",
                "sections": [section.model_dump(mode="json") for section in sections],
                "message": rendered(sections, turn.response_language or "ko"),
            }
        if call.name == "clarify":
            # Each option must stand for an id this turn's tool results gave.
            asked = asked_back(args, turn.messages)
            if isinstance(asked, str):
                return {"tool_error": True, "message": asked}
            turn.clarification, turn.choices = asked
            return {
                "status": "needs_clarification",
                "clarification": turn.clarification.model_dump(mode="json"),
            }
        self.bind(call)
        if call.name in {"ask", "reply"}:
            args.update(model_id=turn.model_id, response_language=turn.response_language)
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
        if call.name == "explore_project_knowledge":
            args["manifest"] = turn.graph_manifest
        if call.name == "get_document_evidence":
            pin = turn.source_revisions.get(args.get("document_id", ""))
            if pin and pin.get("analysis_version") is not None:
                if args.get("analysis_version") not in (None, pin["analysis_version"]):
                    return {"tool_error": True, "message": "이 질문에서 읽은 자료 버전과 다릅니다."}
                args["analysis_version"] = pin["analysis_version"]
                # Unversioned list/literal stamps and analysis-resource stamps use
                # different encodings. The immutable analysis version is the pin.
                if pin.get("revision_kind") == "document":
                    args["source_revision"] = ""
                elif pin.get("source_revision"):
                    args["source_revision"] = pin["source_revision"]
            elif pin and pin.get("source_revision"):
                args["source_revision"] = pin["source_revision"]
        try:
            result = await self.client.call(call.name, **args)
            if (
                call.name
                in {
                    "list_metrics",
                    "get_metric",
                    "describe_knowledge",
                    "get_source_context",
                }
                and result.get("knowledge_version") == turn.knowledge_version
                and turn.knowledge_version is not None
            ):
                turn.graph_references[f"knowledge:{turn.knowledge_version}"] = {
                    "kind": "project",
                    "knowledge_version": turn.knowledge_version,
                    "label": "Project definitions",
                }
            if call.name == "explore_project_knowledge":
                basis = result["basis"]["knowledge_version"]
                # The graph's own version is the turn's, or a translation of it: never
                # another version's definitions (same_knowledge from the result's basis,
                # b94768e6c review #8; the active one may differ by then).
                if basis != turn.knowledge_version and not (
                    self.same is not None and await self.same(turn, basis)
                ):
                    return {
                        "tool_error": True,
                        "code": "knowledge.changed",
                        "message": "프로젝트 기준이 바뀌었습니다. 서로 다른 버전을 섞지 마세요.",
                    }
                if len(set(turn.graph_references) | {n["id"] for n in result["nodes"]}) > 400:
                    return {
                        "tool_error": True,
                        "message": "연결 범위를 좁혀서 필요한 지식만 조회하세요.",
                    }
                turn.graph_manifest = result["basis"]["manifest"]
                for node in result["nodes"]:
                    turn.graph_references[node["id"]] = {
                        "kind": node["evidence_kind"],
                        "label": node["label"][:180],
                        "manifest": turn.graph_manifest,
                        "knowledge_version": result["basis"]["knowledge_version"],
                        "scope": {key: value for key, value in node["scope"].items() if value},
                        "documents": sorted(
                            {p["document_id"] for p in node["provenance"] if p["kind"] == "source"}
                        ),
                    }
            if call.name in {"get_document_collection", "read_collection_table"} and result.get(
                "collection_source"
            ):
                source = result["collection_source"]
                previous_import = turn.collection_revisions.get(source["collection_id"])
                if previous_import is not None and previous_import != source["import_id"]:
                    return {
                        "tool_error": True,
                        "message": "이 질문에서 읽은 자료 묶음 버전과 다릅니다.",
                    }
                turn.collection_revisions[source["collection_id"]] = source["import_id"]
            if call.name in {
                "list_documents",
                "search_documents",
                "get_document_knowledge",
                "get_document_evidence",
                "get_document_collection",
                "explore_project_knowledge",
            }:
                found: dict[str, dict[str, Any]] = {}

                def scan(value: Any) -> None:
                    if isinstance(value, dict):
                        id = value.get("document_id", value.get("id"))
                        version = value.get("analysis_version")
                        revision = value.get("source_revision")
                        if isinstance(id, str) and (
                            isinstance(version, int) or isinstance(revision, str)
                        ):
                            found[id] = {
                                "claims_withheld": bool(value.get("claims_withheld")),
                                "publication_revision": value.get("publication_revision"),
                                "analysis_revision": value.get("analysis_revision"),
                                **(
                                    {"analysis_version": version}
                                    if isinstance(version, int)
                                    else {}
                                ),
                                **(
                                    {"source_revision": revision}
                                    if isinstance(revision, str)
                                    else {}
                                ),
                                "revision_kind": "analysis"
                                if (
                                    (
                                        call.name == "search_documents"
                                        and args.get("mode") == "semantic"
                                    )
                                    or (
                                        call.name == "get_document_evidence"
                                        and args.get("analysis_version")
                                    )
                                )
                                else "document",
                            }
                        for key, item in value.items():
                            if key != "read_with":
                                scan(item)
                    elif isinstance(value, list):
                        for item in value:
                            scan(item)

                scan(result)
                for id, pin in found.items():
                    prior = turn.source_revisions.get(id)
                    pin["historical"] = (
                        prior.get("historical", False)
                        if prior
                        else call.name == "get_document_evidence"
                        and call.arguments.get("analysis_version") is not None
                    )
                    same_versions = (
                        prior
                        and prior.get("analysis_version") is not None
                        and pin.get("analysis_version") is not None
                    )
                    changed = prior and (
                        prior["analysis_version"] != pin["analysis_version"]
                        if same_versions
                        else prior.get("source_revision") != pin.get("source_revision")
                    )
                    if changed:
                        return {
                            "tool_error": True,
                            "code": "source.revision_changed",
                            "message": (
                                "질문 중 자료 버전이 바뀌었습니다. "
                                "서로 다른 버전을 섞어 답하지 마세요."
                            ),
                        }
                    if (
                        prior
                        and prior.get("analysis_revision")
                        and not pin.get("analysis_revision")
                    ):
                        pin["analysis_revision"] = prior["analysis_revision"]
                turn.source_revisions.update(found)
                kept_from(turn, call.name, result)
            if turn.source_revisions or turn.graph_manifest:
                result["host_answer_references"] = list(references(turn).values())
            return result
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
                # What it is about to compute, said once as its SQL starts.
                advanced = narrate_plan(turn, result) or advanced
                # Keeping a worker lease is independent of how often UI progress changes.
                if advanced or renew_due(turn, datetime.now(UTC)):
                    await self.checkpoint(turn)
                if result["status"] == "split":
                    for part in result.get("parts", []):
                        if part not in turn.question_ids:
                            turn.question_ids.append(part)
                    parts = [
                        await self.client.call("get_question", question_id=part)
                        for part in result.get("parts", [])
                    ]
                    # A part settled is shown as it settles, its siblings still running.
                    counted = split_done(turn, call.id, parts)
                    planned = [narrate_plan(turn, part) for part in parts]
                    if (
                        note_ready(turn, call.id, {"status": "split", "part_results": parts})
                        or counted
                        or any(planned)
                    ):
                        await self.checkpoint(turn)
                    if any(p["status"] == "running" for p in parts):
                        await changes.wait(
                            max(0, (turn.deadline - datetime.now(UTC)).total_seconds())
                        )
                        continue
                    # A part asking of rows outside the default that another part found
                    # within it answers nothing instead (outside_parts).
                    result["part_results"] = settled(parts)
                    return result
                if result["status"] != "running":
                    return result
                await changes.wait(max(0, (turn.deadline - datetime.now(UTC)).total_seconds()))
