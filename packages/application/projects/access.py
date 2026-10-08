"""Project roles and the one place that enforces them.

Owners manage the project; editors change sources and knowledge; viewers read.
"""

from enum import StrEnum
from typing import TYPE_CHECKING

from fastapi import HTTPException

from core.query.firewall import EVERYTHING

if TYPE_CHECKING:
    from application.projects.repository import Project, ProjectRepository


class Role(StrEnum):
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"

    def allows(self, required: Role) -> bool:
        return _RANK[self] >= _RANK[required]


_RANK = {Role.VIEWER: 0, Role.EDITOR: 1, Role.OWNER: 2}


def require(
    repo: ProjectRepository, project_id: str, sub: str, minimum: Role
) -> tuple[Project, Role]:
    """The project and the caller's role in it, or an HTTP error.

    Non-members get the same 404 as a missing project, so existence is not revealed.
    """
    role = repo.role_of(project_id, sub)
    project = repo.get(project_id) if role else None
    if project is None or role is None:
        raise HTTPException(404, "프로젝트를 찾을 수 없습니다.")
    if not role.allows(minimum):
        raise HTTPException(403, "이 작업을 할 권한이 없습니다.")
    return project, role


def require_whole_data(
    repo: ProjectRepository, project_id: str, sub: str, minimum: Role = Role.VIEWER
) -> tuple[Project, Role]:
    """As require, and the caller reads all of the data: a member kept to part of it
    sees the knowledge as their scope shows it, not the sources' catalogs, profiles,
    pending changes and documents, which name, sample and describe every table."""
    project, role = require(repo, project_id, sub, minimum)
    if repo.scope_of(project_id, sub) != EVERYTHING:
        raise HTTPException(403, "데이터 일부만 볼 수 있는 멤버는 원본 정보를 볼 수 없습니다.")
    return project, role
