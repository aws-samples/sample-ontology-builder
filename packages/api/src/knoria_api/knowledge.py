"""The project's active knowledge and its versions."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from knoria_api.access import Role, require
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge_store import KnowledgeRepository, KnowledgeVersion, load_snapshot
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.firewall import visible


class ActiveKnowledge(BaseModel):
    version: KnowledgeVersion
    snapshot: KnowledgeSnapshot


class VersionList(BaseModel):
    versions: list[KnowledgeVersion]


def _knowledge(request: Request) -> KnowledgeRepository:
    return request.app.state.knowledge


Knowledge = Annotated[KnowledgeRepository, Depends(_knowledge)]
router = APIRouter(prefix="/projects/{project_id}/knowledge", tags=["knowledge"])


@router.get("")
def active_knowledge(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> ActiveKnowledge:
    require(projects, project_id, principal.sub, Role.VIEWER)
    version = knowledge.active(project_id)
    if version is None:
        raise HTTPException(404, "아직 반영된 지식이 없습니다.")
    snapshot = load_snapshot(artifacts, version)
    return ActiveKnowledge(
        version=version, snapshot=visible(snapshot, projects.scope_of(project_id, principal.sub))
    )


@router.get("/versions")
def list_versions(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, knowledge: Knowledge
) -> VersionList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return VersionList(
        versions=sorted(knowledge.list(project_id), key=lambda v: v.version, reverse=True)
    )


@router.get("/versions/{number}")
def knowledge_version(
    project_id: str,
    number: int,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> ActiveKnowledge:
    """An earlier version as it was published, to look back at; it cannot be edited."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    version = next((v for v in knowledge.list(project_id) if v.version == number), None)
    if version is None:
        raise HTTPException(404, "그 버전의 지식이 없습니다.")
    snapshot = load_snapshot(artifacts, version)
    return ActiveKnowledge(
        version=version, snapshot=visible(snapshot, projects.scope_of(project_id, principal.sub))
    )
