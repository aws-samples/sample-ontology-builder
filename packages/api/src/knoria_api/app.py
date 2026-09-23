from fastapi import FastAPI

from knoria_api import projects, sources
from knoria_api.auth import Authenticator, build_authenticator
from knoria_api.repository import (
    DynamoProjectRepository,
    InMemoryProjectRepository,
    ProjectRepository,
)
from knoria_api.settings import Settings, get_settings
from knoria_api.source_store import (
    DynamoSourceRepository,
    InMemoryCatalogStore,
    InMemorySourceRepository,
    S3CatalogStore,
)


def create_app(
    settings: Settings | None = None,
    authenticator: Authenticator | None = None,
    project_repository: ProjectRepository | None = None,
    athena_glue: sources.AthenaGlueConnector | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Knoria API")
    app.state.authenticator = authenticator or build_authenticator(settings)
    if settings.table_name:
        app.state.projects = project_repository or DynamoProjectRepository(settings.table_name)
        app.state.sources = DynamoSourceRepository(settings.table_name)
    else:
        app.state.projects = project_repository or InMemoryProjectRepository()
        app.state.sources = InMemorySourceRepository()
    app.state.catalogs = (
        S3CatalogStore(settings.artifact_bucket)
        if settings.artifact_bucket
        else InMemoryCatalogStore()
    )
    app.state.athena_glue = athena_glue or sources.BotoAthenaGlueConnector()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(projects.router)
    app.include_router(sources.router)
    return app
