"""Projects: the unit that owns sources, knowledge versions and questions."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints, field_validator

from application.knowledge.knowledge_store import load_snapshot
from application.projects.access import Role, require
from application.projects.project_deletion import busy_with
from application.projects.repository import (
    NEW_PROJECT_LANGUAGES,
    Member,
    Project,
    ProjectRepository,
)
from core.knowledge.identifiers import column_parts
from core.knowledge.model import Language
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import RowScope, rows_stored, unheld
from knoria_api.auth import CurrentPrincipal

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

log = logging.getLogger(__name__)


class ProjectInput(BaseModel):
    name: Name
    # Left out: a new project's is empty; an edit keeps it (as the languages below).
    description: Description | None = None
    # The languages the knowledge is written in, its base first (Project.knowledge_languages).
    # Left out: a new project's are every language, Korean its base; an edit keeps them.
    knowledge_languages: Annotated[list[Language], Field(min_length=1, max_length=3)] | None = None
    # Whether its audio and video are transcribed to be analyzed (Project.transcribe_media).
    # Left out: a new project's is on; an edit keeps it.
    transcribe_media: bool | None = None

    @field_validator("knowledge_languages")
    @classmethod
    def _each_once(cls, languages: list[Language] | None) -> list[Language] | None:
        if languages is not None and len(set(languages)) != len(languages):
            raise ValueError("같은 언어를 두 번 고를 수 없습니다.")
        return languages


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime
    # Its base language first: what an analysis writes the knowledge in.
    knowledge_languages: list[str]
    transcribe_media: bool = True
    role: Role

    @classmethod
    def of(cls, project: Project, role: Role) -> ProjectOut:
        return cls(**vars(project), role=role)


class ProjectList(BaseModel):
    projects: list[ProjectOut]


# A table as the knowledge names it: a scoped table id (table_<hex>), or a legacy id
# (database.table); a column, either followed by its name, which may hold dots (a field
# path). _checked_scope refuses a name the knowledge does not hold.
TableName = Annotated[str, StringConstraints(pattern=r"^[\w-]+(?:\.[\w-]+)?$")]
ColumnName = Annotated[str, StringConstraints(pattern=r"^[\w-]+(?:\.[\w-]+)+$")]


class RowScopeInput(BaseModel):
    """The rows a member may read: of a concept's key ("store" 3: every table holding the
    store's key alike), or of one table by its own column. Held by the queries Knoria
    writes and runs, not by the engine's session policy."""

    concept: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    table: TableName | None = None
    column: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    values: Annotated[
        list[Annotated[str, StringConstraints(max_length=200)]], Field(min_length=1, max_length=200)
    ]


class ScopeInput(BaseModel):
    """What of the data a member may read. `tables` None: every table; else only these.
    `rows`: the rows they may read of them (none: every row)."""

    tables: list[TableName] | None = None
    denied_columns: list[ColumnName] = []
    rows: list[RowScopeInput] = Field(default=[], max_length=20)


class MemberOut(BaseModel):
    sub: str
    role: Role
    tables: list[str] | None
    denied_columns: list[str]
    # The rows they may read (none: every row), as set (RowScopeInput).
    rows: list[dict[str, Any]] = []
    # Of `rows`, those of nothing the knowledge holds now (a concept removed, a table gone):
    # until each is set again or taken off, the member reads no row (row_scope.unheld).
    rows_unheld: list[dict[str, Any]] = []
    # Source -> whether the engine holds the scope there (held; firewall_only; a refusal's
    # code, scope.policy_too_large: the scope is too fine for it, and questions are refused).
    engine: dict[str, str] = {}

    @classmethod
    def of(cls, member: Member) -> MemberOut:
        tables = member.scope.tables
        return cls(
            sub=member.sub,
            role=member.role,
            tables=sorted(tables) if tables is not None else None,
            denied_columns=sorted(member.scope.denied_columns),
            rows=rows_stored(member.scope.rows),
        )


class MemberList(BaseModel):
    members: list[MemberOut]


def repository(request: Request) -> ProjectRepository:
    kept: ProjectRepository = request.app.state.projects
    return kept


Repository = Annotated[ProjectRepository, Depends(repository)]
router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("")
def list_projects(principal: CurrentPrincipal, repo: Repository) -> ProjectList:
    return ProjectList(projects=[ProjectOut.of(p, r) for p, r in repo.list_for(principal.sub)])


@router.post("", status_code=201)
def create_project(body: ProjectInput, principal: CurrentPrincipal, repo: Repository) -> ProjectOut:
    now = datetime.now(UTC)
    languages = tuple(body.knowledge_languages or NEW_PROJECT_LANGUAGES)
    project = Project(
        id=f"project-{uuid.uuid4().hex[:12]}",
        name=body.name,
        description=body.description or "",
        created_at=now,
        updated_at=now,
        knowledge_languages=languages,
        base=languages[0],
        transcribe_media=body.transcribe_media is not False,
    )
    repo.create(project, owner_sub=principal.sub)
    return ProjectOut.of(project, Role.OWNER)


@router.get("/{project_id}")
def get_project(project_id: str, principal: CurrentPrincipal, repo: Repository) -> ProjectOut:
    return ProjectOut.of(*require(repo, project_id, principal.sub, Role.VIEWER))


@router.patch("/{project_id}")
def rename_project(
    project_id: str,
    body: ProjectInput,
    request: Request,
    principal: CurrentPrincipal,
    repo: Repository,
) -> ProjectOut:
    """A new name and description, and the knowledge's languages; editors and owners may
    give them. A language added is written from the knowledge there is (its forms
    generated in the worker, no source read again); one taken away keeps its forms."""
    current, role = require(repo, project_id, principal.sub, Role.EDITOR)
    if (
        body.transcribe_media is not None
        and body.transcribe_media != current.transcribe_media
        and role != Role.OWNER
    ):
        # Where its recordings go (a speech-to-text service) is the owner's to say.
        raise HTTPException(403, "음성·영상 받아쓰기는 프로젝트 소유자만 바꿀 수 있습니다.")
    now = datetime.now(UTC)
    languages = tuple(body.knowledge_languages or current.knowledge_languages)
    # What its analysis writes in stays once it is analysed (its knowledge is written in
    # it): the languages it is offered in are any, each but the base generated. Before,
    # the first chosen is the base the analysis will write in.
    base = current.base_language if _analysed(request, project_id) else languages[0]
    description = current.description if body.description is None else body.description
    project = repo.rename(project_id, body.name, description, now)
    if project is not None and (languages, base) != (
        current.knowledge_languages,
        current.base_language,
    ):
        project = repo.set_languages(project_id, languages, base, now)
        added = set(languages) - set(current.knowledge_languages)
        if project is not None and added and request.app.state.knowledge.active(project_id):
            # Written from the knowledge there is, in the worker: no source read again.
            request.app.state.translations(project_id)
        starter = getattr(request.app.state, "document_translations", None)
        if project is not None and added and starter is not None:
            # The documents' words too, from their analyses: no document read again.
            starter(project_id)
    if (
        project is not None
        and body.transcribe_media is not None
        and body.transcribe_media != current.transcribe_media
    ):
        project = repo.set_transcribe_media(project_id, body.transcribe_media, now)
    if project is None:
        raise HTTPException(404, "프로젝트를 찾을 수 없습니다.")
    return ProjectOut.of(project, role)


def _analysed(request: Request, project_id: str) -> bool:
    """Whether the project's knowledge has a base language already: a version of it, or an
    analysis started, which writes in it."""
    state = request.app.state
    if state.knowledge.list(project_id):
        return True
    return any(state.analyses.list(project_id, s.id) for s in state.sources.list(project_id))


class DeleteInput(BaseModel):
    # The project's name, typed again: deleting cannot be undone.
    confirm: str


class Deleting(BaseModel):
    id: str
    status: str = "deleting"


@router.delete("/{project_id}", status_code=202)
def delete_project(
    project_id: str,
    body: DeleteInput,
    request: Request,
    principal: CurrentPrincipal,
    repo: Repository,
) -> Deleting:
    """The owner deletes the project with everything it made; it leaves every list now,
    and what it made is erased in the worker."""
    project, _ = require(repo, project_id, principal.sub, Role.OWNER)
    if body.confirm.strip() != project.name:
        raise HTTPException(422, "프로젝트 이름이 맞지 않습니다.")
    state = request.app.state
    busy = busy_with(
        project_id,
        state.sources,
        state.analyses,
        state.documents,
        getattr(state, "document_collection_records", None),
    )
    if busy:
        raise HTTPException(409, f"{busy} 끝난 뒤에 지워 주세요.")
    # What Knoria made in the account for the project's connections (way B) is removed
    # first, from their records: erased with the project, a record would leave them made.
    managed = getattr(state, "connections", None)
    left = [c for c in managed.list(project_id) if c.status != "deleted"] if managed else []
    if managed is not None and left:
        for connection in left:
            if managed.removable(connection):
                managed.remove(project_id, connection.id, by_source=True)
        raise HTTPException(
            409, "Knoria가 만든 DB 연결을 지우는 중입니다. 몇 분 뒤 다시 지워 주세요."
        )
    members = repo.members(project_id)
    repo.close(project_id)
    try:
        state.project_eraser.start(project_id)
    except ClientError as error:
        # Refused before it was delivered (4xx: throttled, denied): nothing will erase it,
        # so it is its owner's again, to delete once more. Anything else (a 5xx, a
        # timeout) may have been delivered: it stays closed, for the erasure that may run.
        if error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 500) >= 500:
            raise
        log.exception("project erasure refused")
        repo.reopen(project_id, members)
        raise HTTPException(
            503, "프로젝트 삭제를 시작하지 못했습니다. 잠시 뒤 다시 시도해 주세요."
        ) from None
    return Deleting(id=project_id)


@router.get("/{project_id}/members")
def list_members(
    project_id: str, principal: CurrentPrincipal, repo: Repository, request: Request
) -> MemberList:
    require(repo, project_id, principal.sub, Role.OWNER)
    state = request.app.state
    runner = getattr(state, "question_runner", None)
    found = repo.members(project_id)
    version = state.knowledge.active(project_id) if any(m.scope.rows for m in found) else None
    whole = load_snapshot(state.artifacts, version) if version is not None else None
    members = []
    for member in found:
        said = MemberOut.of(member)
        if runner is not None and member.scope.tables is not None:
            said.engine = runner.engine_holds(project_id, member.sub)
        if whole is not None:
            rows = member.scope.translated(whole.table_aliases).rows
            said.rows_unheld = rows_stored(unheld(whole, rows))
        members.append(said)
    return MemberList(members=members)


def _checked_scope(request: Request, project_id: str, body: ScopeInput) -> DataScope:
    """The scope as the knowledge names it: each table and column its own name (Athena
    reads them without regard to case), none unknown, and no partition key denied (a
    table is kept out whole instead: its newest data is found by that key)."""
    names = [*(body.tables or []), *body.denied_columns]
    version = request.app.state.knowledge.active(project_id)
    if version is None:
        if names or body.rows:
            raise HTTPException(409, "지식이 적용된 뒤에 테이블과 컬럼을 골라 정합니다.")
        return DataScope(tables=frozenset() if body.tables is not None else None)
    snapshot = load_snapshot(request.app.state.artifacts, version)
    rows = _checked_rows(snapshot, body.rows)
    tables = {t.id.lower(): t for t in snapshot.tables}
    unknown = [n for n in body.tables or [] if n.lower() not in tables]
    denied: set[str] = set()
    for name in body.denied_columns:
        # A scoped table id holds no dot; the column after it may (a field path).
        table_id, column = column_parts(name.lower())
        table = tables.get(table_id)
        found = (
            next((c for c in table.columns if c.name.lower() == column), None) if table else None
        )
        if table is None or found is None:
            unknown.append(name)
            continue
        if found.partition_key or found.name in table.temporal_partition_keys:
            raise HTTPException(
                422,
                f"{table.id}.{found.name}은(는) 파티션 컬럼이라 숨길 수 없습니다: 최신 데이터를 이 "
                "컬럼으로 찾습니다. 숨기려면 테이블을 범위에서 빼 주세요.",
            )
        denied.add(f"{table.id}.{found.name}")
    if unknown:
        raise HTTPException(422, f"지식에 없는 이름입니다: {', '.join(sorted(unknown))}")
    return DataScope(
        tables=(
            frozenset(tables[n.lower()].id for n in body.tables)
            if body.tables is not None
            else None
        ),
        denied_columns=frozenset(denied),
        rows=rows,
    )


def _checked_rows(snapshot: Any, asked: list[RowScopeInput]) -> tuple[RowScope, ...]:
    """The row rules as the knowledge names them: a concept it holds a key of, or a table
    and one of its columns; values as given. One naming nothing it holds is refused."""
    concepts = {c.name.lower(): c for c in snapshot.concepts}
    tables = {t.id.lower(): t for t in snapshot.tables}
    found = []
    for rule in asked:
        values = frozenset(v.strip() for v in rule.values if v.strip())
        if not values:
            raise HTTPException(422, "행 범위에는 볼 수 있는 값이 하나 이상 있어야 합니다.")
        if bool(rule.concept) == bool(rule.table):
            raise HTTPException(422, "행 범위는 개념이나 테이블 중 하나로 정합니다.")
        if rule.concept:
            concept = concepts.get(rule.concept.lower())
            if concept is None or not any(
                b.aligned and len(b.columns) == 1 for b in concept.bindings
            ):
                raise HTTPException(422, f"지식에 키가 없는 개념입니다: {rule.concept}")
            found.append(RowScope(values=values, concept=concept.name))
            continue
        table = tables.get((rule.table or "").lower())
        column = (
            next((c for c in table.columns if c.name.lower() == rule.column.lower()), None)
            if table
            else None
        )
        if table is None or column is None:
            raise HTTPException(422, f"지식에 없는 이름입니다: {rule.table}.{rule.column}")
        found.append(RowScope(values=values, table=table.id, column=column.name))
    return tuple(found)


def _tell_documents_apart(request: Request, project_id: str) -> None:
    """The knowledge says which of its words are a document's before the first member kept
    to part of the data reads it (EvidenceReview.keep): knowledge published before that was
    kept with it. Not told, what people wrote is kept from them with what documents say,
    until its next version: closed, and no reason to refuse the owner."""
    from knoria_api.knowledge_evidence import service

    active = request.app.state.knowledge.active(project_id)
    if active is None:
        return
    try:
        service(request).keep(active)
    except Exception:
        log.exception("knowledge.words_not_kept", extra={"project": project_id})


@router.put("/{project_id}/members/{sub}/scope")
def set_member_scope(
    project_id: str,
    sub: str,
    body: ScopeInput,
    principal: CurrentPrincipal,
    repo: Repository,
    request: Request,
) -> MemberOut:
    """Owners decide what of the data each member reads; an owner reads everything."""
    require(repo, project_id, principal.sub, Role.OWNER)
    role = repo.role_of(project_id, sub)
    if role is None:
        raise HTTPException(404, "멤버를 찾을 수 없습니다.")
    if role is not Role.VIEWER:
        raise HTTPException(
            400, "데이터 범위는 뷰어에게만 정합니다. 편집자와 소유자는 모든 데이터를 봅니다."
        )
    scope = _checked_scope(request, project_id, body)
    if scope != EVERYTHING:
        _tell_documents_apart(request, project_id)
    if not repo.set_scope(project_id, sub, scope, actor=principal.sub, at=datetime.now(UTC)):
        raise HTTPException(404, "멤버를 찾을 수 없습니다.")
    log.info(
        "access.scope_changed",
        extra={"project": project_id, "actor": principal.sub, "subject": sub},
    )
    said = MemberOut.of(Member(sub, role, scope))
    runner = getattr(request.app.state, "question_runner", None)
    if runner is not None and scope.tables is not None:
        said.engine = runner.engine_holds(project_id, sub)
    return said
