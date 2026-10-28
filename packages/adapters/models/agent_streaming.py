"""Claude's public response text streamed as it arrives; reasoning stays private."""

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from adapters.models.agent_chat import ClaudeAgentModel, cached
from application.questions.agent_loop import SYSTEM, ModelReply
from application.questions.cost_metrics import spent
from core.bedrock import tokens_of, usd
from core.response_language import ResponseLanguage, StreamingResponseLanguageClient

RUNS_AS = {"StreamingClaudeAgentModel": ("answerer",)}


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
        if any(key.endswith("Exception") for key in event):
            # Provider errors can echo inputs. Only the error type leaves this adapter.
            raise RuntimeError(next(key for key in event if key.endswith("Exception")))
        return None

    def reply(self, model_id: str) -> ModelReply:
        if not self.stop:
            raise RuntimeError("모델 응답 연결이 완료 전에 끝났습니다.")
        tokens = tokens_of(self.usage)
        spent(tokens, model_id, "agent_chat")
        return ModelReply(
            content=[self.blocks[index] for index in sorted(self.blocks)],
            input_tokens=tokens["input"] + tokens["cached"] + tokens["written"],
            output_tokens=tokens["output"],
            usd=usd(tokens, model_id),
            stop=self.stop,
        )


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
        loop = asyncio.get_running_loop()
        events: asyncio.Queue[dict[str, Any] | Exception | None] = asyncio.Queue()
        stopped = threading.Event()
        opened: list[Any] = []

        def receive() -> None:
            try:
                response = self._open(
                    cached(
                        {
                            "modelId": model_id,
                            "system": SYSTEM,
                            "messages": messages,
                            "toolConfig": {"tools": tools, "toolChoice": {"auto": {}}},
                            "inferenceConfig": {"maxTokens": output_tokens},
                        }
                    )
                )
                source = response["stream"]
                opened.append(source)
                try:
                    for event in source:
                        if stopped.is_set():
                            break
                        loop.call_soon_threadsafe(events.put_nowait, event)
                finally:
                    source.close()
            except Exception as error:
                if not stopped.is_set():
                    loop.call_soon_threadsafe(events.put_nowait, error)
            finally:
                if not stopped.is_set():
                    loop.call_soon_threadsafe(events.put_nowait, None)

        worker = asyncio.create_task(asyncio.to_thread(receive))
        blocks = ResponseBlocks()
        try:
            while (event := await events.get()) is not None:
                if isinstance(event, Exception):
                    raise event
                text = blocks.take(event)
                if text:
                    await on_text(text)
            await worker
            return blocks.reply(model_id)
        finally:
            stopped.set()
            # Disconnecting this provider stream never starts another model request.
            if opened:
                opened[0].close()
            if not worker.done():
                worker.cancel()

    def _open(self, request: dict[str, Any]) -> Any:
        return self.client.converse_stream(**request)
