"""Agent services are installed only in the API and answerer, not remote MCP."""

from fastapi import FastAPI

from adapters.persistence.agent_store import DynamoTurnRepository
from application.questions.agent_models import AgentTurn
from application.questions.agent_service import AgentService
from application.questions.agent_store import InMemoryTurnRepository, TurnRepository
from application.settings import Settings
from knoria_api.mcp_backend import backend
from knoria_api.realtime import local, observed


def attach(app: FastAPI, settings: Settings, turns: TurnRepository | None = None) -> None:
    """`turns`: where its turns are kept; None: the deployment's table (memory without)."""
    if turns is None:
        turns = (
            DynamoTurnRepository(settings.table_name)
            if settings.table_name
            else InMemoryTurnRepository()
        )
    app.state.agent_chat = settings.agent_chat
    app.state.document_chat = settings.document_chat
    app.state.agent_service = AgentService(
        observed(turns, "agent_turn", local(app)),
        app.state.projects,
        app.state.knowledge,
        app.state.conversations,
        app.state.questions,
        settings.model_choices,
        # A word a reply teaches is proposed where the turn is taken in (the API's
        # create); the answerer only runs turns taken in, so its backend has none.
        changes=getattr(app.state, "knowledge_changes", None),
        relations=lambda project: app.state.question_runner.relations(project),
    )

    def source_readable(turn: AgentTurn) -> bool:
        documents = app.state.documents.get_many(turn.project_id, list(turn.source_revisions))
        policy = app.state.document_access.policy(turn.project_id, turn.user)
        return len(documents) == len(turn.source_revisions) and all(
            policy.allows(document) for document in documents
        )

    def documents_readable(turn: AgentTurn, ids: set[str]) -> set[str]:
        documents = app.state.documents.get_many(turn.project_id, sorted(ids))
        policy = app.state.document_access.policy(turn.project_id, turn.user)
        return {document.id for document in documents if policy.allows(document)}

    def sections_readable(turn: AgentTurn) -> bool:
        from application.refusals import Refused
        from knoria_api.agent_run import validate_sources

        if turn.status not in {"queued", "running", "waiting"}:
            return source_readable(turn)
        # Its checks include source_readable's (each pinned document read, its reader
        # allowed): read once, not twice in a row, at every check of a running turn.
        try:
            validate_sources(app.state, turn)
        except Refused:
            return False
        return True

    app.state.agent_service.sections_readable = sections_readable
    app.state.agent_service.source_readable = source_readable
    app.state.agent_service.documents_readable = documents_readable


def agent_backend(settings: Settings) -> FastAPI:
    if settings.auth_mode == "dev" and not settings.question_function_name:
        # Run query orchestration from this checkout too. create_app already attaches
        # the agent service and delegates only source SQL when source_function_name is set.
        from application.questions.question_starters import BackgroundQuestionStarter
        from knoria_api.app import create_app

        app = create_app(settings=settings)
        # MCP has a short request deadline. Intake returns immediately and its usual
        # observer waits for these durable records while local code runs the queries.
        starter = BackgroundQuestionStarter(app.state.question_runner)
        app.state.question_starter = starter
        app.state.question_runner.start_part = starter.start
        app.router.add_event_handler("shutdown", lambda: starter.close(wait=False))
        return app
    app = backend(settings)
    attach(app, settings)
    return app
