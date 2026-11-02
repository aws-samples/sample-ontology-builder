"""Project storage. One interface; in-memory for local runs and tests, DynamoDB when deployed."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from application.projects.access import Role
from application.refusals import Refused
from core.knowledge.model import LANGUAGES
from core.query.firewall import EVERYTHING, DataScope

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


# The languages a project's knowledge is written in (core.knowledge.model.LANGUAGES), the
# first its base: what an analysis writes its words in, the others each item's forms
# (core.knowledge.forms). A project stored before the setting holds Korean alone, what its
# knowledge is written in; a new one is made in every language, Korean its base.
STORED_LANGUAGES: tuple[str, ...] = ("ko",)
NEW_PROJECT_LANGUAGES: tuple[str, ...] = LANGUAGES


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime
    knowledge_languages: tuple[str, ...] = STORED_LANGUAGES
    # What its analysis writes in, kept apart from the languages it is offered in: fixed
    # once it is analysed (its knowledge is written in it), while those may be any.
    # None: a project stored before it was kept, whose first language it is.
    base: str | None = None

    @property
    def base_language(self) -> str:
        return self.base or self.knowledge_languages[0]


@dataclass(frozen=True)
class Member:
    sub: str
    role: Role
    # What of the data the member may read; owners always read everything.
    scope: DataScope = EVERYTHING


class ProjectRepository(Protocol):
    def create(self, project: Project, owner_sub: str) -> None:
        """Store the project together with its owner membership, atomically."""

    def get(self, project_id: str) -> Project | None: ...

    def rename(self, project_id: str, name: str, description: str, at: datetime) -> Project | None:
        """The project with its new name and description; None when it does not exist."""

    def set_languages(
        self, project_id: str, languages: tuple[str, ...], base: str, at: datetime
    ) -> Project | None:
        """The project with its knowledge languages now `languages` and its base `base`;
        None when it does not exist."""

    def add_member(self, project_id: str, sub: str, role: Role) -> None: ...

    def close(self, project_id: str) -> None:
        """Its owner deleted it: marked closed first (then no one reaches it, whatever
        membership is left), then no one is a member. It leaves every list, before it is
        erased; a close stopped between the two is still closed, and re-driven."""

    def closed(self, project_id: str) -> bool:
        """Its owner deleted it (close ran): what it made may be erased."""

    def reopen(self, project_id: str, members: list[Member]) -> None:
        """Closed and never erased (its erasure could not start): its `members` again,
        each with their role and scope, and no longer closed."""

    def forget(self, project_id: str) -> None:
        """The project's own record, gone."""

    def role_of(self, project_id: str, sub: str) -> Role | None: ...

    def list_for(self, sub: str) -> list[tuple[Project, Role]]:
        """Projects the user is a member of, with their role in each."""

    def members(self, project_id: str) -> list[Member]: ...

    def scope_of(self, project_id: str, sub: str) -> DataScope:
        """The member's scope; Refused(404) when there is no membership. A membership
        without scope restrictions reads EVERYTHING."""

    def set_scope(self, project_id: str, sub: str, scope: DataScope) -> bool:
        """False when `sub` is not a member."""


class InMemoryProjectRepository:
    """Contents are lost on restart."""

    def __init__(self) -> None:
        self._projects: dict[str, Project] = {}
        self._roles: dict[tuple[str, str], Role] = {}
        self._scopes: dict[tuple[str, str], DataScope] = {}
        # When each was closed.
        self._closed: dict[str, datetime] = {}

    def create(self, project: Project, owner_sub: str) -> None:
        self._projects[project.id] = project
        self._roles[(project.id, owner_sub)] = Role.OWNER

    def get(self, project_id: str) -> Project | None:
        return None if project_id in self._closed else self._projects.get(project_id)

    def rename(self, project_id: str, name: str, description: str, at: datetime) -> Project | None:
        project = self.get(project_id)
        if project is None:
            return None
        renamed = replace(project, name=name, description=description, updated_at=at)
        self._projects[project_id] = renamed
        return renamed

    def set_languages(
        self, project_id: str, languages: tuple[str, ...], base: str, at: datetime
    ) -> Project | None:
        project = self.get(project_id)
        if project is None:
            return None
        changed = replace(project, knowledge_languages=languages, base=base, updated_at=at)
        self._projects[project_id] = changed
        return changed

    def add_member(self, project_id: str, sub: str, role: Role) -> None:
        self._roles[(project_id, sub)] = role

    def close(self, project_id: str) -> None:
        self._closed.setdefault(project_id, datetime.now(UTC))
        for key in [k for k in self._roles if k[0] == project_id]:
            self._roles.pop(key)
            self._scopes.pop(key, None)

    def closed(self, project_id: str) -> bool:
        return project_id in self._closed

    def closed_since(self) -> dict[str, datetime]:
        """Each closed project, and when it was closed."""
        return dict(self._closed)

    def reopen(self, project_id: str, members: list[Member]) -> None:
        for member in members:
            self.add_member(project_id, member.sub, member.role)
            if member.scope != EVERYTHING:
                self._scopes[(project_id, member.sub)] = member.scope
        self._closed.pop(project_id, None)

    def forget(self, project_id: str) -> None:
        self.close(project_id)
        self._projects.pop(project_id, None)
        self._closed.pop(project_id, None)

    def role_of(self, project_id: str, sub: str) -> Role | None:
        return self._roles.get((project_id, sub))

    def list_for(self, sub: str) -> list[tuple[Project, Role]]:
        return [
            (self._projects[project_id], role)
            for (project_id, member), role in self._roles.items()
            if member == sub and project_id not in self._closed
        ]

    def members(self, project_id: str) -> list[Member]:
        return [
            Member(sub, role, self.scope_of(project_id, sub))
            for (project, sub), role in sorted(self._roles.items())
            if project == project_id
        ]

    def scope_of(self, project_id: str, sub: str) -> DataScope:
        key = (project_id, sub)
        # Read the scope before checking membership: close removes the membership before
        # its scope, so a restriction removed during deletion never becomes EVERYTHING.
        scope = self._scopes.get(key, EVERYTHING)
        if key not in self._roles:
            raise Refused(404, "프로젝트를 찾을 수 없습니다.")
        return scope

    def set_scope(self, project_id: str, sub: str, scope: DataScope) -> bool:
        if (project_id, sub) not in self._roles:
            return False
        self._scopes[(project_id, sub)] = scope
        return True


def knowledge_languages(projects: ProjectRepository, project_id: str) -> tuple[str, ...]:
    """The languages the project's knowledge is written and offered in, its base first
    (what an analysis writes in), then each it is offered in; one gone (being deleted)
    reads as a stored project does, its job stopped elsewhere."""
    project = projects.get(project_id)
    if project is None:
        return STORED_LANGUAGES
    base = project.base_language
    return (base, *(lang for lang in project.knowledge_languages if lang != base))
