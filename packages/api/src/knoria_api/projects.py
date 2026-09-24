"""Projects: the unit that owns sources, knowledge versions and questions."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from knoria_api.access import Role, require
from knoria_api.auth import CurrentPrincipal
from knoria_api.repository import Member, Project, ProjectRepository
from knoria_core.query.firewall import DataScope

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class ProjectInput(BaseModel):
    name: Name
    description: Description = ""


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime
    role: Role

    @classmethod
    def of(cls, project: Project, role: Role) -> ProjectOut:
        return cls(**vars(project), role=role)


class ProjectList(BaseModel):
    projects: list[ProjectOut]


TableName = Annotated[str, StringConstraints(pattern=r"^[\w-]+\.[\w-]+$")]
ColumnName = Annotated[str, StringConstraints(pattern=r"^[\w-]+\.[\w-]+\.[\w-]+$")]


class ScopeInput(BaseModel):
    """What of the data a member may read. `tables` None: every table; else only these."""

    tables: list[TableName] | None = None
    denied_columns: list[ColumnName] = []


class MemberOut(BaseModel):
    sub: str
    role: Role
    tables: list[str] | None
    denied_columns: list[str]

    @classmethod
    def of(cls, member: Member) -> MemberOut:
        tables = member.scope.tables
        return cls(
            sub=member.sub,
            role=member.role,
            tables=sorted(tables) if tables is not None else None,
            denied_columns=sorted(member.scope.denied_columns),
        )


class MemberList(BaseModel):
    members: list[MemberOut]


def repository(request: Request) -> ProjectRepository:
    return request.app.state.projects


Repository = Annotated[ProjectRepository, Depends(repository)]
router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("")
def list_projects(principal: CurrentPrincipal, repo: Repository) -> ProjectList:
    return ProjectList(projects=[ProjectOut.of(p, r) for p, r in repo.list_for(principal.sub)])


@router.post("", status_code=201)
def create_project(body: ProjectInput, principal: CurrentPrincipal, repo: Repository) -> ProjectOut:
    now = datetime.now(UTC)
    project = Project(
        id=f"project-{uuid.uuid4().hex[:12]}",
        name=body.name,
        description=body.description,
        created_at=now,
        updated_at=now,
    )
    repo.create(project, owner_sub=principal.sub)
    return ProjectOut.of(project, Role.OWNER)


@router.get("/{project_id}")
def get_project(project_id: str, principal: CurrentPrincipal, repo: Repository) -> ProjectOut:
    return ProjectOut.of(*require(repo, project_id, principal.sub, Role.VIEWER))


@router.get("/{project_id}/members")
def list_members(project_id: str, principal: CurrentPrincipal, repo: Repository) -> MemberList:
    require(repo, project_id, principal.sub, Role.OWNER)
    return MemberList(members=[MemberOut.of(m) for m in repo.members(project_id)])


@router.put("/{project_id}/members/{sub}/scope")
def set_member_scope(
    project_id: str, sub: str, body: ScopeInput, principal: CurrentPrincipal, repo: Repository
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
    scope = DataScope(
        tables=frozenset(body.tables) if body.tables is not None else None,
        denied_columns=frozenset(body.denied_columns),
    )
    repo.set_scope(project_id, sub, scope)
    return MemberOut.of(Member(sub, role, scope))
