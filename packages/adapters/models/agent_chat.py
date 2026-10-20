"""Claude setup and complete responses, shared with the agent_streaming adapter."""

import asyncio
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client
from application.questions.agent_loop import SYSTEM, ModelReply
from application.questions.cost_metrics import spent
from application.questions.question_models import claude_only
from core.bedrock import tokens_of, usd
from core.response_language import ResponseLanguage, ResponseLanguageClient

# The worker: a registered evaluation's agent-path answers (knoria_api.evaluation_agent).
RUNS_AS = {"ClaudeAgentModel": ("answerer", "worker")}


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
                read_timeout=60,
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
        response = await asyncio.to_thread(
            self._invoke,
            {
                "modelId": model_id,
                "system": SYSTEM,
                "messages": messages,
                "toolConfig": {"tools": tools, "toolChoice": choice},
                "inferenceConfig": {"maxTokens": output_tokens},
            },
        )
        tokens = tokens_of(response.get("usage", {}))
        if self.engine is not None:
            spent(tokens, model_id, self.engine)
        return ModelReply(
            content=response["output"]["message"]["content"],
            input_tokens=tokens["input"] + tokens["cached"] + tokens["written"],
            output_tokens=tokens["output"],
            usd=usd(tokens, model_id),
            stop=response.get("stopReason", "end_turn"),
        )

    def _invoke(self, request: dict[str, Any]) -> Any:
        return self.client.converse(**request)
