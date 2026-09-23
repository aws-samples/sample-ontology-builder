from fastapi import FastAPI

from knoria_api import projects
from knoria_api.auth import Authenticator, build_authenticator
from knoria_api.repository import (
    DynamoProjectRepository,
    InMemoryProjectRepository,
    ProjectRepository,
)
from knoria_api.settings import Settings, get_settings


def create_app(
    settings: Settings | None = None,
    authenticator: Authenticator | None = None,
    project_repository: ProjectRepository | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Knoria API")
    app.state.authenticator = authenticator or build_authenticator(settings)
    app.state.projects = project_repository or (
        DynamoProjectRepository(settings.table_name)
        if settings.table_name
        else InMemoryProjectRepository()
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(projects.router)
    return app
