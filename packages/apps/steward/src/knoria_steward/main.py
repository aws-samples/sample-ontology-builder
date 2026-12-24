"""The steward on Bedrock AgentCore Runtime: `POST /invocations` answers one message and
streams the turn as it happens.

AgentCore admits only the project's Cognito access tokens; the steward verifies the token
again, as the API does, to know who is talking and what they may see. Locally it runs on
port 8080 with the API's development sign-in (`mise run steward`).
"""

import json
import logging
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from functools import cache, partial
from typing import Any

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext

from adapters.models.bedrock import question_client
from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.change_store import DynamoChangeRepository
from adapters.persistence.chat_store import DynamoChatRepository
from adapters.persistence.document_collections import DynamoCollectionReader
from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
from adapters.persistence.expansion_store import DynamoExpansionReader
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from adapters.persistence.question_store import DynamoQuestionRepository
from adapters.persistence.repository import DynamoProjectRepository
from adapters.persistence.source_store import DynamoSourceRepository
from adapters.warehouse.analysis import source_query
from application.analysis import deadlines
from application.analysis.deadlines import Overdue
from application.documents.collection_store import VisibleDocuments
from application.knowledge.document_definitions import pending, pending_revision
from application.questions.question_runner import QuestionRunner
from application.settings import get_settings
from core.knowledge.steward import Check, MeasureInput
from knoria_api.auth import Unauthenticated, build_authenticator
from knoria_steward.conversation import Services, turn

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "_measurer": ("steward",),
}


logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
REGION = os.environ.get("AWS_REGION", "ap-northeast-2")

app = BedrockAgentCoreApp()


def _measurer(runner: QuestionRunner, function_name: str):
    """Measurements run in the worker, which may reach the customer's data; without one
    (running against local data) they run here."""
    client = boto3.client("lambda") if function_name else None

    def for_turn(project_id: str, user: str) -> Callable[[MeasureInput], Check]:
        def run(request: MeasureInput) -> Check:
            if client is None:
                return runner.measure(project_id, user, request)
            response = client.invoke(
                FunctionName=function_name,
                Payload=json.dumps(
                    {
                        "action": "measure",
                        "project_id": project_id,
                        "user": user,
                        "request": request.model_dump(mode="json"),
                    }
                ),
            )
            body = json.loads(response["Payload"].read())
            if response.get("FunctionError"):
                return Check(label="측정", error=str(body.get("errorMessage", body))[:1000])
            return Check.model_validate(body)

        return run

    return for_turn


@cache
def services() -> Services:
    settings = get_settings()
    table = settings.table_name
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    changes = DynamoChangeRepository(table)
    # Jobs read as the API reads them: past their deadline, failed (deadlines.py).
    questions = Overdue(
        DynamoQuestionRepository(table, artifacts, membership_writes=settings.membership_writes),
        deadlines.question,
    )
    projects = DynamoProjectRepository(table)
    knowledge = DynamoKnowledgeRepository(table)
    documents = VisibleDocuments(
        Overdue(DynamoDocumentRepository(table), deadlines.document), DynamoCollectionReader(table)
    )
    # What each member may read of the data: the snapshot the steward sees is narrowed to it.
    runner = QuestionRunner(
        questions,
        knowledge,
        artifacts,
        Overdue(DynamoSourceRepository(table), deadlines.source),
        settings.llm_model_id,
        query_factory=source_query,
        model_client=question_client,
        membership_writes=settings.membership_writes,
        changes=changes,
        scopes=projects.scope_of,
        documents=documents.list,
    )
    # An answer it is asked about is held to its reader with what the documents define too,
    # which the knowledge it edits is not read with.
    expansion = DynamoExpansionReader(table)
    kept = replace(
        runner,
        definitions=partial(pending, expansion, with_decisions=True),
        definitions_revision=pending_revision(expansion, knowledge),
    )
    return Services(
        projects=projects,
        chats=DynamoChatRepository(table),
        changes=changes,
        documents=documents,
        questions=questions,
        artifacts=artifacts,
        files=S3DocumentFiles(settings.document_bucket),
        snapshot=runner.snapshot,
        read_by=runner.read_by,
        relations=kept.relations,
        measurer=_measurer(runner, settings.question_function_name),
        model_id=settings.llm_model_id,
        region=REGION,
    )


@cache
def _authenticator():
    return build_authenticator(get_settings())


@app.entrypoint
async def invoke(payload: dict[str, Any], context: RequestContext) -> AsyncIterator[dict]:
    headers = {k.lower(): v for k, v in (context.request_headers or {}).items()}
    try:
        principal = _authenticator().authenticate(headers.get("authorization", ""))
    except Unauthenticated:
        yield {"type": "error", "message": "로그인이 필요합니다.", "status": 401}
        return
    async for event in turn(services(), principal.sub, payload):
        yield event


if __name__ == "__main__":
    app.run()
