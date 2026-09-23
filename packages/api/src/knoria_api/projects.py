"""Projects: the unit that owns sources, knowledge versions and questions."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from knoria_api.access import Role
from knoria_api.auth import CurrentPrincipal
from knoria_api.repository import Project, ProjectRepository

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
    # Non-members get the same 404 as a missing project, so existence is not revealed.
    role = repo.role_of(project_id, principal.sub)
    project = repo.get(project_id) if role else None
    if project is None or role is None:
        raise HTTPException(404, "프로젝트를 찾을 수 없습니다.")
    return ProjectOut.of(project, role)
