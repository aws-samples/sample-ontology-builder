"""Editing the knowledge: propose a change set, then apply it as a new version.

An editor may propose and apply in one step; a viewer proposes, and an editor
applies or discards. Applying re-checks the changes against the active version,
so a proposal made against an older version is applied only if it still fits.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints

from knoria_api.access import Role, require
from knoria_api.auth import CurrentPrincipal
from knoria_api.change_store import ChangeRepository, ChangeSet
from knoria_api.knowledge import Knowledge
from knoria_api.knowledge_store import load_snapshot, publish_version
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts
from knoria_core.knowledge.edit import Change, EditError, apply_changes, recorded


class ChangeInput(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    changes: list[Change] = Field(min_length=1, max_length=100)
    # An editor's own edit, applied right away instead of waiting for review.
    apply: bool = False


class ChangeList(BaseModel):
    changes: list[ChangeSet]


def _changes(request: Request) -> ChangeRepository:
    return request.app.state.knowledge_changes


def _graph(request: Request):
    return request.app.state.graph_loader


Changes = Annotated[ChangeRepository, Depends(_changes)]
router = APIRouter(prefix="/projects/{project_id}/knowledge/changes", tags=["knowledge"])


def _active(knowledge, artifacts, project_id: str):
    version = knowledge.active(project_id)
    if version is None:
        raise HTTPException(409, "아직 반영된 지식이 없습니다.")
    return load_snapshot(artifacts, version)


def _apply(request: Request, knowledge, artifacts, change: ChangeSet, user: str) -> ChangeSet:
    snapshot = _active(knowledge, artifacts, change.project_id)
    try:
        edited = recorded(snapshot, change.changes)
    except EditError as error:
        raise HTTPException(422, str(error)) from error
    now = datetime.now(UTC)
    edited = edited.model_copy(update={"version": snapshot.version + 1, "created_at": now})
    publish_version(
        artifacts,
        knowledge,
        edited,
        origin=f"change:{change.id}",
        applied="approved",
        replaces=snapshot.version,
    )
    _graph(request)(change.project_id, edited.version)
    return change.model_copy(
        update={
            "status": "applied",
            "applied_version": edited.version,
            "decided_by": user,
            "decided_at": now,
        }
    )


@router.get("")
def list_changes(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, changes: Changes
) -> ChangeList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return ChangeList(changes=changes.list(project_id))


@router.post("", status_code=201)
def propose(
    project_id: str,
    body: ChangeInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    changes: Changes,
) -> ChangeSet:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    if body.apply and not role.allows(Role.EDITOR):
        raise HTTPException(
            403, "지식을 바로 반영하려면 편집 권한이 필요합니다. 제안으로 보내세요."
        )
    snapshot = _active(knowledge, artifacts, project_id)
    try:
        apply_changes(snapshot, body.changes)  # checked now, so a proposal can apply
    except EditError as error:
        raise HTTPException(422, str(error)) from error
    change = ChangeSet(
        id=f"change-{datetime.now(UTC):%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
        project_id=project_id,
        title=body.title or f"변경 {len(body.changes)}개",
        changes=body.changes,
        status="pending",
        author=principal.sub,
        created_at=datetime.now(UTC),
        base_version=snapshot.version,
    )
    if body.apply:
        change = _apply(request, knowledge, artifacts, change, principal.sub)
    changes.put(change)
    return change


def _pending(changes: ChangeRepository, project_id: str, change_id: str) -> ChangeSet:
    change = changes.get(project_id, change_id)
    if change is None:
        raise HTTPException(404, "변경을 찾을 수 없습니다.")
    if change.status != "pending":
        raise HTTPException(409, "이미 처리된 변경입니다.")
    return change


@router.post("/{change_id}/apply")
def apply(
    project_id: str,
    change_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    changes: Changes,
) -> ChangeSet:
    require(projects, project_id, principal.sub, Role.EDITOR)
    change = _apply(
        request, knowledge, artifacts, _pending(changes, project_id, change_id), principal.sub
    )
    changes.put(change)
    return change


@router.post("/{change_id}/discard")
def discard(
    project_id: str,
    change_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    changes: Changes,
) -> ChangeSet:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    change = _pending(changes, project_id, change_id)
    if change.author != principal.sub and not role.allows(Role.EDITOR):
        raise HTTPException(403, "다른 사람의 제안은 편집 권한이 있어야 거둘 수 있습니다.")
    discarded = change.model_copy(
        update={"status": "discarded", "decided_by": principal.sub, "decided_at": datetime.now(UTC)}
    )
    changes.put(discarded)
    return discarded
