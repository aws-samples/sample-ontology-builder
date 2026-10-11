from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from adapters.execution.source_context import StepFunctionsContextStarter
from adapters.persistence.source_context_store import DynamoContextRepository
from application.projects.source_context import ContextService
from application.projects.source_context_jobs import ContextJobs, InlineContextStarter
from application.projects.source_context_store import ContextChanged, InMemoryContextRepository
from application.settings import Settings
from core.source_context.model import ContextError


def attach(app: FastAPI, settings: Settings) -> None:
    state = app.state
    state.source_context_enabled = settings.source_context or (
        settings.auth_mode == "dev"
        and not settings.table_name
        and not settings.source_function_name
    )
    state.source_context_records = (
        DynamoContextRepository(settings.table_name)
        if settings.table_name
        else InMemoryContextRepository()
    )
    state.source_context = ContextService(
        records=state.source_context_records,
        documents=state.documents,
        files=state.document_files,
        artifacts=state.artifacts,
        sources=state.sources,
        knowledge=state.knowledge,
        project_open=lambda project: state.projects.get(project) is not None,
    )
    state.source_context_starter = (
        StepFunctionsContextStarter(settings.source_context_state_machine_arn)
        if settings.source_context_state_machine_arn
        else InlineContextStarter(
            ContextJobs(state.source_context, state.analyses, settings.analysis_budget_bytes),
            state.analysis_starter,
        )
        if not settings.source_function_name
        else None
    )

    @app.exception_handler(ContextChanged)
    def _changed(_request: Request, _error: ContextChanged) -> JSONResponse:
        return JSONResponse(
            {"detail": "설명 자료 검토가 변경되었습니다. 다시 읽고 확인해 주세요."},
            status_code=409,
        )

    @app.exception_handler(ContextError)
    def _invalid(_request: Request, error: ContextError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=422)
