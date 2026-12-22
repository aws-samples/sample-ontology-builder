"""The answerer on Bedrock AgentCore Runtime: `POST /invocations` takes one data question
in and streams it as it is answered (stream.py).

AgentCore admits only the project's Cognito access tokens; the answerer verifies the
token again, as the API does, to know who asks and what they may see. It binds that person
and project to the shared MCP client; intake dispatches a durable ask-only worker job.
Its role can call the configured Claude models; customer data is queried by the worker.
For local development against a
deployed worker it runs on port 8081 (`mise run answerer-live`).
"""

import logging
import os
from collections.abc import AsyncIterator, Callable
from functools import cache
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from fastapi import FastAPI

from adapters.models.agent_streaming import StreamingClaudeAgentModel
from application.settings import Settings, get_settings
from knoria_answerer.agent_stream import AgentServices
from knoria_answerer.agent_stream import stream as agent_stream
from knoria_answerer.stream import Services, ask
from knoria_answerer.wake import wake
from knoria_api.agent_setup import agent_backend
from knoria_api.auth import Authenticator, Unauthenticated, build_authenticator

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))

app = BedrockAgentCoreApp()
_backend_factory: Callable[[Settings], FastAPI] = agent_backend


def _busy() -> Callable[[], None]:
    """The session said busy while an answer runs, idle again when it ends."""
    task = app.add_async_task("answer")

    def ended() -> None:
        app.complete_async_task(task)

    return ended


@cache
def services() -> Services:
    return Services(api=_backend_factory(get_settings()), busy=_busy)


@cache
def agent_services() -> AgentServices:
    return AgentServices(services(), StreamingClaudeAgentModel(get_settings().model_choices))


def configure_local_backend(factory: Callable[[Settings], FastAPI]) -> None:
    """Install the explicit local entry point's backend before any request starts."""
    if get_settings().auth_mode != "dev":
        raise ValueError("A local answerer backend requires dev authentication.")
    if services.cache_info().currsize or agent_services.cache_info().currsize:
        raise RuntimeError("The answerer backend cannot change after startup.")
    global _backend_factory
    _backend_factory = factory


@cache
def _authenticator() -> Authenticator:
    return build_authenticator(get_settings())


@app.entrypoint
async def invoke(payload: dict[str, Any], context: RequestContext) -> AsyncIterator[dict[str, Any]]:
    headers = {k.lower(): v for k, v in (context.request_headers or {}).items()}
    try:
        principal = _authenticator().authenticate(headers.get("authorization", ""))
    except Unauthenticated:
        yield {
            "type": "error",
            "code": "answerer.unauthenticated",
            "message": "로그인이 필요합니다.",
            "status": 401,
        }
        return
    if payload.get("action") == "agent_run":
        async for event in agent_stream(
            agent_services(),
            principal.sub,
            str(payload.get("project_id", "")),
            str(payload.get("turn_id", "")),
        ):
            yield event
        return
    if payload.get("action") == "wake":
        async for event in wake(
            agent_services(), principal.sub, str(payload.get("project_id", ""))
        ):
            yield event
        return
    async for event in ask(services(), principal.sub, payload):
        yield event


if __name__ == "__main__":
    # AgentCore serves on 8080; locally, beside the steward there, on PORT.
    app.run(port=int(os.environ.get("PORT", "8080")))
