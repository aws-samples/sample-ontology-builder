"""Source knowledge can be read before the first canonical/SQL knowledge version."""

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from application.documents.document_store import document_prefix
from application.knowledge.change_evidence import store as store_evidence
from application.knowledge.change_store import new_change_set
from application.knowledge.knowledge_store import load_snapshot, prepare_snapshot
from application.projects.access import Role, require_whole_data
from core.knowledge.edit import Change, ConceptAdd, ConceptBind, apply_changes
from core.knowledge.proposal_identity import fingerprint
from knoria_api.auth import CurrentPrincipal
from knoria_api.expansion import ReviewRoute
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(
    prefix="/projects/{project_id}/knowledge/source-graph",
    tags=["knowledge"],
    route_class=ReviewRoute,
)


class Mapping(BaseModel):
    document_id: str = Field(max_length=200)
    analysis_version: int = Field(ge=1)
    page: int = Field(ge=0)
    node: str = Field(max_length=500)
    concept: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    new_concept: bool = False
    table: str = Field(max_length=300)
    columns: list[str] = Field(min_length=1, max_length=16)
    base_version: int = Field(ge=1)


@router.post("/mapping")
def mapping(
    project_id: str,
    body: Mapping,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    state = request.app.state
    proof = state.source_knowledge.evidence(
        project_id,
        body.document_id,
        body.analysis_version,
        body.page,
        body.node,
    )
    key = (
        f"{document_prefix(project_id, body.document_id)}/source-knowledge/"
        f"v{body.analysis_version:04d}/{body.page:05d}.json"
    )
    node = next(
        item
        for item in json.loads(state.document_files.get_json(key))["nodes"]
        if item["id"] == body.node
    )
    if node["kind"] != "concept":
        raise HTTPException(422, "개념의 식별 컬럼을 선택하세요.")
    active = state.knowledge.active(project_id)
    if active is None or active.version != body.base_version:
        raise HTTPException(409, "프로젝트 기준이 바뀌었습니다. 다시 확인하세요.")
    snapshot = load_snapshot(state.artifacts, active)
    refs = [
        f"document:{body.document_id}#analysis-{body.analysis_version}/segment-{entry['segment']}"
        for entry in proof["evidence"]
    ]
    changes: list[Change] = []
    if body.new_concept:
        changes.append(
            ConceptAdd(
                name=body.concept,
                label=node["label"],
                description=node["description"],
                source=refs[0],
            )
        )
    changes.append(ConceptBind(concept=body.concept, table=body.table, columns=body.columns))
    prepare_snapshot(apply_changes(snapshot, changes), snapshot)
    id = (
        "source-mapping-"
        + fingerprint([project_id, principal.sub, body.model_dump(mode="json")])[:24]
    )
    existing = state.knowledge_changes.get(project_id, id)
    if existing is not None and existing.status == "discarded":
        raise HTTPException(409, "같은 연결 제안이 이미 검토되었습니다. 기존 결정을 확인하세요.")
    change = existing or new_change_set(
        project_id,
        changes,
        title=f"{node['label']} · DB 연결",
        author=principal.sub,
        base_version=snapshot.version,
        origin=f"source-mapping:{body.document_id}:{body.node}",
        evidence_by_change={index: refs for index in range(len(changes))},
    ).model_copy(update={"id": id})
    if existing is None:
        state.knowledge_changes.put(store_evidence(state.artifacts, change))
    record_key = "SOURCE_MAPPING#" + body.node
    record = state.expansion_records.get(project_id, record_key)
    mapping_record = {**body.model_dump(), "change_id": id}
    if record is None or record.data != mapping_record:
        state.expansion_records.transact(
            project_id,
            {record_key: record.revision if record else None},
            {record_key: mapping_record},
        )
    return dict(change.model_dump(mode="json"))


@router.get("")
def graph(
    project_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    cursor: str = Query("", max_length=2500),
    document_id: str = Query("", max_length=200),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    response.headers["Cache-Control"] = "no-store"
    result: dict[str, Any] = request.app.state.source_knowledge.page(
        project_id, cursor, document_id
    )
    return result


@router.get("/evidence")
def evidence(
    project_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    document_id: str = Query(max_length=200),
    version: int = Query(ge=1),
    page: int = Query(ge=0),
    node: str = Query(max_length=500),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    response.headers["Cache-Control"] = "no-store"
    try:
        result: dict[str, Any] = request.app.state.source_knowledge.evidence(
            project_id, document_id, version, page, node
        )
        state = request.app.state
        mapped = state.expansion_records.get(project_id, "SOURCE_MAPPING#" + node)
        if mapped and (mapped.data["document_id"], mapped.data["analysis_version"]) == (
            document_id,
            version,
        ):
            change = state.knowledge_changes.get(project_id, mapped.data["change_id"])
            active = state.knowledge.active(project_id)
            if change and change.status == "applied" and active:
                snapshot = load_snapshot(state.artifacts, active)
                concept = next(
                    (c for c in snapshot.concepts if c.name == mapped.data["concept"]), None
                )
                if concept and all(
                    f"{mapped.data['table']}.{column}" in concept.identifiers
                    for column in mapped.data["columns"]
                ):
                    result["mapping"] = {
                        "concept": concept.name,
                        "label": concept.label,
                        "basis": "reviewed",
                    }
        return result
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/neighbors")
def neighbors(
    project_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    document_id: str = Query(max_length=200),
    version: int = Query(ge=1),
    node: str = Query(max_length=500),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    response.headers["Cache-Control"] = "no-store"
    result: dict[str, Any] = request.app.state.source_knowledge.neighbors(
        project_id, document_id, version, node
    )
    return result
