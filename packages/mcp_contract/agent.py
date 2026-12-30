"""First-party model tools. Remote MCP's discovery and schemas are unchanged."""

import asyncio
import copy
import time
from collections.abc import Awaitable, Callable, Iterable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from application.observing import ChangeWaiter
from application.questions import agent_commentary
from application.questions.agent_batch import terminal
from application.questions.agent_choices import asked_back
from application.questions.agent_evidence import kept_from
from application.questions.agent_models import AgentTurn, BeginAnswerInput, ClarifyInput, ToolCall
from application.questions.agent_service import renew_due
from application.questions.agent_steps import (
    narrate_agent,
    narrate_plan,
    note_ready,
    observe_calculation,
    split_done,
)
from application.questions.answer_grounding import (
    GroundedAnswer,
    quoted_by_results,
    references,
    rendered,
    resolve,
)
from application.questions.outside_parts import settled
from mcp_contract.client import McpCallError, ProjectClient

QUESTION_READS = 4
# The step a question ends with (answer.py), about a second long.
LAST_STEP = "review"
# Documents one composed answer may cite from its data results' evidence without having
# read them (_read_quoted): beyond these, it is told to read them itself.
QUOTED_READS = 4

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
        "get_related_knowledge",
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
        agent_commentary.FIELD: agent_commentary.schema(),
        **{k: v for k, v in schema.get("properties", {}).items() if k not in HIDDEN},
    }
    schema["required"] = [
        agent_commentary.FIELD,
        *(k for k in schema.get("required", []) if k not in HIDDEN),
    ]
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
                "Call this alone after reading enough evidence; its only input says "
                "whether the person asks for a procedure. "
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


def _divided(parts: Iterable[Any] | None) -> set[str]:
    """The parts that turned out to be several queries (question_runner._in_its_place)."""
    return {
        str(p["question_id"])
        for p in parts or ()
        if isinstance(p, dict) and p.get("status") == "split"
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
        same: Callable[[AgentTurn, int | None], Awaitable[bool]] | None = None,
        read: Callable[[AgentTurn], Awaitable[list[str]]] | None = None,
    ) -> None:
        self.client, self.bind, self.check, self.checkpoint = client, bind, check, checkpoint
        # Whether a version a result was read from is the turn's knowledge (a
        # translation of it); None: only the turn's own version is.
        self.same = same
        # What its model has read of the documents (agent_run.read_in_turn), whose words its
        # question back may be in; None: not known.
        self.read = read
        self.poll_seconds = poll_seconds
        self._specs: dict[str, dict[str, Any]] = {}

    async def schemas(self) -> list[dict[str, Any]]:
        if not self._specs:
            self._specs = model_schemas(await self.client.tool_schemas())
        return list(self._specs.values())

    @staticmethod
    def _rejected(call: ToolCall, message: str) -> dict[str, Any]:
        # Rejected before dispatch: an ask's preallocated ID names no data question, and
        # a turn listing it would leave its request waiting for a result never written.
        call.question_id = ""
        return {"tool_error": True, "message": message}

    @staticmethod
    def _commentary_error(turn: AgentTurn, call: ToolCall) -> dict[str, Any]:
        # Rejected before dispatch: its preallocated ID names no data question.
        # Do not leave a nonexistent result card beside the repaired call's result.
        call.question_id = ""
        # Sent back once: the next call goes on without a note (a model that keeps
        # writing an ungrounded one would otherwise spend the turn's model calls).
        turn.commentary_rejected = True
        return {
            "tool_error": True,
            "code": "agent.commentary_required",
            "message": (
                "Before starting research, retry with commentary: one short, single-line "
                "sentence in the requested response language saying what you will check "
                "for this question. Do not include results, private reasoning, tool names, "
                "internal IDs, SQL, or formulas. Preserve the user's relative-period words; "
                "do not add numeric dates, month names, counts, or filter interpretations. "
                "This tool call has not been started."
            ),
        }

    async def execute(self, turn: AgentTurn, call: ToolCall) -> dict[str, Any]:
        await self.schemas()
        args = dict(call.arguments)
        batch_item = next(
            (
                item
                for index, item in enumerate(turn.reply_batch)
                if call.id == f"user-reply-{index}"
            ),
            None,
        )
        if call.name == "reply" and batch_item is not None:
            args = batch_item.reply.model_dump(mode="json")
            args["question_id"] = batch_item.question_id
        elif (
            call.name == "reply"
            and call.id == "user-reply"
            and turn.reply is not None
            and not turn.reply_batch
        ):
            args = turn.reply.model_dump(mode="json")
            args["question_id"] = turn.reply_to
        else:
            spec = self._specs.get(call.name)
            if spec is None:
                return self._rejected(call, "도구 이름 또는 인자가 허용되지 않습니다.")
            schema = spec["toolSpec"]["inputSchema"]["json"]
            private_note = agent_commentary.FIELD in schema.get("properties", {})
            supplied = private_note and (
                call.commentary is not None or agent_commentary.FIELD in args
            )
            commentary = args.pop(agent_commentary.FIELD, call.commentary) if private_note else None
            if any(
                Draft202012Validator(
                    agent_commentary.execution_schema(schema) if private_note else schema
                ).iter_errors(args)
            ):
                return self._rejected(call, "도구 이름 또는 인자가 허용되지 않습니다.")
            if call.name == "get_question" and args.get("question_id") not in {
                *turn.question_ids,
                *turn.earlier_results,
            }:
                return {
                    "tool_error": True,
                    "message": "이 대화의 데이터 질문만 조회할 수 있습니다.",
                }
            needs_note = call.commentary_required and not agent_commentary.spoken(turn)
            if (
                needs_note
                and turn.commentary_rejected
                and not (
                    supplied
                    and agent_commentary.valid(commentary)
                    and agent_commentary.grounded(commentary, turn.question)
                )
            ):
                # Sent back once for its note already: research goes on without one.
                supplied = needs_note = False
            if (supplied and not agent_commentary.valid(commentary)) or (
                needs_note and not supplied
            ):
                return self._commentary_error(turn, call)
            if needs_note:
                if not agent_commentary.grounded(commentary, turn.question):
                    return self._commentary_error(turn, call)
                # A valid tool input still needs current authority before any public words.
                await self.check(turn)
                if not narrate_agent(
                    turn,
                    [
                        {"text": commentary},
                        {"toolUse": {"toolUseId": call.id, "name": call.name, "input": args}},
                    ],
                ):
                    return self._commentary_error(turn, call)
                # Durable before dispatch: reconnects reuse this one accepted sentence.
                await self.checkpoint(turn)
        # Data calls recheck immediately before every POST, including admission
        # retries, below. Only local argument preparation precedes that boundary.
        if call.name not in {"ask", "reply"}:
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
            await self._read_quoted(turn, call, args)
            try:
                sections = resolve(turn, args)
            except ValueError as error:
                # Beside what is wrong with it, all that its sections may cite.
                return {
                    "tool_error": True,
                    "message": f"{error}. Write every section again.",
                    "host_answer_references": list(references(turn).values()),
                }
            return {
                "status": "grounded_answer",
                "sections": [section.model_dump(mode="json") for section in sections],
                "message": rendered(sections, turn.response_language or "ko"),
            }
        if call.name == "clarify":
            # Each option must stand for an id this turn's tool results gave.
            given = await self.read(turn) if self.read is not None else ["document:"]
            asked = asked_back(args, turn.messages, given)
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
                        else:
                            # Refused before intake: the pre-recorded ID names no question.
                            call.question_id = ""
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
            try:
                return await self._wait_question(turn, call)
            except McpCallError as error:
                if batch_item is None:
                    raise
                # Keep an accepted job's fixed ID even when a later read fails.
                # The host batch records this item and can continue independent replies.
                return {
                    "tool_error": True,
                    "status_code": error.status,
                    "question_id": call.question_id,
                    "message": error.detail,
                }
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
                # another version's definitions (same_knowledge from the result's basis;
                # the active one may differ by then).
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
                # The documents a document or a table is connected to: read once and
                # checked again before the answer resting on them is shown.
                "get_related_knowledge",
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
            # The references an answer may cite, once there is one: a document's, the
            # graph's, or the project's definitions read (knowledge:{version}), without
            # which a definition's answer cannot name what it rests on.
            if turn.source_revisions or turn.graph_manifest or turn.graph_references:
                result["host_answer_references"] = list(references(turn).values())
            return result
        except McpCallError as error:
            return {"tool_error": True, "status_code": error.status, "message": error.detail}

    async def _read_quoted(self, turn: AgentTurn, call: ToolCall, args: dict[str, Any]) -> None:
        """Read what a composed section cites from a data result's own evidence.

        A data result names the documents it rests on, with their IDs, and a section may cite
        one by that ID. A document is a source of the turn only once a document tool read it:
        its access checked, its revision pinned. So the host reads the passage quoted, as the
        model was told to until 2026-12-23: a simple count whose value names a document gave
        took two to five more model calls to say so. One that cannot be read now stays
        unknown, and its section is refused as before."""
        known = references(turn)
        cited = {ref for section in args["sections"] for ref in section["references"]} - set(known)
        quoted = quoted_by_results(turn)
        if not cited or len(cited) > QUOTED_READS or not cited <= set(quoted):
            return
        for document in sorted(cited):
            await self.execute(
                turn,
                ToolCall(
                    id=call.id,
                    name="get_document_evidence",
                    arguments={"document_id": document, "segment_index": quoted[document]},
                ),
            )
        self.bind(call)

    def watch_replies(self) -> AbstractAsyncContextManager[ChangeWaiter]:
        return self.client.watch("question", "", self.poll_seconds)

    async def start_reply(self, turn: AgentTurn, call: ToolCall) -> dict[str, Any]:
        """One private batch POST; no wait or retry may hold up other accepted jobs."""
        item = next(
            (
                item
                for index, item in enumerate(turn.reply_batch)
                if call.id == f"user-reply-{index}"
            ),
            None,
        )
        if call.name != "reply" or item is None:
            raise ValueError("기록된 묶음 응답이 아닙니다.")
        args = item.reply.model_dump(mode="json")
        args.update(
            question_id=item.question_id,
            model_id=turn.model_id,
            response_language=turn.response_language,
        )
        await self.check(turn)
        self.bind(call)
        try:
            return await self.client.call("reply", **args)
        except McpCallError as error:
            if error.status >= 500:
                try:
                    return await self.client.call("get_question", question_id=call.question_id)
                except McpCallError as recovery:
                    if recovery.status in {401, 403}:
                        return self._read_error(recovery, call.question_id)
            return self._read_error(error, call.question_id)

    @staticmethod
    def _read_error(error: BaseException, question_id: str) -> dict[str, Any]:
        if not isinstance(error, McpCallError):
            raise error
        return {
            "tool_error": True,
            "status_code": error.status,
            "question_id": question_id,
            "message": error.detail,
        }

    async def poll_replies(self, calls: list[ToolCall]) -> list[dict[str, Any]]:
        """One joined fresh sweep, without binding a call or changing host state."""
        roots, children = await self._sweep(calls)
        if _divided(children.values()):
            # Its question lists that part's queries in its place by now.
            roots, children = await self._sweep(calls)
        results = []
        for call, root in zip(calls, roots, strict=True):
            if isinstance(root, BaseException):
                results.append(self._read_error(root, call.question_id))
                continue
            result = dict(root)
            if root.get("status") == "split" and not root.get("withheld"):
                parts = [children[child] for child in root.get("parts", [])]
                # A recoverable earlier child read must not hide a later denial
                # in this joined sweep. The host fences fatal outcomes first.
                denied = next(
                    (
                        p
                        for p in parts
                        if (isinstance(p, McpCallError) and p.status in {401, 403})
                        or (isinstance(p, dict) and terminal(p))
                    ),
                    None,
                )
                failure = next((p for p in parts if isinstance(p, BaseException)), None)
                if denied is not None:
                    result = (
                        self._read_error(denied, call.question_id)
                        if isinstance(denied, BaseException)
                        else dict(denied)
                    )
                    result.update(question_id=call.question_id, parts=root.get("parts", []))
                elif failure is not None:
                    result = self._read_error(failure, call.question_id)
                    result["parts"] = root.get("parts", [])
                else:
                    result["part_results"] = settled([p for p in parts if isinstance(p, dict)])
            results.append(result)
        return results

    async def _sweep(
        self, calls: list[ToolCall]
    ) -> tuple[list[dict[str, Any] | BaseException], dict[str, dict[str, Any] | BaseException]]:
        """The calls' questions, and the parts of those that were split, by their IDs."""
        roots = await self._read_outcomes([call.question_id for call in calls])
        child_ids = list(
            dict.fromkeys(
                child
                for root in roots
                if isinstance(root, dict) and root.get("status") == "split"
                for child in root.get("parts", [])
            )
        )
        return roots, dict(zip(child_ids, await self._read_outcomes(child_ids), strict=True))

    async def _read_outcomes(self, question_ids: list[str]) -> list[dict[str, Any] | BaseException]:
        unique = list(dict.fromkeys(question_ids))
        limit = asyncio.Semaphore(QUESTION_READS)

        async def read(question_id: str) -> dict[str, Any]:
            async with limit:
                return await self.client.call("get_question", question_id=question_id)

        values = await asyncio.gather(
            *(read(question_id) for question_id in unique), return_exceptions=True
        )
        found = dict(zip(unique, values, strict=True))
        return [found[question_id] for question_id in question_ids]

    async def _read_questions(self, question_ids: list[str]) -> list[dict[str, Any]]:
        """One fresh poll, joined before any results change the turn or its progress."""
        results = []
        for value in await self._read_outcomes(question_ids):
            if isinstance(value, BaseException):
                # Await every started read, then preserve the previous input-order error.
                raise value
            results.append(value)
        return results

    def _until_read(self, turn: AgentTurn, running: list[dict[str, Any]]) -> float:
        """The longest to wait before `running` are read again, told of no change. Word of
        a change comes up to 2 s after it: questions at their last step are read again
        sooner, for their answer not to be waited for once it is there."""
        left = max(0.0, (turn.deadline - datetime.now(UTC)).total_seconds())
        ending = all(question.get("step") == LAST_STEP for question in running)
        return min(left, self.poll_seconds) if ending else left

    async def _wait_question(self, turn: AgentTurn, call: ToolCall) -> dict[str, Any]:
        # Observe this user's questions, including split children whose IDs arrive later.
        # Only durable reads follow a wake-up; ask/reply is never repeated by this loop.
        divided: set[str] = set()
        async with self.client.watch("question", "", self.poll_seconds) as changes:
            while True:
                await self.check(turn)
                result = await self.client.call("get_question", question_id=call.question_id)
                if result.get("withheld"):
                    preview_changed = observe_calculation(turn, call.id, result)
                    if narrate_plan(turn, result) or preview_changed:
                        await self.checkpoint(turn)
                    return result
                # No child result or progress is published from a partly failed poll.
                parts = (
                    await self._read_questions(result.get("parts", []))
                    if result["status"] == "split"
                    else None
                )
                if again := _divided(parts) - divided:
                    # Its question lists that part's queries in its place by now.
                    divided |= again
                    continue
                advanced = turn.advance(
                    "review" if result.get("step") == "review" else "query",
                    call.id,
                    stage=str(result.get("stage", "")),
                    step=str(result.get("step", "")),
                )
                # What it is about to compute, said once as its SQL starts.
                advanced = narrate_plan(turn, result) or advanced
                advanced = observe_calculation(turn, call.id, result) or advanced
                # Keeping a worker lease is independent of how often UI progress changes.
                if advanced or renew_due(turn, datetime.now(UTC)):
                    await self.checkpoint(turn)
                if parts is not None:
                    known_parts = len(turn.question_ids)
                    for part in result.get("parts", []):
                        if part not in turn.question_ids:
                            turn.question_ids.append(part)
                    # A part settled is shown as it settles, its siblings still running.
                    counted = split_done(turn, call.id, parts)
                    planned = [narrate_plan(turn, part) for part in parts]
                    previews = [observe_calculation(turn, call.id, part) for part in parts]
                    if (
                        note_ready(turn, call.id, {"status": "split", "part_results": parts})
                        or counted
                        or any(planned)
                        or any(previews)
                        or len(turn.question_ids) != known_parts
                    ):
                        await self.checkpoint(turn)
                    # A completed sibling can already settle an outside-default ask.
                    # Otherwise the person's choice must not wait for a slow sibling.
                    # Every child remains durable and owned by this turn; completing
                    # orchestration on the choice does not cancel those worker jobs.
                    result["part_results"] = settled(parts)
                    if any(
                        p.get("status") == "needs_clarification" and not p.get("withheld")
                        for p in result["part_results"]
                    ):
                        return result
                    if running := [p for p in parts if p["status"] == "running"]:
                        await changes.wait(self._until_read(turn, running))
                        continue
                    return result
                if result["status"] != "running":
                    return result
                await changes.wait(self._until_read(turn, [result]))
