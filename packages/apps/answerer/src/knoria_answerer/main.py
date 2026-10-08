"""The answerer on Bedrock AgentCore Runtime: `POST /invocations` takes one data question
in and streams it as it is answered (stream.py).

AgentCore admits only the project's Cognito access tokens; the answerer verifies the
token again, as the API does, to know who asks and what they may see. It runs as a role
of its own, never the one customer accounts trust: every query of a customer's data runs
in the worker, which this role may invoke, as the steward's measurements do. Locally it
runs on port 8081 with the API's development sign-in (`mise run answerer-live`).
"""

import logging
import os
from collections.abc import AsyncIterator, Callable
from functools import cache
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext

from adapters.execution.analysis import worker_query, worker_scoped_query
from adapters.execution.deployed_runner import deployed_runner
from adapters.execution.question_starters import LambdaQuestionStarter
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from adapters.persistence.question_store import DynamoConversationRepository
from adapters.persistence.repository import DynamoProjectRepository
from adapters.warehouse.analysis import capped_query, scoped_query
from application.settings import get_settings
from knoria_answerer.stream import Services, ask
from knoria_api.auth import Authenticator, Unauthenticated, build_authenticator

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))

app = BedrockAgentCoreApp()


def _busy() -> Callable[[], None]:
    """The session said busy while an answer runs, idle again when it ends."""
    task = app.add_async_task("answer")

    def ended() -> None:
        app.complete_async_task(task)

    return ended


@cache
def services() -> Services:
    settings = get_settings()
    # The worker reaches the customer's data; without one (running against local data)
    # this process does, as the API does locally.
    worker = settings.question_function_name
    limit = settings.question_scan_limit_bytes
    projects = DynamoProjectRepository(settings.table_name)
    runner = deployed_runner(
        settings,
        query_factory=worker_query(worker, limit) if worker else capped_query(limit),
        scoped_query=(
            (worker_scoped_query(worker, limit) if worker else scoped_query(limit))
            if settings.scope_engine
            else None
        ),
        start_part=LambdaQuestionStarter(worker).start if worker else None,
        # A project its owner deleted (or is deleting) reads as none: its answer is not
        # written after it.
        project_open=lambda project_id: projects.get(project_id) is not None,
    )
    return Services(
        projects=projects,
        knowledge=DynamoKnowledgeRepository(settings.table_name),
        conversations=DynamoConversationRepository(settings.table_name),
        questions=runner.questions,
        runner=runner,
        busy=_busy,
        stop_questions=settings.stop_questions,
    )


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
    async for event in ask(services(), principal.sub, payload):
        yield event


if __name__ == "__main__":
    # AgentCore serves on 8080; locally, beside the steward there, on PORT.
    app.run(port=int(os.environ.get("PORT", "8080")))
