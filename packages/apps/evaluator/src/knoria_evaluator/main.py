"""File and conversational reference registration on one authenticated AgentCore runtime."""

import os
from collections.abc import AsyncIterator
from functools import cache
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext

from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.document_collections import DynamoCollectionReader
from adapters.persistence.document_store import DynamoDocumentReader, S3DocumentFiles
from adapters.persistence.evaluation_import_store import DynamoImportRepository
from adapters.persistence.expansion_store import DynamoExpansionReader
from adapters.persistence.repository import DynamoProjectRepository
from application.documents.collection_store import VisibleDocuments
from application.knowledge.evaluation_import_service import Registration
from application.settings import get_settings
from core.response_language import ResponseLanguage
from knoria_api.auth import Authenticator, Unauthenticated, build_authenticator
from knoria_evaluator.conversation import turn
from knoria_evaluator.project_definitions import ProjectDefinitions

app = BedrockAgentCoreApp()


@cache
def services() -> Registration:
    settings = get_settings()
    # Deliberately no reference repository: this runtime can only prepare private drafts.
    return Registration(
        DynamoImportRepository(settings.table_name, S3ArtifactStore(settings.artifact_bucket)),
        None,
        S3DocumentFiles(settings.document_bucket),
        DynamoProjectRepository(settings.table_name),
    )


@cache
def project_definitions(language: ResponseLanguage) -> ProjectDefinitions:
    settings = get_settings()
    return ProjectDefinitions(
        VisibleDocuments(
            DynamoDocumentReader(settings.table_name), DynamoCollectionReader(settings.table_name)
        ),
        S3DocumentFiles(settings.document_bucket),
        DynamoExpansionReader(settings.table_name),
        language,
    )


@cache
def authenticator() -> Authenticator:
    return build_authenticator(get_settings())


@app.entrypoint
async def invoke(payload: dict[str, Any], context: RequestContext) -> AsyncIterator[dict[str, Any]]:
    headers = {k.lower(): v for k, v in (context.request_headers or {}).items()}
    try:
        principal = authenticator().authenticate(headers.get("authorization", ""))
    except Unauthenticated:
        yield {"type": "error", "status": 401, "message": "로그인이 필요합니다."}
        return
    settings = get_settings()
    async for event in turn(
        services(),
        principal.sub,
        payload,
        model_id=settings.llm_model_id,
        project_definitions=project_definitions,
        region=os.environ.get("AWS_REGION", "ap-northeast-2"),
    ):
        yield event


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", "8080")))
