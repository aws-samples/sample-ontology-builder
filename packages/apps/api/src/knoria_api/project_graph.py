"""Versioned project-graph exploration, independent of SQL knowledge publication."""

from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from application.knowledge.project_graph_store import GraphChanged
from application.projects.access import Role, require, require_whole_data
from knoria_api.auth import CurrentPrincipal
from knoria_api.documents import permitted_document
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(prefix="/projects/{project_id}/knowledge/project-graph", tags=["knowledge"])


@router.get("")
def graph(
    project_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    manifest: str = Query("", max_length=64),
    query: str = Query("", max_length=300),
    kind: str = Query("", max_length=40),
    node: str = Query("", max_length=500),
    offset: int = Query(0, ge=0),
    limit: int = Query(60, ge=1, le=100),
    origin: Literal["", "document", "web", "database"] = "",
    perspective: Literal["business", "data", "api"] = "business",
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return cast(
            dict[str, Any],
            request.app.state.project_graph.read(
                project_id,
                principal.sub,
                manifest=manifest,
                query=query,
                kind=kind,
                node=node,
                offset=offset,
                limit=limit,
                origin=origin,
                perspective=perspective,
            ),
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/documents/{document_id}")
def document_connections(
    project_id: str,
    document_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """What one document is connected to: the data it names and the documents that name
    the same data, things or terms (core.project_graph.document_links)."""
    response.headers["Cache-Control"] = "no-store"
    state = request.app.state
    permitted_document(
        projects, project_id, principal.sub, state.documents, document_id, state.document_access
    )
    try:
        return cast(
            dict[str, Any],
            state.project_graph.document_connections(project_id, principal.sub, document_id),
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error


class Rebuild(BaseModel):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=8, ge=1, le=16)
    batch: str = Field(default="", max_length=64)


@router.post("/refresh")
def refresh(
    project_id: str,
    body: Rebuild,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    try:
        return cast(
            dict[str, Any],
            request.app.state.project_graph.refresh(
                project_id,
                limit=body.limit,
                offset=body.offset,
                batch=body.batch,
            ),
        )
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌어 연결 갱신을 다시 시작해야 합니다.") from error


class IdentityDecisionInput(BaseModel):
    # Two documents' namesakes the editor is shown (a candidate, or decided before), and
    # whether they are one thing, two, or undecided again.
    subject: str = Field(min_length=1, max_length=500)
    object: str = Field(min_length=1, max_length=500)
    judgment: Literal["confirmed", "distinct", "open"]


@router.post("/identities")
def decide_identity(
    project_id: str,
    body: IdentityDecisionInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """An editor's word on two namesakes: shown as one, as two, or as a candidate again."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    try:
        decision = request.app.state.project_graph.decide_identity(
            project_id,
            principal.sub,
            body.subject,
            body.object,
            body.judgment,
            datetime.now(UTC),
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "같은 이름의 후보를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"decision": decision}


class AccessGrant(BaseModel):
    target_kind: Literal["document", "collection"]
    target_id: str = Field(min_length=1, max_length=200)
    readers: list[str] = Field(max_length=200)
    reason: str = Field(min_length=1, max_length=1000)
    revision: int | None = Field(default=None, ge=1)


@router.put("/document-access")
def grant(
    project_id: str,
    body: AccessGrant,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, bool]:
    require(projects, project_id, principal.sub, Role.OWNER)
    state = request.app.state
    repository = (
        state.documents if body.target_kind == "document" else state.document_collection_records
    )
    if repository.get(project_id, body.target_id) is None:
        raise HTTPException(404, "자료를 찾을 수 없습니다.")
    state.document_access.set_grant(
        project_id,
        principal.sub,
        f"{body.target_kind}:{body.target_id}",
        body.readers,
        body.reason,
        body.revision,
    )
    return {"saved": True}
