"""Project storage. One interface; in-memory for local runs and tests, DynamoDB when deployed."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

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
    # Whether its audio and video documents are transcribed by the speech-to-text service
    # (application.documents.transcription) to be analyzed: on unless its owner turns it off.
    transcribe_media: bool = True

    @property
    def base_language(self) -> str:
        return self.base or self.knowledge_languages[0]


@dataclass(frozen=True)
class Member:
    sub: str
    role: Role
    # What of the data the member may read; owners always read everything.
    scope: DataScope = EVERYTHING


@dataclass(frozen=True)
class ScopeChange:
    """An access decision with enough information to inspect or restore its scope."""

    id: str
    project_id: str
    member_sub: str
    actor: str
    at: datetime
    before: DataScope
    after: DataScope


# The documents a member was granted, and the collection each of those in one is of
# (application.projects.document_access.granted), by the project and the member.
GrantedDocuments = Callable[[str, str], tuple[frozenset[str], Mapping[str, str]]]


def with_documents(
    scope: DataScope, project_id: str, sub: str, granted: GrantedDocuments | None
) -> DataScope:
    """A member's stored scope with the documents they may read: those granted them, read
    now (none, where nothing says which). A member of all of the data reads every document,
    and is asked of none. A read that fails is no leave to go on without it."""
    if scope == EVERYTHING or granted is None:
        return scope
    documents, collected = granted(project_id, sub)
    return replace(scope, documents=documents, collected=collected)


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

    def set_transcribe_media(self, project_id: str, on: bool, at: datetime) -> Project | None:
        """The project with its recordings transcribed or not; None when it does not exist."""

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

    def members(self, project_id: str) -> list[Member]:
        """Each member, with the scope stored of the data: not the documents granted them,
        which are the grants' to say (scope_of)."""

    def scope_of(self, project_id: str, sub: str) -> DataScope:
        """The member's scope; Refused(404) when there is no membership. A membership
        without scope restrictions reads EVERYTHING; one with them, the documents it was
        granted beside the data (with_documents)."""

    def set_scope(
        self,
        project_id: str,
        sub: str,
        scope: DataScope,
        *,
        actor: str = "system",
        at: datetime | None = None,
    ) -> bool:
        """Change scope and append its audit record atomically. False for a missing member."""

    def scope_changes(self, project_id: str, sub: str) -> list[ScopeChange]:
        """The member's recorded scope decisions, oldest first."""


class InMemoryProjectRepository:
    """Contents are lost on restart."""

    def __init__(self) -> None:
        # Who grants the documents (knoria_api.app): none of them is anyone's until it says.
        self.granted_documents: GrantedDocuments | None = None
        self._projects: dict[str, Project] = {}
        self._roles: dict[tuple[str, str], Role] = {}
        self._scopes: dict[tuple[str, str], DataScope] = {}
        self._scope_changes: list[ScopeChange] = []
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

    def set_transcribe_media(self, project_id: str, on: bool, at: datetime) -> Project | None:
        project = self.get(project_id)
        if project is None:
            return None
        changed = replace(project, transcribe_media=on, updated_at=at)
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
        self._scope_changes = [c for c in self._scope_changes if c.project_id != project_id]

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
            Member(sub, role, self._scopes.get((project_id, sub), EVERYTHING))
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
        return with_documents(scope, project_id, sub, self.granted_documents)

    def set_scope(
        self,
        project_id: str,
        sub: str,
        scope: DataScope,
        *,
        actor: str = "system",
        at: datetime | None = None,
    ) -> bool:
        if (project_id, sub) not in self._roles:
            return False
        # A scope read (scope_of) and given back holds the documents granted then.
        scope = replace(scope, documents=frozenset(), collected={})
        change = ScopeChange(
            id=uuid4().hex,
            project_id=project_id,
            member_sub=sub,
            actor=actor,
            at=at or datetime.now(UTC),
            before=self._scopes.get((project_id, sub), EVERYTHING),
            after=scope,
        )
        self._scopes[(project_id, sub)] = scope
        self._scope_changes.append(change)
        return True

    def scope_changes(self, project_id: str, sub: str) -> list[ScopeChange]:
        return sorted(
            (c for c in self._scope_changes if c.project_id == project_id and c.member_sub == sub),
            key=lambda c: (c.at, c.id),
        )


def transcribes_media(projects: ProjectRepository, project_id: str) -> bool:
    """Whether the project's recordings are transcribed to be analyzed (on for one gone:
    its job is stopped elsewhere)."""
    project = projects.get(project_id)
    return project is None or project.transcribe_media


def knowledge_languages(projects: ProjectRepository, project_id: str) -> tuple[str, ...]:
    """The languages the project's knowledge is written and offered in, its base first
    (what an analysis writes in), then each it is offered in; one gone (being deleted)
    reads as a stored project does, its job stopped elsewhere."""
    project = projects.get(project_id)
    if project is None:
        return STORED_LANGUAGES
    base = project.base_language
    return (base, *(lang for lang in project.knowledge_languages if lang != base))
