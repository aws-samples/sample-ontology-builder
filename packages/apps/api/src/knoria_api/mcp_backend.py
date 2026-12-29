"""MCP stores, grounded document retrieval and delegated question intake."""

from functools import partial
from typing import Any, NoReturn

from fastapi import FastAPI, Request
from starlette.responses import JSONResponse

from adapters.execution.question_starters import LambdaQuestionStarter
from adapters.models.document_embeddings import DocumentEmbeddings
from adapters.persistence.agent_store import DynamoTurnReader
from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.change_store import DynamoChangeRepository
from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from adapters.persistence.question_store import (
    DynamoConversationRepository,
    DynamoQuestionRepository,
)
from adapters.persistence.repository import DynamoProjectRepository
from adapters.persistence.search_backends import backend as search_backend
from adapters.persistence.search_backends import marker, search_index
from application.analysis import deadlines
from application.documents.document_search import DocumentSearch
from application.knowledge.document_definitions import pending, pending_revision
from application.projects.source_store import InMemorySourceRepository
from application.questions.question_runner import QuestionRunner
from application.questions.question_starters import QuestionStarter
from application.refusals import Refused
from application.search.search_index import SearchIndex
from application.settings import Settings, get_settings
from core.source_context.model import ContextError
from knoria_api.auth import Principal, Unauthenticated
from knoria_api.collection_setup import attach_readonly as attach_collections
from knoria_api.realtime import attach as attach_realtime


class NoBearerAuthenticator:
    def authenticate(self, authorization: str) -> Principal:
        raise Unauthenticated("MCP requires a verified request principal")


def unavailable(*args: Any, **kwargs: Any) -> NoReturn:
    raise RuntimeError("MCP delegates answering to the question worker.")


def backend(settings: Settings | None = None, *, starter: QuestionStarter | None = None) -> FastAPI:
    """`starter`: how its questions are answered; None: the question worker's Lambda."""
    settings = settings or get_settings()
    if not all(
        (
            settings.table_name,
            settings.artifact_bucket,
            settings.document_bucket,
            search_backend(settings),
            settings.question_function_name or starter,
        )
    ):
        raise ValueError("Remote MCP requires deployed stores and the question worker.")
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    from knoria_api.knowledge_read_cache import KnowledgeReadCache

    app.state.knowledge_read_cache = KnowledgeReadCache()
    app.state.authenticator = NoBearerAuthenticator()
    app.state.projects = DynamoProjectRepository(settings.table_name)
    app.state.artifacts = S3ArtifactStore(settings.artifact_bucket)
    app.state.knowledge = DynamoKnowledgeRepository(settings.table_name)
    app.state.agent_turns_reader = DynamoTurnReader(settings.table_name)
    app.state.knowledge_changes = DynamoChangeRepository(settings.table_name)
    app.state.questions = deadlines.Overdue(
        DynamoQuestionRepository(
            settings.table_name,
            app.state.artifacts,
            membership_writes=settings.membership_writes,
            max_running=settings.max_running_questions,
        ),
        deadlines.question,
        keep=True,
    )
    app.state.conversations = DynamoConversationRepository(settings.table_name)
    app.state.documents = deadlines.Overdue(
        DynamoDocumentRepository(settings.table_name), deadlines.document
    )
    app.state.document_files = S3DocumentFiles(settings.document_bucket)
    # The remote surface only searches the index (its role: the collection's reads).
    app.state.document_search = DocumentSearch(
        app.state.documents,
        app.state.document_files,
        DocumentEmbeddings(
            settings.document_embedding_model, settings.document_embedding_region, interactive=True
        ),
        settings.document_embedding_model,
        search_index(settings, search=True) or SearchIndex(),
        indexed_as=marker(settings),
    )
    app.state.stop_questions = settings.stop_questions
    app.state.plan_ahead = settings.plan_ahead
    attach_realtime(app, settings)
    attach_collections(app, settings)
    from adapters.persistence.project_graph_runtime import attach as attach_project_graph

    attach_project_graph(app, settings, writable=False)
    app.state.question_starter = starter or LambdaQuestionStarter(settings.question_function_name)
    # The shared intake routes use only the runner's model selection, and an answer kept is
    # held to its reader by it (relations), the documents' definitions with it. Every answer
    # is a durable worker job; accidental local answering must fail before doing work.
    app.state.question_runner = QuestionRunner(
        questions=app.state.questions,
        knowledge=app.state.knowledge,
        artifacts=app.state.artifacts,
        sources=InMemorySourceRepository(),
        model_id=settings.llm_model_id,
        models=settings.model_choices,
        membership_writes=settings.membership_writes,
        query_factory=unavailable,
        model_client=unavailable,
        definitions=partial(pending, app.state.expansion_records, with_decisions=True),
        definitions_revision=pending_revision(app.state.expansion_records, app.state.knowledge),
        documents=app.state.document_reads.list,
    )

    @app.exception_handler(Refused)
    async def refused(request: Request, error: Refused) -> JSONResponse:
        headers = {"Retry-After": "5"} if error.status_code == 429 else None
        return JSONResponse(
            {"detail": error.detail}, status_code=error.status_code, headers=headers
        )

    @app.exception_handler(ContextError)
    async def context_unavailable(_request: Request, error: ContextError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    return app
