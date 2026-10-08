"""The current account's databases a project may read, from the deployed tables
(application.projects.current_account)."""

from adapters.persistence.repository import DynamoProjectRepository
from adapters.persistence.source_store import DynamoSourceRepository
from application.projects.current_account import databases
from application.settings import get_settings


def deployed_databases(project_id: str) -> list[str]:
    settings = get_settings()
    if not settings.table_name:
        return []
    return databases(
        project_id,
        DynamoProjectRepository(settings.table_name),
        DynamoSourceRepository(settings.table_name),
    )
