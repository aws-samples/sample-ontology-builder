"""Claude setup and complete responses, shared with the agent_streaming adapter."""

import asyncio
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client
from adapters.models.reasoning import without_reasoning
from application.questions.agent_errors import ModelUnavailable
from application.questions.agent_loop import ModelReply, system
from application.questions.cost_metrics import spent, unmeasured
from application.questions.question_models import claude_only
from core.bedrock import model, tokens_of, usd
from core.outside_errors import error_code, sdk_failed
from core.response_language import ResponseLanguage, ResponseLanguageClient

# The worker: a registered evaluation's agent-path answers (knoria_api.evaluation_agent).
RUNS_AS = {"ClaudeAgentModel": ("answerer", "worker")}

# Give a slow first response more time before failing the transport. This does not
# reduce first-token latency or add a retry. The loop renews its 120 s lease before
# each model call; keep a 30 s margin instead of allowing a silent call to outlive it.
AGENT_READ_TIMEOUT_SECONDS = 90

CACHE_POINT = {"cachePoint": {"type": "default"}}


def cached(request: dict[str, Any], *, read_next: bool = True) -> dict[str, Any]:
    """`request` with its prefix cached (Bedrock prompt caching, checked 2026-10-28: the
    Claude 5.5 models take up to 4 points, from 512 tokens of prefix, in tools, system and
    messages, read in that order): a point after the tools, one after the system prompt
    (a response language's instruction a client adds after it is cached with the
    messages), and one after the last message, which the turn's next response reads as
    its prefix. The words sent are the same; the turn's transcript is not changed (the
    last message is copied). A miss is a request as it was, its usage says which.

    `read_next` False: no point after the last message, for the turn's final compose,
    whose transcript no later request sends as its prefix. Its write (1.25x the input)
    would be read by nothing: the compose request itself never reads the tool loop's
    (2026-10-31, Sonnet 5.5 on Bedrock: a structured-output format leaves only the tools
    read, a thinking change none, and the loop's tools are not the compose's)."""
    # Normalize before choosing cache boundaries. The loop may have changed its tools
    # or compacted results; compose changes the request's format as well. Never cache
    # or send private signatures against one of those new prefixes.
    messages = without_reasoning(request["messages"])
    if messages and read_next:
        messages = [
            *messages[:-1],
            {**messages[-1], "content": [*messages[-1]["content"], CACHE_POINT]},
        ]
    return {
        **request,
        "system": [*request["system"], CACHE_POINT],
        "toolConfig": {
            **request["toolConfig"],
            "tools": [*request["toolConfig"]["tools"], CACHE_POINT],
        },
        "messages": messages,
    }


def tool_effort(request: dict[str, Any]) -> dict[str, Any]:
    """Use moderate adaptive thinking throughout Sonnet 5.5's automatic tool loop.

    Keep final composition and other models on their own policies. An explicitly
    selected effort takes precedence. Use one setting throughout the tool loop.
    """
    tools = request.get("toolConfig", {})
    if (
        model(request["modelId"]) != "anthropic.claude-sonnet-5-5"
        or tools.get("toolChoice") != {"auto": {}}
        or not any("toolSpec" in tool for tool in tools.get("tools", []))
    ):
        return request
    additional = request.get("additionalModelRequestFields", {})
    output = additional.get("output_config", {})
    if "effort" in output:
        return request
    return {
        **request,
        "additionalModelRequestFields": {
            **additional,
            "output_config": {**output, "effort": "medium"},
        },
    }


def provider_error(error: Exception) -> Exception:
    """Classify only recognized provider transport/service failures, never request text."""
    # ConverseStream event codes begin with lower case; SDK service codes use upper
    # case. Both identify the same failures, independent of private error messages.
    code = (error_code(error) or "").casefold()
    if sdk_failed(error, "ReadTimeoutError") or code == "modeltimeoutexception":
        return ModelUnavailable("timeout")
    if sdk_failed(
        error,
        "ConnectionError",
        "ConnectionClosedError",
        "ConnectTimeoutError",
        "EndpointConnectionError",
    ):
        return ModelUnavailable("connection")
    if code in {
        "throttlingexception",
        "serviceunavailableexception",
        "modelnotreadyexception",
        "internalserverexception",
        "modelstreamerrorexception",
    }:
        return ModelUnavailable("unavailable")
    return error


class ClaudeAgentModel:
    def __init__(
        self, allowed: tuple[str, ...], client: Any = None, *, engine: str | None = "agent_chat"
    ) -> None:
        self.allowed = claude_only(allowed)
        # What its calls' cost is said under (cost_metrics); None: its client's owner says
        # it (an evaluation answer counts every call of the answer, said once).
        self.engine = engine
        self.client = client or model_client(
            Config(
                connect_timeout=5,
                read_timeout=AGENT_READ_TIMEOUT_SECONDS,
                retries={"total_max_attempts": 1, "mode": "standard"},
            ),
            streaming=True,
        )

    def with_language(self, language: ResponseLanguage) -> ClaudeAgentModel:
        return type(self)(
            self.allowed, client=ResponseLanguageClient(self.client, language), engine=self.engine
        )

    async def complete(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        output_tokens: int,
        *,
        forced: str | None = None,
    ) -> ModelReply:
        """`forced`: the tool the response must call (the host's final compose). The 5.5
        models refuse a forced tool choice; the client (forced_tool.ForcedToolAsOutput)
        asks it as they take it, and answers as the call."""
        if model_id not in self.allowed:
            raise ValueError("허용된 Claude 모델만 사용할 수 있습니다.")
        choice = {"tool": {"name": forced}} if forced else {"auto": {}}
        request = cached(
            {
                "modelId": model_id,
                "system": system(),
                "messages": messages,
                "toolConfig": {"tools": tools, "toolChoice": choice},
                "inferenceConfig": {"maxTokens": output_tokens},
            },
            read_next=forced is None,
        )
        if forced is None:
            request = tool_effort(request)
        try:
            response = await asyncio.to_thread(self._invoke, request)
        except BaseException:
            if self.engine is not None:
                unmeasured(model_id, self.engine)
            raise
        usage = response.get("usage")
        known = isinstance(usage, dict) and {"inputTokens", "outputTokens"} <= usage.keys()
        tokens = tokens_of(usage if known else {})
        if self.engine is not None:
            if known:
                spent(tokens, model_id, self.engine)
            else:
                unmeasured(model_id, self.engine)
        return ModelReply(
            content=response["output"]["message"]["content"],
            input_tokens=tokens["input"] + tokens["cached"] + tokens["written"],
            output_tokens=tokens["output"],
            usd=usd(tokens, model_id) if known else None,
            stop=response.get("stopReason", "end_turn"),
        )

    def _invoke(self, request: dict[str, Any]) -> Any:
        try:
            return self.client.converse(**request)
        except Exception as error:
            classified = provider_error(error)
            if classified is error:
                raise
            if isinstance(classified, ModelUnavailable):
                classified.before_response = True
            raise classified from None
