"""Bounded Claude/tool loop. Ports make the exact loop usable by comparison evaluations."""

import asyncio
import copy
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from mcp_contract.model_data import model_data

from application.knowledge.knowledge_store import same_knowledge
from application.questions import agent_commentary
from application.questions.agent_batch import BatchTools
from application.questions.agent_batch import run as run_batch
from application.questions.agent_context import (
    COMPACT_AT,
    COMPACT_TO,
    MIN_ROOM,
    answered_text,
    compact,
    gathered,
    gathered_by_id,
    model_messages,
    model_result,
    read_anything,
    sources_read,
    whole,
)
from application.questions.agent_counts import row_cuts, sections_held, text_held
from application.questions.agent_errors import ModelUnavailable
from application.questions.agent_evidence import cited
from application.questions.agent_figures import hold, results_read, shown_so_far, stored_table
from application.questions.agent_models import AgentTurn, Phase, PublishedSection, ToolCall
from application.questions.agent_service import AgentService, renew_due
from application.questions.agent_steps import (
    answered_parts,
    close,
    first_result_ms,
    narrate_agent,
    narrate_data,
    narrate_plan,
    note_ready,
    split_done,
    step_to,
    thinking,
    total_ms,
    unsay_compose,
    writing_answer,
)
from application.questions.agent_store import TurnChanged, TurnGuard
from application.questions.agent_words import (
    leaks,
    names_read,
    tool_results,
    untrusted,
    versions_read,
)
from application.questions.answer_grounding import (
    BUDGET,
    AnswerSection,
    left_to_read,
    parts_read,
    references,
    rendered,
    resolve,
    standing,
)
from application.questions.emf import say
from application.questions.outside_parts import found_values, settled_against
from application.questions.question_store import AnsweredScope
from application.questions.response_metrics import server_finished
from application.refusals import Refused
from core.bedrock import MAX_OUTPUT_TOKENS
from core.bedrock import model as model_name
from core.prompts import text
from core.query.data_dates import checked
from core.query.firewall import EVERYTHING
from core.query.said_figures import Results, Table
from core.query.tooluse import as_declared
from core.response_language import ResponseLanguage, response_instruction
from core.untrusted import BLOCK


def system() -> list[dict[str, Any]]:
    """The agent's system blocks: its rules (question/agent/system), then what it reads."""
    return [{"text": text("question/agent/system")}, BLOCK]


log = logging.getLogger(__name__)
WRAP_UP = (
    "This turn is at its limit: its context is nearly full or this is its last response. "
    "Answer now from the results already gathered, saying what remains unchecked; call no "
    "further tool except the offered final-answer tool (begin_answer or compose_answer)."
)
# The wrap-up of a turn that has asked no data question: its one ask is still admitted
# (_admitted), so the model is told it may still ask the data part (told to call no
# tool, it composed "the data was not read").
WRAP_UP_UNASKED = (
    "This turn is at its limit: its context is nearly full or this is its last response. "
    "If the question asks for figures or records from the database and no ask has run, "
    "call ask once now for that part. Otherwise answer now from the results already "
    "gathered, saying what remains unchecked; use the offered final-answer tool "
    "(begin_answer or compose_answer)."
)
# Said once the documents' share of a turn is spent while no data question has run
# (ten document calls used up the turn, the wrap-up dropped the data question, and the
# answer said the data was never read).
DOCUMENTS_SPENT = (
    "Document reading for this turn is at its limit. If the question asks for figures "
    "or records from the database, call ask now for that part; otherwise answer from what "
    "was read. Call no further document tool."
)
# What a turn is asked for once its review found a part missing: to read or compute it, or,
# with nothing left to do either with, to write it from what it read. Asked to read it and, in
# the same message, to read no more, a turn wrote its answer again twice and added nothing
# (2026-12-31).
REPAIR = (
    "Some requested parts remain incomplete. Read or compute only the missing "
    "parts, keeping the original customer, service and period. Never replace "
    "a requested procedure by a related one. If you cannot complete a part, "
    "say exactly what remains unavailable."
)
REWRITE = (
    "Some requested parts remain incomplete, and nothing more can be read or computed in "
    "this turn. Write the answer again with those parts completed from the results above, "
    "keeping the rest of it. Never replace a requested procedure by a related one. Where the "
    "results do not hold a part, say exactly what remains unavailable."
)
# The turn's room kept for a data question while none has run: its tool call, and the
# response that asks it (the compose after it is RESERVED's).
DATA_ROOM = 1
# get_document_evidence reads of one response counted as one tool call, up to this many:
# a batch is one look at the documents.
EVIDENCE_BATCH = 4
DATA_TOOLS = frozenset({"ask", "reply"})
# What a turn answered from what it gathered says, by the limit it reached.
GATHERED_NOTES = {
    "context": {
        "ko": "문맥 한도에 도달해, 여기까지 확인한 결과로 답했습니다.",
        "en": "The context limit was reached; this answer uses the results gathered so far.",
        "ja": "文脈の上限に達したため、ここまでに確認した結果で回答しました。",
    },
    "calls": {
        "ko": "이번 질문의 작업 한도에 도달해, 여기까지 확인한 결과로 답했습니다.",
        "en": "This question's work limit was reached; this answer uses the results gathered "
        "so far.",
        "ja": "この質問の作業上限に達したため、ここまでに確認した結果で回答しました。",
    },
    # Sections of the answer whose basis did not hold were left out (_answer_standing).
    "basis": {
        "ko": "근거를 확인하지 못한 설명은 제외했습니다.",
        "en": "Explanations whose basis could not be confirmed were left out.",
        "ja": "根拠を確認できなかった説明は除きました。",
    },
}
# The compositions of one turn refused for what they cite before it is answered with what
# stands of the last: each writes the whole answer again, about half a minute.
REFUSED_AT_MOST = 2
# A turn that read documents but could not compose from them says which it read.
READ_NOTES = {
    "ko": "답을 정리하지 못했습니다. 이 질문에서 확인한 자료는 다음과 같습니다.",
    "en": "The answer could not be composed. The documents this question read are:",
    "ja": "回答をまとめられませんでした。この質問で確認した資料は次のとおりです。",
}
REPLY_FAILED = {
    "ko": "선택한 조건으로 계산을 완료하지 못했습니다.",
    "en": "The calculation could not be completed with the selected conditions.",
    "ja": "選択した条件で計算を完了できませんでした。",
}
FINAL_TOOLS = frozenset({"compose_answer", "begin_answer", "clarify"})
# Research responses choose tools or the small begin_answer transition. Raising their
# cap would reserve the final answer's quota on every lookup without helping delivery.
SOURCE_RESPONSE_TOKENS = 4096
# Preserve the known working cap for other configured Claude models. The currently
# offered 5.5 models support MAX_OUTPUT_TOKENS (core.bedrock); only their final writer
# gets more room for Korean prose plus the structured references and any reasoning.
FORCED_COMPOSE_TOKENS = 4096
FINAL_COMPOSE_TOKENS = 12_288
LONG_COMPOSE_MODELS = frozenset(
    {
        "anthropic.claude-sonnet-5-5",
        "anthropic.claude-opus-5-5",
        "anthropic.claude-haiku-5-5",
    }
)


def composition_tokens(turn: AgentTurn) -> int:
    ceiling = (
        min(FINAL_COMPOSE_TOKENS, MAX_OUTPUT_TOKENS)
        if model_name(turn.model_id) in LONG_COMPOSE_MODELS
        else FORCED_COMPOSE_TOKENS
    )
    return max(turn.limits.output_tokens, ceiling)


def response_tokens(turn: AgentTurn, forced: str | None = None) -> int:
    """The per-response cap, distinct from the turn's accumulated output tokens. A response
    after the parts of a split question is most often its answer, of every part: written
    under the cap of a lookup, one of four parts came within 200 tokens of it in twelve
    writings and was cut in another, and the half minute it took was spent again."""
    if forced == "compose_answer":
        return composition_tokens(turn)
    return (
        max(turn.limits.output_tokens, SOURCE_RESPONSE_TOKENS)
        if turn.source_revisions or parts_read(turn)
        else turn.limits.output_tokens
    )


def budget_state(turn: AgentTurn) -> dict[str, Any]:
    """Quantities only: diagnostics must not copy questions, tool arguments or source text."""
    return {
        "configured": turn.limits.model_dump(),
        "used": {
            "model_calls": turn.model_calls,
            "charged_tool_calls": spent(turn),
            "raw_tool_calls": len(turn.calls),
            "data_calls": sum(call.name in DATA_TOOLS for call in turn.calls),
            "input_tokens": turn.input_tokens,
            "output_tokens_total": turn.output_tokens,
            "elapsed_ms": max(
                0, round((datetime.now(UTC) - turn.created_at).total_seconds() * 1000)
            ),
        },
    }


def limit_observed(
    resource: str, used: int | None, maximum: int | None, *, action: str, reason: str = ""
) -> None:
    from core.query.execution_trace import span

    with span(
        "agent.limit", resource=resource, used=used, maximum=maximum, action=action, reason=reason
    ):
        pass


# Model calls kept back from the agent's own choices for the host's final compose.
RESERVED = 1


def reserved(schemas: list[dict[str, Any]]) -> int:
    """The model calls kept for a final compose: none when no compose tool is offered."""
    offered = any(s.get("toolSpec", {}).get("name") == "compose_answer" for s in schemas)
    return RESERVED if offered else 0


CONTEXT_FULL = "이번 질문의 문맥 한도에 도달했습니다."


def _counted(names: list[str]) -> int:
    """The tool calls one response's calls count as: its document evidence reads one per
    EVIDENCE_BATCH, every other call one."""
    evidence = sum(n == "get_document_evidence" for n in names)
    return len(names) - evidence + -(-evidence // EVIDENCE_BATCH)


def spent(turn: AgentTurn) -> int:
    """The tool calls the turn has spent toward its limit (_counted per response); a call
    the host ran for the person (their reply) is one."""
    used = 0
    for message in turn.messages:
        if message.get("role") == "assistant":
            used += _counted(
                [b["toolUse"]["name"] for b in message.get("content", []) if "toolUse" in b]
            )
    return used + sum(c.id == "user-reply" for c in turn.calls)


def more_to_do(turn: AgentTurn) -> bool:
    """Whether the turn may still read or compute: a response and a tool call are left for it
    before the ones its answer takes (_run sets wrap_up where they are not)."""
    if not hasattr(turn, "limits"):
        return True
    return (
        not getattr(turn, "wrap_up", False)
        and getattr(turn, "model_calls", 0) + RESERVED + 1 < turn.limits.model_calls
        and spent(turn) + 1 < turn.limits.tool_calls
    )


def with_original_question(schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Offer the agent a reference to the current question for one whole calculation.

    Keep MCP's real schema untouched. The reference is resolved locally, before
    validation and persistence, only on this response and only for a single ask.
    """
    for index, tool in enumerate(schemas):
        if tool.get("toolSpec", {}).get("name") != "ask":
            continue
        ask = copy.deepcopy(tool)
        schema = ask["toolSpec"]["inputSchema"]["json"]
        if "question" not in schema.get("required", []):
            return schemas
        schema["required"].remove("question")
        schema["properties"]["use_original"] = {
            "type": "boolean",
            "description": (
                "For a standalone data request, even with multiple related parts, use true "
                "and omit question to send the person's complete message verbatim. This holds "
                "too when they ask for the definitions or basis used: the engine reads the "
                "approved definitions itself, and its result says which it applied. Call ask "
                "alone. For part of it or a rewrite, supply question and omit this flag."
            ),
        }
        # The streaming provider rejects composition at a tool schema's root.
        # Accept exactly one reference in the host. Every other input still
        # goes through MCP's unchanged required-question schema.
        return [*schemas[:index], ask, *schemas[index + 1 :]]
    return schemas


def input_schema(schemas: list[dict[str, Any]], name: str) -> dict[str, Any]:
    """The arguments the tool `name` declares; none for a tool that is not offered."""
    for schema in schemas:
        if offers([schema], name):
            return dict(schema["toolSpec"].get("inputSchema", {}).get("json", {}))
    return {}


def offers(schemas: list[dict[str, Any]], name: str) -> bool:
    return any(s.get("toolSpec", {}).get("name") == name for s in schemas)


def data_asked(turn: AgentTurn) -> bool:
    """Whether the turn ran a data question, or holds a data answer."""
    return any(c.name in DATA_TOOLS for c in turn.calls) or bool(gathered(turn.messages))


# The keys a tool's result says the data's ends by (an answer's notes: period.no_data,
# period.covered_until, period.no_data_before).
_ENDS = ("newest", "earliest", "covered_until", "covered_from")


def measured_in(turn: AgentTurn) -> set[str]:
    """The data's first and newest days the turn's tool results say, as measured."""
    from core.query.data_dates import days

    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in _ENDS and isinstance(item, str):
                    found.append(item)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for call in turn.calls:
        walk(call.result)
    # Completed calls move their results into the transcript and clear the
    # temporary slots before the final response is checked.
    for result in tool_results(turn.messages):
        walk(result)
    return days(found)


@dataclass
class ModelReply:
    content: list[dict[str, Any]]
    input_tokens: int = 0
    output_tokens: int = 0
    usd: float | None = 0
    stop: str = "end_turn"


class AgentModel(Protocol):
    async def complete(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        output_tokens: int,
    ) -> ModelReply: ...


@runtime_checkable
class ComposingAgentModel(Protocol):
    """A model that can be made to answer by one named tool (the host's final compose)."""

    async def complete(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        output_tokens: int,
        *,
        forced: str | None = None,
    ) -> ModelReply: ...


@runtime_checkable
class LocalizedAgentModel(Protocol):
    def with_language(self, language: ResponseLanguage) -> AgentModel: ...


@runtime_checkable
class StreamingAgentModel(Protocol):
    async def stream(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        output_tokens: int,
        on_text: Callable[[str], Awaitable[None]],
    ) -> ModelReply: ...


@runtime_checkable
class StreamingComposingAgentModel(Protocol):
    async def stream_compose(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        output_tokens: int,
        on_section: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        low_latency: bool = False,
    ) -> ModelReply: ...


def tool_phase(name: str) -> Phase:
    if name in {"begin_answer", "compose_answer"}:
        return "compose"
    if name == "clarify":
        return "understand"
    if name in {"ask", "reply"}:
        return "query"
    if name == "get_question":
        return "review"
    if name in {
        "list_document_collections",
        "get_document_collection",
        "read_collection_table",
        "list_documents",
        "search_documents",
        "get_document_knowledge",
        "get_document_evidence",
        "get_related_knowledge",
    }:
        return "documents"
    return "knowledge"


class AgentTools(Protocol):
    async def schemas(self) -> list[dict[str, Any]]: ...
    async def execute(self, turn: AgentTurn, call: ToolCall) -> dict[str, Any]: ...


# The tools whose result is a data question's: asked, replied to, or read again by its id.
SETTLED_TOOLS = DATA_TOOLS | {"get_question"}


def ended_asking(turn: AgentTurn) -> bool:
    """Whether `turn` ended on a data question's card (person_asked: the person is to
    answer it), not on an answer composed after it: a part's card a later result settled
    (outside_parts) or the agent answered past is no question the turn asks."""
    for call in reversed(turn.calls):
        if call.result is None:
            continue
        return call.name in SETTLED_TOOLS and call.result.get("status") == "needs_clarification"
    return False


def person_asked(result: dict[str, Any]) -> dict[str, Any] | None:
    """The clarification a tool's result leaves for the person: a data question's (or its
    first part's, when it was split) or the agent's own `clarify`. None: nothing is asked."""
    if result.get("status") == "needs_clarification":
        return dict(result.get("clarification") or {})
    if result.get("status") == "split":
        for part in result.get("part_results") or []:
            if isinstance(part, dict) and part.get("status") == "needs_clarification":
                return dict(part.get("clarification") or {})
    return None


def said(turn: AgentTurn) -> None:
    """Count the internal names the final words say (agent_words): a metric per model, never
    the names themselves, which may be the customer's."""
    found = leaks(turn.text, names_read(turn.messages), versions_read(turn.messages))
    if found:
        log.warning("agent.internal_names turn=%s count=%d", turn.id, len(found))
    say(
        {"AgentAnswers": 1, "AgentInternalNames": len(found)},
        {},
        [["Model"]],
        {"Model": turn.model_id or "unknown"},
    )


class StopTurn(Exception):
    pass


class TurnLimit(Exception):
    pass


class AgentLoop:
    # What the turn's words are held to (_results), of a transcript this many messages long.
    _read: tuple[tuple[object, ...], Results] | None = None

    def __init__(
        self,
        service: AgentService,
        model: AgentModel,
        tools: AgentTools,
        changed: Callable[[AgentTurn], Awaitable[None]] | None = None,
        validate_sources: Callable[[AgentTurn], Awaitable[None]] | None = None,
        record_trace: Callable[[Any], None] | None = None,
        review_coverage: Callable[[AgentTurn], Awaitable[dict[str, Any]]] | None = None,
        can_publish_sections: Callable[[AgentTurn], bool] | None = None,
    ) -> None:
        self.service, self.model, self.tools, self.changed = service, model, tools, changed
        self.validate_sources = validate_sources
        self.record_trace = record_trace
        self.review_coverage = review_coverage
        self.can_publish_sections = can_publish_sections
        self.plan_ahead: Callable[[str, str], bool] | None = None

    async def _plan_ahead(self, turn: AgentTurn) -> bool:
        try:
            if self.plan_ahead:
                return await asyncio.to_thread(self.plan_ahead, turn.project_id, turn.id)
        except Exception as error:
            log.warning("agent.ahead_failed turn=%s error=%s", turn.id, type(error).__name__)
        return False

    async def _coverage_ready(self, turn: AgentTurn, call_id: str = "") -> bool:
        if self.review_coverage is None or turn.clarification:
            return True
        from core.query.execution_trace import fingerprint

        # The checker may checkpoint before its provider call. Keep enough state
        # to resume this stage even after the tool result slots have been cleared.
        turn.answer_check_pending = True
        turn.answer_check_call = call_id
        await self.check(turn)
        digest = fingerprint(turn.text)
        if turn.answer_coverage.get("answer_hash") == digest:
            coverage = turn.answer_coverage
        elif turn.coverage_checks >= 2:
            coverage = {"state": "unverified", "requirements": []}
        else:
            coverage = await self.review_coverage(turn)
            if not coverage:
                turn.answer_check_pending, turn.answer_check_call = False, ""
                turn.completion_ready = True
                await self.checkpoint(turn)
                return True
            turn.coverage_checks += 1
        coverage["answer_hash"] = digest
        turn.answer_coverage = coverage
        await self.check(turn)
        more = more_to_do(turn)
        if (
            coverage.get("state") in {"partial", "unverified"}
            and coverage.get("requirements")
            and not getattr(turn, "coverage_repair_attempted", False)
            # What was shown as it was written is never rewritten: what it lacks is said
            # after it (can_publish_sections decided it before the answer was written, and
            # a finished answer may say otherwise: that a procedure was asked after all).
            and not getattr(turn, "published_sections", None)
            and (
                not hasattr(turn, "limits")
                or getattr(turn, "model_calls", 0) < turn.limits.model_calls
            )
            # Written again only where that can complete it: from what is still to be read or
            # computed, or from results the turn holds whole. What it lacks is said otherwise.
            and (more or whole(turn.messages))
        ):
            turn.coverage_repair_attempted = True
            turn.completion_ready = False
            turn.answer_check_pending, turn.answer_check_call = False, ""
            text = (REPAIR if more else REWRITE) + "\n" + untrusted(coverage)
            content = (
                [
                    {
                        "toolResult": {
                            "toolUseId": call_id,
                            "status": "error",
                            "content": [{"text": text}],
                        }
                    }
                ]
                if call_id
                else [{"text": text}]
            )
            batch = turn.messages[-1] if turn.messages else {}
            if (
                call_id
                and batch.get("role") == "user"
                and any(
                    block.get("toolResult", {}).get("toolUseId") == call_id
                    for block in batch.get("content", [])
                )
            ):
                batch["content"] = [
                    content[0] if block.get("toolResult", {}).get("toolUseId") == call_id else block
                    for block in batch["content"]
                ]
            else:
                turn.messages.append({"role": "user", "content": content})
            # The composed answer stays the fallback: a repair that cannot land (its
            # model calls spent, a tool error) answers with it and says what is missing
            # (the repair cleared it and the turn failed on its limit).
            turn.composed_fallback = {
                "text": turn.text,
                "sections": getattr(turn, "answer_sections", []),
            }
            turn.text = ""
            step_to(turn, "coverage_repair")
            await self.checkpoint(turn)
            return False
        missing = [
            item["requested"]
            for item in coverage.get("requirements") or []
            if item.get("status") != "complete"
        ]
        if missing:
            # A review that failed, or that the turn had no model call left for, names
            # nothing: a heading alone said the answer lacked something, and not what.
            labels = {
                "ko": "아직 확인하지 못한 요청",
                "en": "Requested parts not yet verified",
                "ja": "まだ確認できていない依頼内容",
            }
            line = labels.get(turn.response_language or "ko", labels["ko"])
            line += ": " + "; ".join(missing)
            turn.text += "\n\n" + line
            if shown := getattr(turn, "published_sections", None):
                # A page that was sent sections shows them alone: the line is one more,
                # after them.
                shown.append(
                    PublishedSection(
                        id=f"{turn.composition_id}:{len(shown)}",
                        index=len(shown),
                        text=line,
                        kinds=shown[-1].kinds,
                        references=[],
                    )
                )
        turn.completion_ready = True
        turn.answer_check_pending, turn.answer_check_call = False, ""
        await self.checkpoint(turn)
        return True

    async def _narrate(self, turn: AgentTurn, result: dict[str, Any]) -> None:
        """Say what a data result decided (agent_steps.narrate_data): the metrics its
        stored calculation measured are read from its question, no model asked; only of
        an answer its QuerySpec computed (one a later path answered keeps the spec that
        did not, for its fall-through alone)."""
        if not isinstance(result, dict):
            return
        measured: dict[str, list[str]] = {}
        for part_id in answered_parts(result):
            try:
                question = await asyncio.to_thread(
                    self.service.questions.get, turn.project_id, part_id
                )
            except Exception:  # narration never fails a turn
                question = None
            answer = question.answer if question else None
            spec = answer.spec if answer and answer.engine == "queryspec" else None
            if spec is not None:
                measured[part_id] = [m.metric for m in spec.measures if m.metric]
        narrate_data(turn, result, measured)

    async def _finish_child_reply(self, turn: AgentTurn, call: ToolCall) -> bool:
        """A child or explicit scope reply completes only its saved selected calculations."""
        original = await asyncio.to_thread(
            self.service.questions.get, turn.project_id, turn.reply_to
        )
        if original is None:
            return False
        if not original.parent_id and not (
            turn.reply
            and turn.reply.scope_selection_id
            and original.answer
            and original.answer.scope_selection
            and turn.reply.scope_selection_id == original.answer.scope_selection.id
        ):
            return False
        if original.asked_by != turn.user or original.conversation_id != turn.conversation_id:
            raise Refused(404, "선택한 질문을 찾을 수 없습니다.")
        result = call.result or {}
        if result.get("withheld"):
            raise Refused(403, "선택한 질문의 결과를 현재 권한으로 볼 수 없습니다.")
        if result.get("tool_error"):
            status = result.get("status_code", 502)
            raise Refused(
                status if isinstance(status, int) and 400 <= status <= 599 else 502,
                str(result.get("message") or "선택한 질문의 결과를 불러오지 못했습니다.")[:800],
            )
        if result.get("status") not in {"answered", "split", "chat"}:
            return False
        # The full answer is its permission-checked result card. The compact tool
        # preview must not become a claim that the original multi-service ask is done.
        # Persist the terminal decision so reconnect cannot restart the broad planner.
        turn.reply_applied, turn.completion_ready = True, True
        turn.text = ""
        await self.checkpoint(turn)
        return True

    @staticmethod
    def _guard_batch_result(result: dict[str, Any]) -> None:
        """A checkpointed refusal or cancellation is still terminal after a restart."""
        code = result.get("status_code")
        if result.get("withheld") or code in {401, 403}:
            raise Refused(
                code if code in {401, 403} else 403,
                "현재 권한으로 확인 질문에 답할 수 없습니다.",
            )
        if result.get("status") == "cancelled":
            raise StopTurn()

    async def _reply_batch(self, turn: AgentTurn) -> None:
        """Apply only reviewed choices; ordinary replies may occupy two query slots."""
        if isinstance(self.tools, BatchTools) and all(
            item.clarification.kind == "choice" and item.reply.selected_parts is None
            for item in turn.reply_batch
        ):
            await run_batch(
                turn,
                self.tools,
                check=self.check,
                checkpoint=self.checkpoint,
                guard=self._guard_batch_result,
                observe=self._observe_batch_call,
                finish=self._finish_batch_call,
            )
        else:
            # A scope selection may start two child lanes under one root slot.
            # Keep those batches, and older tool implementations, on the serial path.
            await self._reply_batch_serial(turn)
        failed = any(call.status == "failed" for call in turn.calls)
        turn.reply_applied, turn.completion_ready = True, True
        notices = {
            "ko": "일부 항목을 완료하지 못했습니다. 결과와 남아 있는 확인 항목을 확인해 주세요.",
            "en": (
                "Some items could not be completed. "
                "Check their results and the remaining questions."
            ),
            "ja": "一部の項目を完了できませんでした。結果と残りの確認項目を確認してください。",
        }
        turn.text = notices.get(turn.response_language or "ko", notices["ko"]) if failed else ""
        await self.checkpoint(turn)

    async def _observe_batch_call(
        self, turn: AgentTurn, call: ToolCall, result: dict[str, Any]
    ) -> None:
        if result.get("tool_error"):
            return
        phase: Phase = "review" if result.get("step") == "review" else "query"
        stage, step = str(result.get("stage", "")), str(result.get("step", ""))
        previous = next((p for p in reversed(turn.progress) if p.call_id == call.id), None)
        # Polling two unchanged jobs must not alternate the visible step or emit
        # fresh checkpoints just because their snapshots are visited in order.
        changed = previous is None or (previous.phase, previous.stage, previous.step) != (
            phase,
            stage,
            step,
        )
        if changed:
            turn.advance(phase, call.id, stage=stage, step=step)
        changed = narrate_plan(turn, result) or changed
        if result.get("status") == "split":
            known = len(turn.question_ids)
            for child in result.get("parts", []):
                if child not in turn.question_ids:
                    turn.question_ids.append(child)
            parts = result.get("part_results", [])
            changed = split_done(turn, call.id, parts) or changed
            for part in parts:
                changed = narrate_plan(turn, part) or changed
            changed = note_ready(turn, call.id, result) or changed
            changed = len(turn.question_ids) != known or changed
        if changed or renew_due(turn, datetime.now(UTC)):
            await self.checkpoint(turn)

    async def _finish_batch_call(
        self, turn: AgentTurn, call: ToolCall, result: dict[str, Any]
    ) -> None:
        code = result.get("status_code")
        forbidden = bool(result.get("withheld")) or code in {401, 403}
        cancelled = result.get("status") == "cancelled"
        call.status = (
            "failed"
            if forbidden
            or result.get("tool_error")
            or result.get("status") in {"failed", "cancelled", "not_answerable"}
            else "completed"
        )
        # Full results stay in their scoped Question resources, not duplicated
        # once per batch item in the turn's bounded checkpoint.
        call.result = model_result(result, min(turn.limits.result_bytes, 2000))
        # These small fields determine whether a reclaimed batch may continue;
        # no context-budget fallback is allowed to erase a terminal refusal.
        for field in ("status", "status_code"):
            if field in result:
                call.result[field] = result[field]
        if result.get("withheld"):
            call.result["withheld"] = str(result["withheld"])[:200]
        call.finished_at = datetime.now(UTC)
        call.elapsed_ms = int(
            (call.finished_at - (call.started_at or call.finished_at)).total_seconds() * 1000
        )
        if not forbidden and not cancelled:
            note_ready(turn, call.id, result)
            await self._narrate(turn, result)
        await self.checkpoint(turn)
        self._guard_batch_result(result)

    async def _reply_batch_serial(self, turn: AgentTurn) -> None:
        for index, _item in enumerate(turn.reply_batch):
            await self.check(turn)
            call_id = f"user-reply-{index}"
            call = next((value for value in turn.calls if value.id == call_id), None)
            if call is None:
                call = ToolCall(
                    id=call_id,
                    name="reply",
                    arguments={},
                    question_id=turn.question_id_for(call_id),
                )
                turn.calls.append(call)
            if call.finished_at is not None and call.status in {"completed", "failed"}:
                self._guard_batch_result(call.result or {})
                continue
            turn.status = "running"
            call.status, call.started_at = "running", call.started_at or datetime.now(UTC)
            turn.advance("query", call.id)
            # The durable intent and result ID precede the POST. A resumed unfinished
            # item uses that same ID, and intake recovers an already accepted reply.
            await self.checkpoint(turn)
            result = await self.tools.execute(turn, call)
            await self.check(turn)
            await self._finish_batch_call(turn, call, result)

    async def checkpoint(self, turn: AgentTurn) -> None:
        await asyncio.to_thread(self.service.save, turn)
        if self.changed:
            await self.changed(turn)

    async def response(
        self,
        turn: AgentTurn,
        schemas: list[dict[str, Any]],
        forced: str | None = None,
        *,
        retrying: bool = False,
    ) -> ModelReply:
        turn.draft = ""
        if not turn.calls:
            turn.advance("understand")
        elif turn.progress and turn.progress[-1].phase in {"query", "review", "wait"}:
            turn.advance("review")
        if forced is not None:
            if not turn.published_sections:
                turn.composition_id = f"{turn.id}:compose:{turn.model_calls}"
            turn.composition_pending = True
            step_to(turn, "composing")
        else:
            thinking(turn)
        if retrying:
            step_to(turn, "retrying_model")
        await self.checkpoint(turn)
        if turn.cancel_requested:
            # Its save read the cancel: no model call is started after it.
            raise StopTurn()
        flushed, written = 0.0, ""

        async def text(delta: str) -> None:
            nonlocal flushed, written
            if turn.source_revisions:
                # Source prose waits until its reference/basis checks pass; the runner
                # streaming it is alive all the same, so it keeps its lease.
                if renew_due(turn, datetime.now(UTC)):
                    await self.check(turn)
                    await asyncio.to_thread(self.service.save, turn, project=False)
                return
            written = (written + delta)[:16000]
            # Persist a recoverable response at most three times a second. The ordinary
            # Question is projected at work transitions and completion, not per token.
            if time.monotonic() - flushed < 0.35:
                return
            await self.check(turn)
            # A figure in doubt is put right before it is seen (agent_figures).
            results = await self._results(turn)
            turn.draft = await asyncio.to_thread(shown_so_far, written, results)
            if writing_answer(written):
                turn.advance("compose")
            await asyncio.to_thread(self.service.save, turn, project=False)
            flushed = time.monotonic()
            if self.changed:
                await self.changed(turn)

        model = self.model
        if turn.response_language is not None and isinstance(model, LocalizedAgentModel):
            model = model.with_language(turn.response_language)
        from core.query.execution_trace import span

        with span(
            "agent.model",
            call=turn.model_calls,
            forced=forced or None,
            output_tokens_limit=response_tokens(turn, forced),
        ):
            if forced == "compose_answer" and isinstance(model, StreamingComposingAgentModel):
                return await self._stream_composition(turn, model, schemas)
            # Keep the full schema set for budget accounting and execution, but source
            # gathering sees only the small transition tool, not a long answer argument.
            shown = [s for s in schemas if s.get("toolSpec", {}).get("name") != "begin_answer"]
            if turn.source_revisions and isinstance(model, StreamingComposingAgentModel):
                shown = [
                    s for s in schemas if s.get("toolSpec", {}).get("name") != "compose_answer"
                ]
            budget = response_tokens(turn, forced)
            messages = model_messages(turn.messages)
            if forced is not None and isinstance(model, ComposingAgentModel):
                # Not streamed: the forced call's text is its JSON input, never shown.
                return await model.complete(
                    turn.model_id,
                    messages,
                    schemas,
                    budget,
                    forced=forced,
                )
            if isinstance(model, StreamingAgentModel):
                return await model.stream(turn.model_id, messages, shown, budget, text)
            return await model.complete(turn.model_id, messages, shown, budget)

    async def _response_with_retry(
        self, turn: AgentTurn, schemas: list[dict[str, Any]], forced: str | None
    ) -> ModelReply:
        """Retry one empty provider failure within the turn's existing call budget."""
        from core.query.execution_trace import span

        try:
            return await self.response(turn, schemas, forced)
        except ModelUnavailable as error:
            if (
                not error.before_response
                or error.usage is not None
                or turn.draft
                or turn.published_sections
                or turn.model_calls
                >= turn.limits.model_calls - (0 if forced else reserved(schemas))
            ):
                raise
            # A lost provider reply may have been billed. Save this before waiting,
            # and never report only the successful retry's cost as the full cost.
            turn.model_usd = None
            await self.check(turn)
            step_to(turn, "retrying_model")
            await self.checkpoint(turn)
            with span("agent.model_retry", failed_call=turn.model_calls, reason=error.reason):
                await asyncio.sleep(0.75)
                # Cancellation, authority and deadline may change during the wait.
                await self.check(turn)
                turn.model_calls += 1
                # response checkpoints the new attempt and renews its lease.
                return await self.response(turn, schemas, forced, retrying=True)

    async def _stream_composition(
        self, turn: AgentTurn, model: StreamingComposingAgentModel, schemas: list[dict[str, Any]]
    ) -> ModelReply:
        pieces: list[dict[str, Any]] = []
        known = references(turn, earlier=False)
        # A section is shown as written: nothing after the composition may change it. Of
        # what may still change a composed section, a calculation's (sections_held: the
        # rows a cut result shows, never said as its count) depends on the calculations
        # the turn read, and the coverage review's repair on the turn as a whole
        # (can_publish_sections). A source or project section is never rewritten, so a
        # project definition read beside the sources (a list_metrics call) keeps
        # streaming; a turn that read a calculation does not.
        eligible = bool(
            turn.source_revisions
            and all(ref["kind"] != "calculation" for ref in known.values())
            and self.can_publish_sections
            and self.can_publish_sections(turn)
        )
        # A reconnect attaches to this durable prefix. A reclaimed writer reproduces
        # it exactly before appending; a different prefix is refused, never replaced.
        prior = [part.model_dump(mode="json") for part in turn.published_sections]
        messages = model_messages(turn.messages)
        if prior:
            messages = copy.deepcopy(messages)
            kept = [
                {"text": p["text"], "references": [r["id"] for r in p["references"]]} for p in prior
            ]
            instruction = {
                "text": "The following source sections were already delivered. "
                "Return them verbatim as the first sections, in this exact order, then append "
                "any remaining sections. Never rewrite or omit this prefix.\n" + untrusted(kept)
            }
            if messages and messages[-1]["role"] == "user":
                messages[-1]["content"].append(instruction)
            else:
                messages.append({"role": "user", "content": [instruction]})

        async def section(piece: dict[str, Any]) -> None:
            pieces.append(piece)
            if not eligible:
                if renew_due(turn, datetime.now(UTC)):
                    await self.check(turn)
                    await asyncio.to_thread(self.service.save, turn, project=False)
                return
            verified = resolve(turn, {"sections": pieces})
            await self.check(turn)
            index = len(pieces) - 1
            part = verified[-1]
            if "calculation" in part.kinds:
                # An earlier turn's result, the only one such a turn may cite. Nothing puts
                # a section right once it is shown: one in doubt is never shown.
                results = await self._results(turn)
                if await asyncio.to_thread(results.doubts, part.text):
                    raise ValueError("A section says what its earlier result does not")
            public = PublishedSection(
                id=f"{turn.composition_id}:{index}",
                index=index,
                text=part.text,
                kinds=part.kinds,
                references=[
                    {
                        key: value
                        for key, value in ref.items()
                        if key in {"id", "kind", "document_id"}
                    }
                    for ref in part.references
                ],
            )
            if index < len(prior):
                if public.model_dump(mode="json") != prior[index]:
                    raise ValueError("The final writer changed an already published section")
                return
            turn.published_sections.append(public)
            if turn.first_result_at is None:
                turn.first_result_at = datetime.now(UTC)
            await asyncio.to_thread(self.service.save, turn, project=False)
            if self.changed:
                await self.changed(turn)

        reply = await model.stream_compose(
            turn.model_id,
            messages,
            schemas,
            composition_tokens(turn),
            section,
            low_latency=eligible,
        )
        return reply

    async def check(self, turn: AgentTurn) -> None:
        """Whether the turn may go on: its lease, cancellation, deadline, reader's scope,
        knowledge and sources. Its reads are independent, so they are read at once; their
        outcomes are judged in this order all the same (a lost lease before a cancel,
        before a narrowed scope ...). It runs at each step and each published section,
        and read one after another its five reads, the sources' several among them, were
        a section's 1-7 s delay on a slow link."""

        async def sources() -> None:
            if self.validate_sources:
                await self.validate_sources(turn)

        guarded: Callable[[str, str, str], AgentTurn | TurnGuard] = getattr(
            self.service, "guard", self.service.get
        )
        latest, shown, rescoped, same, sourced = await asyncio.gather(
            asyncio.to_thread(guarded, turn.project_id, turn.id, turn.user),
            asyncio.to_thread(self.service.questions.get, turn.project_id, turn.id),
            asyncio.to_thread(
                self.service.rescoped, turn, check_evidence=self.validate_sources is None
            ),
            # A translation of the turn's knowledge is the same knowledge (same_knowledge).
            asyncio.to_thread(
                same_knowledge, self.service.knowledge, turn.project_id, turn.knowledge_version
            ),
            sources(),
            return_exceptions=True,
        )
        if isinstance(latest, BaseException):
            raise latest
        if latest.lease != turn.lease:
            raise TurnChanged()
        if isinstance(shown, BaseException):
            raise shown
        if latest.cancel_requested or (shown and shown.cancel_requested):
            turn.cancel_requested = True
            raise StopTurn()
        if datetime.now(UTC) >= turn.deadline:
            limit_observed(
                "seconds",
                max(0, int((datetime.now(UTC) - turn.created_at).total_seconds())),
                turn.limits.seconds,
                action="stop",
            )
            raise TurnLimit("실행 시간 한도에 도달했습니다.")
        if isinstance(rescoped, BaseException):
            raise rescoped
        if not rescoped:
            raise Refused(403, "데이터 접근 범위가 바뀌어 답변을 중단했습니다.")
        if isinstance(same, BaseException):
            raise same
        if not same:
            raise Refused(409, "지식 버전이 바뀌었습니다. 새 질문에서 다시 확인해 주세요.")
        if isinstance(sourced, BaseException):
            raise sourced

    async def run(self, turn: AgentTurn) -> None:
        from core.query.execution_trace import Trace, annotate, span, tracing

        trace = Trace(
            {
                "project_id": turn.project_id,
                "question_id": turn.id,
                "turn_id": turn.id,
                "conversation_id": turn.conversation_id,
                "accepted_at": turn.created_at.isoformat(),
                "logical_task_id": turn.reply_to or turn.continuation_of or turn.id,
                "parent_question_id": turn.reply_to or turn.continuation_of,
            }
        )
        with tracing(trace):
            try:
                with span("agent"):
                    await self._run(turn)
                    # The turn's own outcome: its span completes even when the turn fails.
                    annotate(
                        turn_status=turn.status,
                        turn_error=turn.error or None,
                        model_calls=turn.model_calls,
                        tool_calls=len(turn.calls),
                        tools=[call.name for call in turn.calls],
                        wrap_up=turn.wrap_up or None,
                        final_compose=turn.final_compose or None,
                        first_result_ms=first_result_ms(turn),
                        total_ms=total_ms(turn),
                        results_early=len(turn.ready) or None,
                        budget=budget_state(turn),
                    )
            finally:
                if self.record_trace:
                    try:
                        await asyncio.to_thread(self.record_trace, trace)
                    except Exception:
                        log.exception("agent.trace_missing turn=%s", turn.id)

    async def _run(self, turn: AgentTurn) -> None:
        # A checkpoint reserved this call but did not record its outcome. Preserve
        # possible billing even when cancellation/authority checks stop the resume.
        interrupted_review = turn.answer_check_pending or (
            turn.composition_pending and turn.final_compose == "sent"
        )
        if interrupted_review:
            turn.model_usd = None
        try:
            schemas = await self.tools.schemas()
            turn.advance("understand")
            if not turn.messages:
                turn.messages = [
                    {
                        "role": "user",
                        "content": [
                            {"text": f"Calendar reference day: {turn.reference_day} (Asia/Seoul)."},
                            {"text": turn.question},
                        ],
                    }
                ]
                await self.checkpoint(turn)
            # A response is checkpointed before any of its tools run. Resume completes
            # that response's pending tools before asking the model again.
            while True:
                await self.check(turn)
                # Checked again only past work since (a reply applied, tools run): a check
                # is some reads of the turn, its question, scope and knowledge, and the
                # first response waited on four with nothing between them.
                checked = True
                if turn.completion_ready:
                    # The final answer and its review were checkpointed together.
                    # Authority/source checks above still run, but no model call is needed.
                    break
                if turn.answer_check_pending:
                    turn.model_usd = None  # an interrupted provider call may have been billed
                    if await self._coverage_ready(turn, turn.answer_check_call):
                        said(turn)
                        break
                    continue
                if turn.reply_batch:
                    await self._reply_batch(turn)
                    break
                if turn.continuation_of and not turn.reply_applied and turn.reply is not None:
                    checked = False
                    parent = await asyncio.to_thread(
                        self.service.get, turn.project_id, turn.continuation_of, turn.user
                    )
                    if not await asyncio.to_thread(self.service.readable, parent):
                        raise Refused(403, "되묻기의 데이터 접근 범위가 바뀌었습니다.")
                    if parent.clarification is None:
                        raise Refused(409, "이어갈 선택지를 찾을 수 없습니다.")
                    option = turn.reply.option
                    choice: dict[str, Any] = (
                        {
                            key: value
                            for key, value in parent.clarification.options[option]
                            .model_dump(mode="json")
                            .items()
                            if key in {"label", "description"}
                        }
                        if option is not None
                        else {"text": turn.reply.text}
                    )
                    if option is not None and option < len(parent.choices):
                        # What the option stands for, for the next tool calls only.
                        choice["ref"] = parent.choices[option].ref
                    turn.messages[0]["content"].insert(
                        0,
                        {
                            "text": untrusted(
                                {
                                    "original_question": parent.question,
                                    "asked": parent.clarification.question,
                                    "user_clarification": choice,
                                    "reference_day": str(parent.reference_day),
                                }
                            )
                        },
                    )
                    turn.reply_applied = True
                    await self.checkpoint(turn)
                if turn.reply_to and not turn.reply_applied:
                    checked = False
                    # This call is from an actual UI reply, never invented by the model.
                    call = next(
                        (c for c in turn.calls if c.id == "user-reply"),
                        None,
                    )
                    if call is None:
                        call = ToolCall(
                            id="user-reply",
                            name="reply",
                            arguments={},
                            question_id=turn.question_id_for("user-reply"),
                        )
                        turn.calls.append(call)
                    await self.checkpoint(turn)
                    if call.result is None:
                        call.started_at = datetime.now(UTC)
                        turn.advance("query", call.id)
                        executed = await self.tools.execute(turn, call)
                        note_ready(turn, call.id, executed)
                        await self._narrate(turn, executed)
                        call.result = model_result(executed, turn.limits.result_bytes)
                        call.finished_at = datetime.now(UTC)
                        call.elapsed_ms = int(
                            (call.finished_at - call.started_at).total_seconds() * 1000
                        )
                        call.status = (
                            "failed"
                            if call.result.get("tool_error")
                            or call.result.get("status") in {"failed", "cancelled"}
                            else "completed"
                        )
                        await self.checkpoint(turn)
                    await self.check(turn)
                    asked = person_asked(call.result or {})
                    if asked is not None:
                        # A reply has the same terminal choice contract as ask.
                        # Keep its question resource; never feed the card to a model
                        # which could issue the original ask again.
                        turn.reply_applied, turn.completion_ready = True, True
                        turn.text = str(asked.get("question", ""))
                        await self.checkpoint(turn)
                        break
                    if (call.result or {}).get("status") == "cancelled":
                        raise StopTurn()
                    if (call.result or {}).get("status") in {"failed", "not_answerable"}:
                        turn.reply_applied, turn.completion_ready = True, True
                        turn.text = str(
                            (call.result or {}).get("message")
                            or (call.result or {}).get("error")
                            or REPLY_FAILED[turn.response_language or "ko"]
                        )
                        await self.checkpoint(turn)
                        break
                    if await self._finish_child_reply(turn, call):
                        break
                    # Reply is not advertised to the model. Give the host-executed reply's
                    # result as untrusted context, not a fake toolUse of an unavailable tool.
                    turn.messages[0]["content"].insert(
                        0,
                        {
                            "text": untrusted(
                                {
                                    "user_clarification_result": model_data(call.result)
                                    if call.result is not None
                                    else None
                                }
                            )
                        },
                    )
                    turn.reply_applied = True
                    call.result = None
                    await self.checkpoint(turn)
                if not checked:
                    await self.check(turn)
                if turn.messages[-1]["role"] == "assistant":
                    if not await self._tools(turn):
                        break
                    await self.check(turn)
                if turn.model_calls >= turn.limits.model_calls:
                    limit_observed(
                        "model_calls", turn.model_calls, turn.limits.model_calls, action="fallback"
                    )
                    await self._answer_gathered(turn, "calls", "모델 호출 한도에 도달했습니다.")
                    break
                if turn.model_calls + reserved(schemas) + 1 >= turn.limits.model_calls:
                    # The next response is the last before the one kept for a final compose.
                    turn.wrap_up = True
                self._keep_data_room(turn, schemas)
                offered = schemas
                if self.plan_ahead and not turn.model_calls and not turn.calls and not turn.wrap_up:
                    offered = with_original_question(schemas)
                if not await self._within_context(turn, offered):
                    break
                forced = (
                    "compose_answer"
                    if turn.final_compose == "due"
                    or turn.composition_pending
                    or self._last_composes(turn, schemas)
                    else None
                )
                if forced:
                    turn.final_compose = "sent"
                # The normal scope, source, context and budget checks precede any early
                # work. Never wait for the worker to acknowledge the request.
                planning = None
                if self.plan_ahead and not turn.model_calls and not turn.wrap_up and not forced:
                    planning = asyncio.create_task(self._plan_ahead(turn))
                # Survives a lost model response: response() checkpoints it before its call.
                turn.model_calls += 1
                reply = await self._response_with_retry(turn, offered, forced)
                await self.check(turn)
                turn.input_tokens += reply.input_tokens
                turn.output_tokens += reply.output_tokens
                turn.model_usd = (
                    turn.model_usd + reply.usd
                    if turn.model_usd is not None and reply.usd is not None
                    else None
                )
                if reply.stop == "max_tokens":
                    limit_observed(
                        "output_tokens",
                        reply.output_tokens,
                        response_tokens(turn, forced),
                        action="compose" if self._can_compose(turn, schemas) else "stop",
                    )
                    if turn.published_sections:
                        raise TurnLimit(
                            "답변 생성이 길이 한도에서 중단되었습니다. 다시 질문해 주세요."
                        )
                    if self._can_compose(turn, schemas):
                        # Cut at the output cap (a long draft): one last response, made to
                        # compose from what the turn read, with a larger cap
                        # (composition_tokens). The cut response is dropped; only a
                        # compose cut again fails the turn.
                        turn.final_compose = "due"
                        await self.checkpoint(turn)
                        continue
                    if turn.composed_fallback.get("text"):
                        await self._answer_gathered(turn, "calls")
                        break
                    raise TurnLimit("모델의 응답 길이 한도에 도달했습니다.")
                turn.composition_pending = False
                if not reply.content:
                    raise ValueError("모델이 응답을 반환하지 않았습니다.")
                # Preserve provider continuity blocks in the private transcript. Only text
                # and tool metadata can reach the display record; never extended reasoning.
                content = reply.content
                content, limited = self._admitted(turn, reply.content, reserved(schemas))
                if limited:
                    if self._can_compose(turn, schemas):
                        # It ignored the request to answer: one last response, made to
                        # compose from what the turn read. The ignored response is dropped.
                        turn.final_compose = "due"
                        await self.checkpoint(turn)
                        continue
                    await self._answer_gathered(turn, *limited)
                    break
                turn.completion_ready = False
                turn.answer_check_pending, turn.answer_check_call = False, ""
                # Asking the person takes priority over any calculation accidentally
                # proposed alongside it. No data job is admitted before their choice.
                clarifies = [b for b in content if b.get("toolUse", {}).get("name") == "clarify"]
                if clarifies:
                    content = [b for b in content if "toolUse" not in b] + clarifies[:1]
                if any("toolUse" in block for block in content):
                    turn.draft = ""
                    if turn.progress and turn.progress[-1].phase == "compose":
                        turn.progress.pop()  # a preface to a tool was not a final response
                    unsay_compose(turn)
                    # The preface the person saw streaming stays, as a narration line.
                    narrate_agent(turn, content)
                turn.messages.append({"role": "assistant", "content": content})
                original = (
                    offered is not schemas and sum("toolUse" in b for b in reply.content) == 1
                )
                # A second tool or a rewritten question may change the scope. Leave
                # the model's response and arguments intact and take the normal path.
                first = (
                    planning is not None
                    and planning.done()
                    and not planning.cancelled()
                    and planning.result()
                    and turn.model_calls == 1
                    and not turn.calls
                    and sum("toolUse" in b for b in reply.content) == 1
                )
                for block in content:
                    if "toolUse" not in block:
                        continue
                    use = block["toolUse"]
                    if any(c.id == use["toolUseId"] for c in turn.calls):
                        raise ValueError("중복된 도구 호출 ID입니다.")
                    contract = agent_commentary.offered(schemas, use["name"])
                    # By the tool's own arguments: use_original, offered beside them on the first
                    # response, is the person's whole question only when it is said as true.
                    arguments = as_declared(use["input"], input_schema(schemas, use["name"]))
                    commentary = None
                    if isinstance(arguments, dict):
                        arguments = dict(arguments)
                        if agent_commentary.FIELD in arguments:
                            value = arguments.pop(agent_commentary.FIELD)
                            # Invalid notes remain repairable tool errors, not model crashes.
                            # One given to a tool that takes none is let go: it says nothing
                            # of the call, and refusing it had a whole answer written again.
                            if contract:
                                commentary = value if isinstance(value, str) else ""
                        if original and use["name"] == "ask":
                            # Only the explicit, unambiguous reference can expand. Preserve
                            # the recorded tool input and validate the actual call as usual.
                            if arguments.get("use_original") is True and len(arguments) == 1:
                                arguments = {"question": turn.question}
                                log.info("agent.verbatim turn=%s", turn.id)
                            elif arguments.get("use_original") is False and "question" in arguments:
                                del arguments["use_original"]
                    call = ToolCall(
                        id=use["toolUseId"],
                        name=use["name"],
                        arguments=arguments,
                        commentary=commentary,
                        commentary_required=(
                            contract
                            and not turn.source_revisions
                            and not agent_commentary.spoken(turn)
                        ),
                    )
                    if call.name == "ask":
                        call.question_id = (
                            turn.first_question_id
                            if first and call.arguments == {"question": turn.question}
                            else turn.question_id_for(call.id)
                        )
                    turn.calls.append(call)
                if spent(turn) + 1 >= turn.limits.tool_calls:
                    turn.wrap_up = True  # one tool call left: the final one
                await self.checkpoint(turn)
            await self.check(turn)
            turn.status = "completed"
        except StopTurn:
            turn.status, turn.text = "cancelled", ""
        except (TurnLimit, Refused) as error:
            turn.status = "failed"
            turn.error = error.detail if isinstance(error, Refused) else str(error)
        except TurnChanged:
            latest = await asyncio.to_thread(self.service.turns.get, turn.project_id, turn.id)
            if latest is None or latest.lease != turn.lease or not latest.cancel_requested:
                return
            turn = latest
            if interrupted_review:
                turn.model_usd = None
            turn.status, turn.text = "cancelled", ""
        except Exception as error:
            log.exception("agent.turn_failed turn=%s", turn.id)
            if isinstance(error, ModelUnavailable):
                # A stream can fail after its usage metadata. Retain received usage;
                # otherwise the provider's cost is unknown, never zero.
                usage = error.usage
                if usage is None:
                    turn.model_usd = None
                else:
                    turn.input_tokens += usage.input_tokens
                    turn.output_tokens += usage.output_tokens
                    turn.model_usd = (
                        turn.model_usd + usage.usd
                        if turn.model_usd is not None and usage.usd is not None
                        else None
                    )
            if await self._composed_before(turn):
                # The repair's call failed (a provider timeout, a tool error raised): the
                # answer composed before it stands, its missing parts said, as when the
                # repair runs out of model calls.
                turn.status = "completed"
            else:
                turn.status = "failed"
                turn.error = (
                    error.message(turn.response_language)
                    if isinstance(error, ModelUnavailable)
                    else "에이전트 실행을 완료하지 못했습니다."
                )
        finally:
            if turn.status in {"failed", "cancelled"}:
                turn.text = ""
                turn.published_sections = []
                turn.composition_pending = False
            if turn.status in {"completed", "failed", "cancelled"}:
                if (
                    turn.status == "completed"
                    and turn.source_revisions
                    and turn.scope.as_scope() != EVERYTHING
                    and turn.source_scope is None
                ):
                    turn.source_scope = turn.scope.model_copy(deep=True)
                    turn.scope = AnsweredScope.of(EVERYTHING)
                turn.draft = ""
                # Its result card's passages: those its answer cites, kept only by an answer.
                turn.document_evidence = (
                    cited(turn) if turn.status == "completed" and turn.clarification is None else []
                )
                batch_calls = {f"user-reply-{index}" for index in range(len(turn.reply_batch))}
                for call in turn.calls:
                    if call.id not in batch_calls:
                        call.result = None  # results are in the transcript or scoped resources
                # Batch failures before intake have no Question resource. Their small
                # checkpointed receipts remain private so each outcome is recoverable.
                turn.finished_at = datetime.now(UTC)
                close(turn, turn.finished_at)
                # Its end is written only while this runner holds the turn, and its
                # children stopped only after (as AgentService.end): a runner taken over
                # leaves both to the one that took the turn.
                turn.cleanup_pending = turn.status in {"failed", "cancelled"}
                metrics_due = not turn.response_timing_reported
                turn.response_timing_reported = True
                written = await self._write_end(turn)
                if written:
                    if metrics_due:
                        server_finished(turn)
                    await asyncio.to_thread(self.service.settle, turn)

    async def _write_end(self, turn: AgentTurn) -> bool:
        """Its end written, while this runner holds it; whether it was. A write met by
        another between its read and its put (a Stop pressed then) is tried again: the
        save reads the turn again, a Stop with it. One that cannot be written as it is
        (past the record's size, or a value no JSON holds) is written without its private
        transcript, and if even that fails, as failed: never left running, to be claimed
        and run again and again."""
        for _ in range(3):
            try:
                await self.checkpoint(turn)
                return True
            except TurnChanged:
                turns = getattr(self.service, "turns", None)
                latest = (
                    await asyncio.to_thread(turns.get, turn.project_id, turn.id) if turns else None
                )
                if latest is None or latest.lease != turn.lease:
                    return False  # taken over: its end is the other runner's
            except Exception:
                log.exception("agent.turn_end_unwritten turn=%s", turn.id)
                break
        turn.messages = []
        for call in turn.calls:
            call.arguments, call.result = {}, None
        try:
            await self.checkpoint(turn)
            return True
        except TurnChanged:
            return False
        except Exception:
            log.exception("agent.turn_end_unwritten_shed turn=%s", turn.id)
        turn.status, turn.error = "failed", "에이전트 실행을 완료하지 못했습니다."
        turn.text, turn.answer_sections, turn.published_sections = "", [], []
        turn.document_evidence, turn.cleanup_pending = [], True
        try:
            await self.checkpoint(turn)
            return True
        except Exception:
            log.exception("agent.turn_end_lost turn=%s", turn.id)
            return False

    def _room(self, turn: AgentTurn, results: list[dict[str, Any]]) -> int:
        """The bytes a new tool result may take: older results are compacted to make room
        for it (agent_context); what still does not fit is cut to its status and message,
        and the turn then answers from what it gathered."""
        limit = turn.limits.context_bytes

        def left() -> int:
            used = len(
                json.dumps([model_messages(turn.messages), results], ensure_ascii=False).encode()
            )
            return limit - used - 1000

        if left() < turn.limits.result_bytes:
            used = limit - 1000 - left()
            # A small data answer's rows go only when the new result would have no room.
            needed = MIN_ROOM - left()
            compact(turn.messages, used - int(limit * COMPACT_TO), keep_last=False, needed=needed)
        room = left()
        if room < MIN_ROOM:
            turn.wrap_up = True
            room = MIN_ROOM
        return min(turn.limits.result_bytes, room)

    def _keep_data_room(self, turn: AgentTurn, schemas: list[dict[str, Any]]) -> None:
        """While no data question has run, the documents leave room for one: the next
        response may still ask it (DATA_ROOM responses before the wrap-up's) and its call
        fits (DATA_ROOM tool calls before the last). Past that, document tools are not
        run, and the model is told (DOCUMENTS_SPENT): ask for the data part, or answer."""
        if turn.documents_spent or turn.wrap_up or not offers(schemas, "ask"):
            return
        if not turn.calls or data_asked(turn):
            return
        # The coverage review's repair needs its response too.
        repair = int(self.review_coverage is not None and not turn.coverage_repair_attempted)
        responses = turn.model_calls + reserved(schemas) + 1 + DATA_ROOM + repair
        calls = spent(turn) + 1 + DATA_ROOM
        if responses < turn.limits.model_calls and calls < turn.limits.tool_calls:
            return
        turn.documents_spent = True
        content = turn.messages[-1].setdefault("content", [])
        if not any(block.get("text") == DOCUMENTS_SPENT for block in content):
            content.append({"text": DOCUMENTS_SPENT})

    def _context_bytes(self, turn: AgentTurn, schemas: list[dict[str, Any]]) -> int:
        return len(
            json.dumps(
                [
                    system(),
                    response_instruction(turn.response_language) if turn.response_language else "",
                    schemas,
                    model_messages(turn.messages),
                ],
                ensure_ascii=False,
            ).encode()
        )

    async def _within_context(self, turn: AgentTurn, schemas: list[dict[str, Any]]) -> bool:
        """Whether the next response may be asked for within the context bound. Older tool
        results are compacted once the transcript nears it, oldest first and well below
        the trigger, so a cached prefix is rewritten rarely. Past the bound even then, the
        turn answers from the data answers it gathered (False: it has), or fails when it
        gathered none."""
        limit = turn.limits.context_bytes
        used = self._context_bytes(turn, schemas)
        if used <= limit * COMPACT_AT and not turn.wrap_up:
            return True
        if used > limit * COMPACT_AT:
            before = used
            target = int(limit * COMPACT_TO)
            from core.query.execution_trace import span

            with span(
                "agent.context",
                before_bytes=before,
                limit_bytes=limit,
            ) as observed:
                # A small data answer's rows go only when the request would pass the bound.
                compact(turn.messages, used - target, keep_last=True, needed=used - limit)
                used = self._context_bytes(turn, schemas)
                if used > limit:
                    compact(turn.messages, used - target, keep_last=False, needed=used - limit)
                    turn.wrap_up = True
                    used = self._context_bytes(turn, schemas)
                observed.update(after_bytes=used, compacted_bytes=max(0, before - used))
        if used > limit:
            limit_observed("context_bytes", used, limit, action="fallback")
            await self._answer_gathered(turn)
            return False
        if turn.wrap_up and not any(
            block.get("text") in (WRAP_UP, WRAP_UP_UNASKED)
            for block in turn.messages[-1].get("content", [])
        ):
            unasked = (
                offers(schemas, "ask")
                and not data_asked(turn)
                and spent(turn) < turn.limits.tool_calls
            )
            turn.messages[-1]["content"].append({"text": WRAP_UP_UNASKED if unasked else WRAP_UP})
        await self.checkpoint(turn)
        return True

    def _admitted(
        self, turn: AgentTurn, content: list[dict[str, Any]], kept_back: int = 0
    ) -> tuple[list[dict[str, Any]], tuple[str, str] | None]:
        """The response's blocks the turn may still run, and the limit that leaves it
        nothing to run (its kind and failure), if one does. Past a tool or data-question
        limit a call is dropped, not failed; after the host asked it to answer (wrap_up),
        only a final call stands. A response left with no final call or text has to be
        answered from what the turn gathered."""
        dropped: tuple[str, str] | None = None
        # Why it was asked to answer: its last responses, its last tool call, or its context.
        told = (
            ("calls", "모델 호출 한도에 도달했습니다.")
            if turn.model_calls + kept_back >= turn.limits.model_calls
            else ("calls", "도구 호출 한도에 도달했습니다.")
            if spent(turn) + 1 >= turn.limits.tool_calls
            else ("context", CONTEXT_FULL)
        )
        calls = spent(turn)
        asks = sum(c.name in DATA_TOOLS for c in turn.calls)
        # A turn with no data answer keeps its one data question past the wrap-up: the
        # model's own call to ask, never dropped for documents read before it.
        unasked = not data_asked(turn)
        evidence = 0
        admitted: set[int] = set()
        # A data question is admitted first, wherever the response put it: the documents
        # beside it never take its room (three document calls before an ask at a limit of
        # three dropped the ask, and with it the whole response).
        order = sorted(
            range(len(content)), key=lambda i: content[i].get("toolUse", {}).get("name") != "ask"
        )
        for index in order:
            block = content[index]
            name = block.get("toolUse", {}).get("name")
            if name is None:
                admitted.add(index)
                continue
            counts = name != "get_document_evidence" or evidence % EVIDENCE_BATCH == 0
            if (
                turn.wrap_up
                and name not in FINAL_TOOLS
                and not (name == "ask" and unasked and calls < turn.limits.tool_calls)
            ):
                resource = (
                    "model_calls"
                    if turn.model_calls + kept_back >= turn.limits.model_calls
                    else "tool_calls"
                    if calls + 1 >= turn.limits.tool_calls
                    else "wrap_up"
                )
                used = (
                    turn.model_calls
                    if resource == "model_calls"
                    else calls
                    if resource == "tool_calls"
                    else None
                )
                limit_observed(
                    resource,
                    used,
                    getattr(turn.limits, resource, None),
                    action="drop_tool",
                    reason="wrap_up",
                )
                dropped = dropped or told
            elif turn.documents_spent and tool_phase(name) == "documents":
                # The documents' share is spent (_keep_data_room): not run. A response
                # left with nothing else ignored DOCUMENTS_SPENT and is answered as one
                # past a limit; the turn is not wrapped up for it.
                limit_observed(
                    "tool_calls",
                    calls,
                    turn.limits.tool_calls,
                    action="drop_tool",
                    reason="reserved_for_data",
                )
                dropped = dropped or ("calls", "도구 호출 한도에 도달했습니다.")
                continue
            elif (
                counts
                and calls >= turn.limits.tool_calls
                and not (name == "compose_answer" and turn.final_compose == "sent")
            ):
                limit_observed("tool_calls", calls, turn.limits.tool_calls, action="drop_tool")
                dropped = dropped or ("calls", "도구 호출 한도에 도달했습니다.")
            elif name == "ask" and asks >= turn.limits.asks:
                limit_observed("asks", asks, turn.limits.asks, action="drop_tool")
                dropped = dropped or ("calls", "이번 턴의 데이터 질문 한도에 도달했습니다.")
            else:
                admitted.add(index)
                calls += counts
                evidence += name == "get_document_evidence"
                asks += name == "ask"
                unasked = unasked and name != "ask"
                continue
            turn.wrap_up = True
        kept = [block for index, block in enumerate(content) if index in admitted]
        if dropped and not any(
            block.get("toolUse", {}).get("name") in {*FINAL_TOOLS, "ask"} for block in kept
        ):
            # A text beside a dropped call is its preface, not an answer. A data question
            # kept beside it runs: the turn's data part is never dropped for documents.
            return kept, dropped
        if turn.wrap_up and not any("text" in b or "toolUse" in b for b in kept):
            return kept, told
        return kept, None

    def _can_compose(self, turn: AgentTurn, schemas: list[dict[str, Any]]) -> bool:
        """Whether the turn may still be made to compose its answer: once, with a model
        call left, a compose tool offered, and something read to compose from."""
        return (
            not turn.final_compose
            and turn.model_calls < turn.limits.model_calls
            and reserved(schemas) > 0
            and read_anything(turn.messages)
        )

    def _last_composes(self, turn: AgentTurn, schemas: list[dict[str, Any]]) -> bool:
        """Whether the next response has to be the final composition: it is the turn's last,
        and an answer resting on documents is taken from compose_answer alone. A begin_answer
        there, or an answer in prose, left no response to compose in (2026-12-31: an answer
        refused twice, then begun a third time with the last call)."""
        return bool(
            turn.source_revisions
            and reserved(schemas)
            and turn.model_calls + reserved(schemas) >= turn.limits.model_calls
            and read_anything(turn.messages)
        )

    async def _results(self, turn: AgentTurn) -> Results:
        """The data results the turn's words describe, and what else its writer was given.
        One whose rows the transcript does not hold whole is read as it is stored. So are
        the conversation's earlier ones, when the turn read none of its own (its words are
        of those) and when a section of its answer cites one."""
        named = {str(r.get("id")) for s in turn.answer_sections for r in s.get("references") or []}
        earlier = [id for id in turn.earlier_results if id in named]
        if self._read is None or self._read[0] != (len(turn.messages), *earlier):
            found, cut = results_read(turn.messages, turn.question)
            if not found.tables and not cut:
                cut = dict.fromkeys(turn.earlier_results)
            for id in earlier:
                if all(table.reference != id for table in found.tables):
                    cut.setdefault(id, None)

            def stored(id: str) -> Table | None:
                try:
                    question = self.service.questions.get(turn.project_id, id)
                    if question is None:
                        return cut[id]
                    return stored_table(turn.project_id, question.model_dump(mode="json"))
                except Exception as error:
                    # Held to what is here of it: a right answer is never lost to a read.
                    name = type(error).__name__
                    log.warning("agent.figures_unread turn=%s error=%s", turn.id, name)
                    return cut[id]

            read = await asyncio.gather(*(asyncio.to_thread(stored, id) for id in cut))
            tables = [*found.tables, *(table for table in read if table is not None)]
            self._read = (len(turn.messages), *earlier), replace(found, tables=tables)
        return self._read[1]

    async def _ask_shortly(
        self,
        turn: AgentTurn,
        request: str,
        tool: dict[str, Any],
        tokens: int,
        *,
        spare: int = 0,
    ) -> Any:
        """What the turn's model answers `request` by `tool` alone, its use counted with the
        turn's. None when it has no call left (it may make `spare` past the turn's) or the
        call fails: never the turn's end."""
        if turn.model_calls >= turn.limits.model_calls + spare:
            return None
        name = tool["toolSpec"]["name"]
        messages = [{"role": "user", "content": [{"text": request}]}]
        model = self.model
        turn.model_calls += 1
        try:
            reply = (
                await model.complete(turn.model_id, messages, [tool], tokens, forced=name)
                if isinstance(model, ComposingAgentModel)
                else await model.complete(turn.model_id, messages, [tool], tokens)
            )
        except Exception as error:
            log.warning("agent.%s_failed turn=%s error=%s", name, turn.id, type(error).__name__)
            turn.model_usd = None  # it may have been billed
            return None
        turn.input_tokens += reply.input_tokens
        turn.output_tokens += reply.output_tokens
        turn.model_usd = (
            turn.model_usd + reply.usd
            if turn.model_usd is not None and reply.usd is not None
            else None
        )
        use = next((block["toolUse"] for block in reply.content if "toolUse" in block), None)
        return use.get("input") if use else None

    async def _figures_checked(self, turn: AgentTurn) -> None:
        """The final words' figures are the data results' (agent_figures): one short call,
        and only when something they say is in doubt."""
        from core.query.execution_trace import span

        async def ask(request: str, tool: dict[str, Any], tokens: int) -> Any:
            step_to(turn, "checking_answer")
            await self.checkpoint(turn)
            with span("answer.figures"):
                # Asked of an answer its last call wrote too: with none left to ask by, eight
                # right sentences in doubt were left out of one, unasked (2026-12-31).
                return await self._ask_shortly(turn, request, tool, tokens, spare=1)

        await hold(turn, await self._results(turn), ask)

    async def _script_checked(self, turn: AgentTurn) -> None:
        """A Korean reply's Chinese or Japanese characters it slipped into (answer_script),
        put back in Hangul: a short call only when one is found, its words checked."""
        from application.questions.answer_script import (
            REPAIR_TOOL,
            material,
            repair_request,
            replaced,
            replacements,
            stray_runs,
        )

        # What the turn read, its results as they came (a compacted transcript drops them).
        read = material(turn.messages) + json.dumps(
            [getattr(call, "result", None) for call in getattr(turn, "calls", [])],
            ensure_ascii=False,
            default=str,
        )
        runs = stray_runs(turn.text, turn.response_language, read)
        if not runs:
            return
        # A call that fails leaves the reply as it was: never lost to a repair.
        given = await self._ask_shortly(turn, repair_request(turn.text, runs), REPAIR_TOOL, 400)
        words = replacements(given, runs)
        log.info("agent.script_slip turn=%s runs=%d repaired=%d", turn.id, len(runs), len(words))
        if not words:
            return
        turn.text = replaced(turn.text, words)
        if turn.answer_sections:
            turn.answer_sections = [
                {**section, "text": replaced(str(section.get("text", "")), words)}
                for section in turn.answer_sections
            ]

    async def _composed_before(self, turn: AgentTurn) -> bool:
        """Whether the turn is answered with the answer composed before a coverage repair
        (composed_fallback), when one is kept; False when none is, or saying it fails."""
        if not turn.composed_fallback.get("text"):
            return False
        try:
            await self._answer_gathered(turn, "calls")
        except Exception:
            log.exception("agent.fallback_failed turn=%s", turn.id)
            return False
        return True

    async def _answer_gathered(
        self,
        turn: AgentTurn,
        limit: str = "context",
        failure: str = CONTEXT_FULL,
    ) -> None:
        """The turn's answer when it cannot ask the model again: the data answers it
        gathered, said as such; with none, the limit it reached fails the turn. An answer
        composed before a coverage repair that did not land is that answer, its missing
        parts said (_coverage_ready)."""
        # A displayed prefix cannot be silently completed by unrelated fallback
        # prose. A resumed writer without enough budget must end explicitly.
        if turn.published_sections:
            raise TurnLimit("답변을 이어 쓸 수 있는 작업 한도에 도달했습니다. 다시 질문해 주세요.")
        fallback = turn.composed_fallback
        if fallback.get("text"):
            turn.text = str(fallback["text"])
            turn.answer_sections = list(fallback.get("sections") or [])
            turn.coverage_repair_attempted = True
            await self._coverage_ready(turn)
            said(turn)
            return
        if await self._answer_standing(turn):
            return
        found = gathered(turn.messages)
        language = turn.response_language or "ko"
        if not found:
            # No data answer, but documents read: say which, rather than nothing.
            names = sources_read(turn.messages, turn.source_revisions)
            if not names:
                raise TurnLimit(failure)
            said_read = READ_NOTES.get(language, READ_NOTES["ko"])
            found = [said_read + "\n" + "\n".join(f"- {name}" for name in names[:12])]
        notes = GATHERED_NOTES[limit]
        turn.text = "\n\n".join([*found, notes.get(language, notes["ko"])])
        turn.answer_sections = []
        # No repair: another response is what does not fit.
        turn.coverage_repair_attempted = True
        await self._coverage_ready(turn)
        said(turn)

    async def _answer_standing(self, turn: AgentTurn) -> bool:
        """Answer with what stands of the turn's last refused composition: its sections whose
        basis holds, in their order, then each data answer none of them cites, as it came, and
        that the rest was left out. False when none stands. The whole of it was dropped for
        one section until 2026-12-31, and the person was shown the results' rows as text."""
        last = next((c for c in reversed(turn.calls) if c.name == "compose_answer"), None)
        if last is None or last.status != "failed":
            return False
        try:
            stood, wrong = standing(turn, last.arguments)
        except ValueError:  # its shape was refused, not what it cites
            return False
        kept: list[AnswerSection] = []
        for section in stood:
            if sum(len(s.text) for s in kept) + len(section.text) <= BUDGET:
                kept.append(section)
        if not kept:
            return False
        left_out = bool(wrong) or len(kept) < len(stood)
        named = {ref["id"] for section in kept for ref in section.references}
        known = references(turn)
        for id, answer in gathered_by_id(turn.messages).items():
            if id in known and id not in named:
                kept.append(
                    AnswerSection(text=answer, kinds=["calculation"], references=[known[id]])
                )
        language = turn.response_language or "ko"
        await self._composed(
            turn, [section.model_dump(mode="json") for section in kept], rendered(kept, language)
        )
        if left_out:
            notes = GATHERED_NOTES["basis"]
            turn.text += "\n\n" + notes.get(language, notes["ko"])
        turn.coverage_repair_attempted = True
        await self._coverage_ready(turn)
        said(turn)
        return True

    async def _composed(self, turn: AgentTurn, sections: list[dict[str, Any]], text: str) -> None:
        """`sections`, read as `text`, are the turn's answer: their words held to the results
        they cite."""
        turn.answer_sections, turn.text = sections, text
        if cuts := row_cuts(turn.messages):
            # Each section citing a result cut at its rows shown never says them as
            # its count (agent_counts).
            turn.answer_sections = sections_held(sections, cuts)
            turn.text = rendered(
                [AnswerSection.model_validate(s) for s in turn.answer_sections],
                turn.response_language or "ko",
            )
        if not turn.published_sections:
            await self._figures_checked(turn)
            await self._script_checked(turn)

    async def _tools(self, turn: AgentTurn) -> bool:
        content = turn.messages[-1]["content"]
        uses = [b["toolUse"] for b in content if "toolUse" in b]
        if not uses:
            text = "\n".join(str(b["text"]) for b in content if "text" in b)[:16000]
            if turn.source_revisions:
                known = references(turn)
                source_only = len(turn.source_revisions) == 1 and all(
                    value["kind"] == "source" for value in known.values()
                )
                if not source_only:
                    if turn.answer_reference_retries >= 2:
                        raise Refused(422, "답변 구간의 근거를 확인하지 못했습니다.")
                    turn.answer_reference_retries += 1
                    turn.messages.append(
                        {
                            "role": "user",
                            "content": [
                                {
                                    "text": (
                                        "Finish with compose_answer. "
                                        "Cite references for each section. "
                                        "Available host references:\n"
                                    )
                                    + untrusted(list(known.values()))
                                }
                            ],
                        }
                    )
                    await self.checkpoint(turn)
                    return True
                proof = known[next(iter(turn.source_revisions))]
                sections = [
                    AnswerSection(text=part, kinds=["source"], references=[proof])
                    for part in text.split("\n\n")
                    if part.strip()
                ]
                turn.answer_sections = [section.model_dump(mode="json") for section in sections]
                turn.text = rendered(sections, turn.response_language or "ko")
            else:
                # The rows shown of a result cut at them are never said as its count.
                turn.text = text_held(text, row_cuts(turn.messages))
            # The data's dates the words claim are those the tools' results measured.
            turn.text = checked(turn.text, measured_in(turn))
            await self._figures_checked(turn)
            await self._script_checked(turn)
            if not await self._coverage_ready(turn):
                return True
            said(turn)
            return False
        results: list[dict[str, Any]] = []
        grounded: tuple[str, dict[str, Any]] | None = None
        begin_answer = False
        for use in uses:
            call = next(c for c in turn.calls if c.id == use["toolUseId"])
            if call.result is not None:
                await self.check(turn)
            if call.result is None:
                call.status, call.started_at = "running", call.started_at or datetime.now(UTC)
                turn.advance(tool_phase(call.name), call.id)
                await self.checkpoint(turn)
                await self.check(turn)
                from core.query.execution_trace import span

                with span("tool", tool=call.name, call_id=call.id):
                    result = await self.tools.execute(turn, call)
                await self.check(turn)
                if call.name in DATA_TOOLS:
                    # Before its card replaces it: a split's answered parts settled too.
                    note_ready(turn, call.id, result)
                    await self._narrate(turn, result)
                if call.name in SETTLED_TOOLS:
                    # Asked of rows outside the default for an entity an earlier data
                    # question of this turn found within it: that one's nothing, said; a
                    # part read again by its id too (get_question of the split's asking
                    # part brought its card back).
                    # Read by what the turn found before it (its results leave the calls
                    # once in the transcript, compacted there: found_values is kept).
                    result = settled_against(result, set(turn.found_values))
                    turn.found_values = sorted({*turn.found_values, *found_values([result])})
                if call.name in DATA_TOOLS and person_asked(result) is None:
                    gathered = [answered_text(result)] + [
                        answered_text(part)
                        for part in result.get("part_results") or []
                        if isinstance(part, dict)
                    ]
                    turn.answered_texts += [text for text in gathered if text]
                asked = person_asked(result)
                if asked is not None:
                    # The engine's choice card is the person's to answer, as the engine
                    # asked it: the model is not shown it to answer or paraphrase.
                    # A split's parts answered beside the one asking are shown with
                    # its ask, never dropped.
                    answered = [
                        text
                        for part in result.get("part_results") or []
                        if isinstance(part, dict) and (text := answered_text(part))
                    ]
                    result = {
                        "status": "needs_clarification",
                        "question_id": result.get("question_id"),
                        "clarification": asked,
                        **({"answered_parts": answered} if answered else {}),
                    }
                call.result = model_result(result, self._room(turn, results))
                if call.result.get("host_truncated"):
                    from core.query.execution_trace import span

                    with span(
                        "agent.result",
                        tool=call.name,
                        call_id=call.id,
                        truncated=True,
                        configured_bytes=turn.limits.result_bytes,
                    ):
                        pass
                call.status = (
                    "failed"
                    if result.get("tool_error") or result.get("status") in {"failed", "cancelled"}
                    else "completed"
                )
                call.finished_at = datetime.now(UTC)
                call.elapsed_ms = int((call.finished_at - call.started_at).total_seconds() * 1000)
                if call.question_id and call.question_id not in turn.question_ids:
                    turn.question_ids.append(call.question_id)
                await self.checkpoint(turn)
            if call.result and call.result.get("status") == "needs_clarification":
                asking = str((call.result.get("clarification") or {}).get("question", ""))
                # What the turn answered before it asked: kept beside the ask, never
                # dropped (two regions' figures were read, then a third data question
                # asked which region, and its ask alone was the answer: 2026-11-30).
                turn.text = "\n\n".join(
                    [*turn.answered_texts, *call.result.get("answered_parts", []), asking]
                )
                # A data question of this response not sent, for the person to choose first,
                # names no result: with its recorded id kept, a reader of the turn asked for
                # that result again and again (the web, every 2 s).
                for unsent in turn.calls:
                    if unsent.started_at is None and unsent.question_id not in turn.question_ids:
                        unsent.question_id = ""
                return False
            if call.result and call.result.get("status") == "cancelled":
                raise StopTurn()
            if call.result and call.result.get("status") == "begin_answer":
                begin_answer = True
            if call.result and call.result.get("status") == "grounded_answer":
                answer = call.result
                if call.name == "compose_answer" and answer.get("host_truncated"):
                    # The model-context preview may cut a long successful answer. Its
                    # original tool input remains bounded and was validated by execute;
                    # validate it again after the current-access check, including on
                    # resume, instead of using that preview as the person's final text.
                    sections = resolve(turn, call.arguments)
                    answer = {
                        "status": "grounded_answer",
                        "sections": [section.model_dump(mode="json") for section in sections],
                        "message": rendered(sections, turn.response_language or "ko"),
                    }
                grounded = call.id, answer
            results.append(
                {
                    "toolResult": {
                        "toolUseId": call.id,
                        "status": "error" if call.status == "failed" else "success",
                        "content": [
                            {
                                "text": untrusted(
                                    model_data(call.result) if call.result is not None else None
                                )
                            }
                        ],
                    }
                }
            )
        turn.messages.append({"role": "user", "content": results})
        for use in uses:
            next(c for c in turn.calls if c.id == use["toolUseId"]).result = None
        refused = [c for c in turn.calls if c.name == "compose_answer" and c.status == "failed"]
        if refused and any(refused[-1].id == use["toolUseId"] for use in uses):
            if (
                len(refused) >= REFUSED_AT_MOST
                and not turn.published_sections
                and await self._answer_standing(turn)
            ):
                return False
            # Written again at once, told what each section may cite: a response that has
            # nothing to read only asks to begin again. What it has yet to read, it reads.
            begin_answer = not left_to_read(turn, refused[-1].arguments)
        if begin_answer:
            turn.final_compose = "due"
            turn.composition_pending = True
            await self.checkpoint(turn)
            return True
        if grounded:
            call_id, result = grounded
            if turn.published_sections:
                final = result["sections"]
                if len(final) != len(turn.published_sections) or any(
                    part.text != section["text"]
                    or part.kinds != section["kinds"]
                    or [ref["id"] for ref in part.references]
                    != [ref["id"] for ref in section["references"]]
                    for part, section in zip(turn.published_sections, final, strict=True)
                ):
                    raise ValueError("The completed answer differs from its published sections")
            await self._composed(turn, result["sections"], result["message"])
            if not await self._coverage_ready(turn, call_id):
                return True
            said(turn)
            return False
        await self.checkpoint(turn)
        return True
