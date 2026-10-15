"""Project roles and the one place that enforces them.

Owners manage the project; editors change sources and knowledge; viewers read.
"""

from collections.abc import Iterable
from enum import StrEnum
from typing import TYPE_CHECKING

from application.refusals import Refused
from core.knowledge.identifiers import column_parts
from core.query.firewall import EVERYTHING, DataScope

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
        raise Refused(404, "프로젝트를 찾을 수 없습니다.")
    if not role.allows(minimum):
        raise Refused(403, "이 작업을 할 권한이 없습니다.")
    return project, role


def require_whole_data(
    repo: ProjectRepository, project_id: str, sub: str, minimum: Role = Role.VIEWER
) -> tuple[Project, Role]:
    """As require, and the caller reads all of the data: a member kept to part of it
    sees the knowledge as their scope shows it, not the sources' catalogs, profiles,
    pending changes and documents, which name, sample and describe every table."""
    project, role = require(repo, project_id, sub, minimum)
    if repo.scope_of(project_id, sub) != EVERYTHING:
        raise Refused(403, "데이터 일부만 볼 수 있는 멤버는 원본 정보를 볼 수 없습니다.")
    return project, role


def reads_within(scope: DataScope, tables: Iterable[str], columns: Iterable[str] = ()) -> bool:
    """Whether `scope` lets its member read what a query read: each of `tables` (as the
    knowledge names them, answer_scope.Relations), and none of the columns it denies in
    them among `columns` (the names the query reads them by, "*" for all of a table's).
    Names are compared as the firewall compares them (core.query.firewall, the ask path's
    check): without regard to case. What a member was shown is shown again only while
    their scope, as it is now, still lets them read it (application.questions.answer_scope)."""
    if scope == EVERYTHING:
        return True
    read = {t.lower() for t in tables}
    if scope.tables is not None and not read <= {t.lower() for t in scope.tables}:
        return False
    named = {c.lower() for c in columns}
    if "*" in named and read & {t.lower() for t in scope.no_star}:
        return False
    for denied in scope.denied_columns:
        # A scoped table id holds no dot; the column after it may (a field path).
        table, column = column_parts(denied.lower())
        if table in read and ("*" in named or column in named):
            return False
    return True
