"""Claude's public response text streamed as it arrives; reasoning stays private."""

import asyncio
import json
import logging
import threading
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any
from uuid import uuid4

from botocore.exceptions import ClientError
from pydantic import ValidationError

from adapters.models.agent_chat import ClaudeAgentModel, cached, provider_error, tool_effort
from adapters.models.forced_tool import asked_as, cut
from adapters.models.reasoning import storable
from application.questions.agent_errors import ModelUnavailable, ModelUsage
from application.questions.agent_loop import ModelReply, system
from application.questions.answer_grounding import AnswerPiece
from application.questions.cost_metrics import spent, unmeasured
from core.bedrock import model, tokens_of, usd
from core.query.execution_trace import start_span
from core.response_language import ResponseLanguage, StreamingResponseLanguageClient

RUNS_AS = {"StreamingClaudeAgentModel": ("answerer",)}

log = logging.getLogger(__name__)


def stream_error(event: dict[str, Any]) -> Exception | None:
    for code in event:
        if code.endswith("Exception"):
            error = ClientError({"Error": {"Code": code}}, "ConverseStream")
            classified = provider_error(error)
            return RuntimeError(code) if classified is error else classified
    return None


class ResponseBlocks:
    """Reassemble ConverseStream blocks without confusing reasoning with response text."""

    def __init__(self) -> None:
        self.blocks: dict[int, dict[str, Any]] = {}
        self.inputs: dict[int, str] = {}
        self.usage: dict[str, Any] = {}
        self.stop = ""
        self.size = 0

    def take(self, event: dict[str, Any]) -> str | None:
        if start := event.get("contentBlockStart"):
            index = start["contentBlockIndex"]
            if tool := start["start"].get("toolUse"):
                self.blocks[index] = {"toolUse": dict(tool)}
                self.inputs[index] = ""
        if delta := event.get("contentBlockDelta"):
            index, value = delta["contentBlockIndex"], delta["delta"]
            self.size += len(json.dumps(value, default=str).encode())
            if self.size > 160_000:
                raise ValueError("모델 응답이 허용 크기를 넘었습니다.")
            block = self.blocks.setdefault(index, {})
            if "text" in value:
                text = value["text"]
                block["text"] = block.get("text", "") + text
                return str(text)
            if "toolUse" in value:
                self.inputs[index] += value["toolUse"].get("input", "")
            if reasoning := value.get("reasoningContent"):
                private = block.setdefault("reasoningContent", {})
                for key, piece in reasoning.items():
                    if key == "redactedContent":
                        private[key] = private.get(key, b"") + piece
                    else:
                        parts = private.setdefault("reasoningText", {})
                        parts[key] = parts.get(key, "") + piece
        if end := event.get("contentBlockStop"):
            index = end["contentBlockIndex"]
            if index in self.inputs:
                self.blocks[index]["toolUse"]["input"] = json.loads(self.inputs[index] or "{}")
        if stopped := event.get("messageStop"):
            self.stop = stopped["stopReason"]
        if metadata := event.get("metadata"):
            self.usage = metadata.get("usage", {})
        if error := stream_error(event):
            raise error
        return None

    @property
    def usage_known(self) -> bool:
        return {"inputTokens", "outputTokens"} <= self.usage.keys()

    def record_usage(self, model_id: str, engine: str | None) -> None:
        """Called once by the request owner, including failed or cancelled streams."""
        if engine is None:
            return
        if self.usage_known:
            spent(tokens_of(self.usage), model_id, engine)
        else:
            unmeasured(model_id, engine)

    def failed_usage(self, error: ModelUnavailable, model_id: str) -> None:
        if self.usage_known:
            tokens = tokens_of(self.usage)
            error.usage = ModelUsage(
                input_tokens=tokens["input"] + tokens["cached"] + tokens["written"],
                output_tokens=tokens["output"],
                usd=usd(tokens, model_id),
            )

    def reply(self, model_id: str) -> ModelReply:
        if not self.stop:
            raise RuntimeError("모델 응답 연결이 완료 전에 끝났습니다.")
        tokens = tokens_of(self.usage)
        return ModelReply(
            content=storable([self.blocks[index] for index in sorted(self.blocks)]),
            input_tokens=tokens["input"] + tokens["cached"] + tokens["written"],
            output_tokens=tokens["output"],
            usd=usd(tokens, model_id) if self.usage_known else None,
            stop=self.stop,
        )


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object's members, a key written twice refused (never one of them kept)."""
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Invalid composed answer.")
        value[key] = item
    return value


def _encodable(value: Any) -> bool:
    """Whether every text of `value` is one UTF-8 holds: a lone surrogate, which JSON's
    escapes can spell, is not, and never leaves this parser."""
    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _field(error: Any) -> str:
    """The field of a section its validation failed on, by the schema's name for it: a key
    the schema does not have is said as `extra`, never by the name the model wrote."""
    if error["type"] == "extra_forbidden":
        return "extra"
    return str(error["loc"][0]) if error["loc"] else "section"


class ComposedSections:
    """Read a JSON sections array once, releasing only complete, valid section objects.

    A section's references still need the host's grounding and access checks. No JSON
    repair is attempted; a partial string/object never leaves this parser. Beside
    `sections` the object may hold `procedure_asked` (answer_grounding.GroundedAnswer), a
    boolean, in either order; any other key is refused.

    A section its schema refuses (AnswerPiece: a text empty or past 6,000 characters, no
    reference or past 20, a key it does not have, bounds structured output takes out of
    its grammar: forced_tool.strict_schema), one past the display budget (12 sections,
    16,000 characters) or no section at all ends what is released: those before it stand,
    none after it is released, and the answer is the input as written, whole, for the
    host's own check (answer_grounding.resolve, as compose_answer is executed) to refuse
    as it refuses an answer composed unstreamed: a tool error the model writes its answer
    again from, never the turn's end, as it was (agent.turn_failed). What was refused is
    said by its fields' names alone, never what was written in them: a failed span
    `compose.section` in the turn's trace and a warning compose.section_unread.
    """

    def __init__(self) -> None:
        self.buffer = ""
        self.position = 0
        self.size = 0
        self.state = "start"
        self.sections: list[AnswerPiece] = []
        self.keys: set[str] = set()
        self.procedure_asked = False
        self.text_size = 0
        self.scan: int | None = None
        self.quoted = False
        self.escaped = False
        self.depth = 0
        # The fields of the section that ended what is released; the rest is kept
        # unread, given back whole by answer().
        self.unread: list[str] | None = None

    def take(self, text: str) -> list[dict[str, Any]]:
        self.size += len(text.encode("utf-8"))
        if self.size > 160_000:
            raise ValueError("모델 응답이 허용 크기를 넘었습니다.")
        self.buffer += text
        completed: list[dict[str, Any]] = []
        while self.unread is None:
            while self.position < len(self.buffer) and self.buffer[self.position] in " \t\r\n":
                self.position += 1
            if self.position == len(self.buffer):
                break
            char = self.buffer[self.position]
            if self.state == "key":
                if char != '"':
                    raise ValueError("Invalid composed answer.")
                end = self._token_end(key=True)
                if end is None:
                    break
                key = self._decoded(end)
                if key not in {"sections", "procedure_asked"} or key in self.keys:
                    raise ValueError("Invalid composed answer.")
                self.keys.add(key)
                self.state = "colon" if key == "sections" else "flag_colon"
            elif self.state == "flag":
                word = next(
                    (w for w in ("true", "false") if self.buffer.startswith(w, self.position)),
                    None,
                )
                if word is None:
                    if any(w.startswith(self.buffer[self.position :]) for w in ("true", "false")):
                        break
                    raise ValueError("Invalid composed answer.")
                self.position += len(word)
                self.procedure_asked = word == "true"
                self.state = "close"
            elif self.state in {"section", "next_section"}:
                if char == "]" and self.state == "section":
                    self.position += 1
                    self.state = "close"
                    continue
                if char != "{":
                    raise ValueError("Invalid composed answer section.")
                end = self._token_end(key=False)
                if end is None:
                    break
                value = self._decoded(end)
                if not _encodable(value):
                    raise ValueError("Invalid composed answer section.")
                try:
                    piece = AnswerPiece.model_validate(value, strict=True)
                except ValidationError as error:
                    self._unread(error, sorted({_field(e) for e in error.errors()}))
                    break
                if len(self.sections) >= 12 or self.text_size + len(piece.text) > 16_000:
                    over = "sections" if len(self.sections) >= 12 else "text"
                    self._unread(ValueError("Composed answer exceeds its display budget."), [over])
                    break
                self.sections.append(piece)
                self.text_size += len(piece.text)
                completed.append(piece.model_dump())
                self.state = "separator"
            elif self.state == "separator":
                if char not in ",]":
                    raise ValueError("Invalid composed answer.")
                self.position += 1
                self.state = "next_section" if char == "," else "close"
            elif self.state == "done":
                raise ValueError("Invalid composed answer.")
            elif self.state == "close" and char == ",":
                self.position += 1
                self.state = "key"
            else:
                expected, following = {
                    "start": ("{", "key"),
                    "colon": (":", "array"),
                    "flag_colon": (":", "flag"),
                    "array": ("[", "section"),
                    "close": ("}", "done"),
                }[self.state]
                if char != expected:
                    raise ValueError("Invalid composed answer.")
                self.position += 1
                self.state = following
        return completed

    def _token_end(self, *, key: bool) -> int | None:
        if self.scan is None:
            self.scan = self.position + 1
            self.quoted, self.escaped, self.depth = key, False, 0 if key else 1
        while self.scan < len(self.buffer):
            char = self.buffer[self.scan]
            self.scan += 1
            if self.quoted:
                if self.escaped:
                    self.escaped = False
                elif char == "\\":
                    self.escaped = True
                elif char == '"':
                    self.quoted = False
                    if key:
                        return self.scan
            elif char == '"':
                self.quoted = True
            elif char == "{":
                self.depth += 1
            elif char == "}":
                self.depth -= 1
                if self.depth == 0:
                    return self.scan
        return None

    def _decoded(self, end: int) -> Any:
        try:
            value = json.loads(self.buffer[self.position : end], object_pairs_hook=_unique)
        except ValueError:
            raise ValueError("Invalid composed answer.") from None
        self.position, self.scan = end, None
        return value

    def _unread(self, error: Exception, fields: list[str]) -> None:
        """What is released ends at this section (the class's note), said by `fields`."""
        self.unread = fields
        index = len(self.sections)
        _, finish = start_span("compose.section", index=index, unread=fields)
        log.warning("compose.section_unread index=%d fields=%s", index, ",".join(fields))
        finish(error)

    def answer(self) -> dict[str, Any]:
        if self.unread is None and self.state == "done" and not self.sections:
            self._unread(ValueError("Composed answer has no section."), ["sections"])
        if self.unread is not None:
            # The input as written, whole, for the host's check to refuse (the class's
            # note); one not whole, not an object or not UTF-8 is refused here, as before.
            try:
                written = json.loads(self.buffer, object_pairs_hook=_unique)
            except ValueError:
                raise ValueError("Invalid composed answer.") from None
            if not isinstance(written, dict) or not _encodable(written):
                raise ValueError("Invalid composed answer.")
            return written
        if self.state != "done" or not self.sections:
            raise ValueError("Incomplete composed answer.")
        answer: dict[str, Any] = {"sections": [piece.model_dump() for piece in self.sections]}
        if "procedure_asked" in self.keys:
            answer["procedure_asked"] = self.procedure_asked
        return answer


class ComposeBlocks:
    """Consume structured output (or asked_as's chosen-call fallback) privately."""

    def __init__(self, *, structured: bool) -> None:
        self.structured = structured
        self.blocks = ResponseBlocks()
        self.parser = ComposedSections()
        self.tool_index: int | None = None
        self.tool_id = f"compose_{uuid4().hex}"

    def take(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        if (start := event.get("contentBlockStart")) and (tool := start["start"].get("toolUse")):
            if (
                self.structured
                or tool.get("name") != "compose_answer"
                or self.tool_index is not None
            ):
                raise ValueError("Invalid composition tool.")
            self.tool_index = start["contentBlockIndex"]
            self.tool_id = tool["toolUseId"]
        delta = event.get("contentBlockDelta")
        if (
            delta
            and "toolUse" in delta["delta"]
            and (self.structured or delta["contentBlockIndex"] != self.tool_index)
        ):
            raise ValueError("Invalid composition tool.")
        # ResponseBlocks normally parses tool input here. Composition validates it
        # incrementally and at message completion, so truncated input can retain its
        # max_tokens stop reason without returning raw or repaired JSON.
        end = event.get("contentBlockStop")
        if not end or end["contentBlockIndex"] != self.tool_index:
            self.blocks.take(event)
        if delta:
            value = delta["delta"]
            if "toolUse" in value:
                return self.parser.take(value["toolUse"].get("input", ""))
            if self.structured and "text" in value:
                return self.parser.take(value["text"])
        return []

    def reply(self, model_id: str) -> ModelReply:
        reply = self.blocks.reply(model_id)
        if reply.stop not in {"end_turn", "tool_use"}:
            return replace(reply, content=[])
        answer = self.parser.answer()
        private = [block for block in reply.content if "reasoningContent" in block]
        call = {
            "toolUse": {
                "toolUseId": self.tool_id,
                "name": "compose_answer",
                "input": answer,
            }
        }
        return replace(reply, content=[*private, call], stop="tool_use")


class StreamingClaudeAgentModel(ClaudeAgentModel):
    def with_language(self, language: ResponseLanguage) -> StreamingClaudeAgentModel:
        # The streaming operation is the answerer's alone (complete responses: Converse).
        return type(self)(
            self.allowed,
            client=StreamingResponseLanguageClient(self.client, language),
            engine=self.engine,
        )

    async def stream(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        output_tokens: int,
        on_text: Callable[[str], Awaitable[None]],
    ) -> ModelReply:
        if model_id not in self.allowed:
            raise ValueError("허용된 Claude 모델만 사용할 수 있습니다.")
        request = cached(
            {
                "modelId": model_id,
                "system": system(),
                "messages": messages,
                "toolConfig": {"tools": tools, "toolChoice": {"auto": {}}},
                "inferenceConfig": {"maxTokens": output_tokens},
            }
        )
        request = tool_effort(request)
        blocks = ResponseBlocks()

        async def take(event: dict[str, Any]) -> None:
            text = blocks.take(event)
            if text:
                await on_text(text)

        try:
            await self._receive(request, take)
            return blocks.reply(model_id)
        except ModelUnavailable as error:
            blocks.failed_usage(error, model_id)
            raise
        finally:
            blocks.record_usage(model_id, self.engine)

    async def stream_compose(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        output_tokens: int,
        on_section: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        low_latency: bool = False,
    ) -> ModelReply:
        """One final writer, with only the grounded answer schema and no public raw JSON.

        The callback receives a complete section, not proof that its references are
        authorized or known. The host must check those before publishing the section.
        """
        if model_id not in self.allowed:
            raise ValueError("허용된 Claude 모델만 사용할 수 있습니다.")
        specs = [
            tool["toolSpec"]
            for tool in tools
            if tool.get("toolSpec", {}).get("name") == "compose_answer"
        ]
        if len(specs) != 1:
            raise ValueError("Composition requires exactly one compose_answer schema.")
        request = cached(
            {
                "modelId": model_id,
                "system": system(),
                "messages": messages,
                "toolConfig": {
                    "tools": [{"toolSpec": specs[0]}],
                    "toolChoice": {"tool": {"name": "compose_answer"}},
                },
                "inferenceConfig": {"maxTokens": output_tokens},
            },
            read_next=False,
        )
        prepared = asked_as(request, specs[0])
        structured = "toolConfig" not in prepared
        settings = prepared.get("additionalModelRequestFields", {})
        effort = (settings.get("output_config") or {}).get("effort")
        if (
            low_latency
            and structured
            and model(model_id) == "anthropic.claude-sonnet-5-5"
            and "thinking" not in settings
            and effort not in {"xhigh", "max"}
        ):
            # Opt in only after the host decides this is evidence-based composition,
            # not a new reasoning task. Sonnet 5.5 can skip up-front thinking:
            # https://platform.claude.com/docs/en/models/sonnet-5-5/whats-new-sonnet-5-5
            # It takes no other thinking field and is refused above effort high.
            prepared["additionalModelRequestFields"] = {
                **prepared.get("additionalModelRequestFields", {}),
                "thinking": {"type": "between_tools"},
            }
        blocks = ComposeBlocks(structured=structured)

        async def take(event: dict[str, Any]) -> None:
            for section in blocks.take(event):
                await on_section(section)

        try:
            await self._receive(prepared, take)
            if blocks.blocks.stop == "max_tokens":
                cut("compose_answer", request, {"usage": blocks.blocks.usage})
            return blocks.reply(model_id)
        except ModelUnavailable as error:
            blocks.blocks.failed_usage(error, model_id)
            raise
        finally:
            blocks.blocks.record_usage(model_id, self.engine)

    async def _receive(
        self,
        request: dict[str, Any],
        take: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        loop = asyncio.get_running_loop()
        events: asyncio.Queue[dict[str, Any] | Exception | None] = asyncio.Queue()
        stopped = threading.Event()
        opened: list[Any] = []

        def receive() -> None:
            started = False
            try:
                response = self._open(request)
                source = response["stream"]
                opened.append(source)
                try:
                    for event in source:
                        if stopped.is_set():
                            break
                        if error := stream_error(event):
                            raise error
                        # Even private reasoning or a partial tool input prevents
                        # replay. messageStart alone carries no generated content.
                        started |= any(
                            key in event
                            for key in (
                                "contentBlockStart",
                                "contentBlockDelta",
                                "contentBlockStop",
                                "messageStop",
                                "metadata",
                            )
                        )
                        loop.call_soon_threadsafe(events.put_nowait, event)
                finally:
                    source.close()
            except Exception as error:
                if not stopped.is_set():
                    classified = provider_error(error)
                    if isinstance(classified, ModelUnavailable):
                        classified.before_response = not started
                    loop.call_soon_threadsafe(events.put_nowait, classified)
            finally:
                if not stopped.is_set():
                    loop.call_soon_threadsafe(events.put_nowait, None)

        worker = asyncio.create_task(asyncio.to_thread(receive))
        try:
            while (event := await events.get()) is not None:
                if isinstance(event, Exception):
                    raise event
                await take(event)
            await worker
        finally:
            stopped.set()
            # Disconnecting this provider stream never starts another model request.
            if opened:
                opened[0].close()
            if not worker.done():
                worker.cancel()

    def _open(self, request: dict[str, Any]) -> Any:
        return self.client.converse_stream(**request)
