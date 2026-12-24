"""Review support lost through document deletion or collection exclusion."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from application.knowledge.evidence_review import EvidenceReport, EvidenceReview, SourceState
from application.knowledge.knowledge_store import (
    KnowledgeVersion,
    load_snapshot,
    next_version,
    publish_version,
)
from application.projects.access import Role, require_whole_data
from knoria_api.auth import CurrentPrincipal
from knoria_api.errors import coded
from knoria_api.knowledge import Knowledge
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

router = APIRouter(prefix="/projects/{project_id}/knowledge/evidence", tags=["knowledge"])


def service(request: Request) -> EvidenceReview:
    state = request.app.state
    return EvidenceReview(
        state.knowledge,
        state.artifacts,
        state.knowledge_changes,
        state.documents,
        state.document_collection_records,
        state.document_files,
    )


def active(knowledge: Knowledge, project: str) -> KnowledgeVersion:
    version = knowledge.active(project)
    if version is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다.")
    if version.project_id != project:
        raise coded(409, "knowledge.evidence_invalid", "활성 지식의 프로젝트가 맞지 않습니다.")
    return version


@router.get("")
def review_evidence(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    start: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    revision: int | None = None,
    version: int | None = None,
    needs_review: bool = True,
) -> EvidenceReport:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    current = knowledge.active(project_id)
    if current is None:
        return EvidenceReport(
            version=0,
            source_revision=knowledge.source_revision(project_id),
            complete=True,
            definitions=[],
            total=0,
            next=None,
            needs_review=0,
        )
    report = service(request).report(current)
    if (version is not None and version != current.version) or (
        revision is not None and revision != report.source_revision
    ):
        raise coded(
            409, "knowledge.evidence_moved", "지식 또는 원문이 바뀌었습니다. 다시 읽으세요."
        )
    items = [d for d in report.definitions if not needs_review or d.review_id]
    return report.model_copy(
        update={
            "definitions": [
                d.model_copy(update={"sources": d.sources[:3]})
                for d in items[start : start + limit]
            ],
            "total": len(items),
            "next": start + limit if start + limit < len(items) else None,
        }
    )


class SourcesPage(BaseModel):
    sources: list[SourceState]
    total: int
    next: int | None = None


@router.get("/sources")
def evidence_sources(
    project_id: str,
    target: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    version: int,
    revision: int,
    start: Annotated[int, Query(ge=0)] = 0,
) -> SourcesPage:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    report = service(request).report(active(knowledge, project_id))
    if (report.version, report.source_revision) != (version, revision):
        raise coded(
            409, "knowledge.evidence_moved", "지식 또는 원문이 바뀌었습니다. 다시 읽으세요."
        )
    found = next((d for d in report.definitions if d.target == target), None)
    if found is None:
        raise HTTPException(404, "근거 기록을 찾을 수 없습니다.")
    return SourcesPage(
        sources=found.sources[start : start + 100],
        total=found.total,
        next=start + 100 if start + 100 < found.total else None,
    )


class RetainDefinition(BaseModel):
    target: str = Field(max_length=300)
    review_id: str = Field(min_length=64, max_length=64)
    version: int = Field(ge=1)
    source_revision: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/retain")
def retain_definition(
    project_id: str,
    body: RetainDefinition,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> KnowledgeVersion:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    review = service(request)
    current = active(knowledge, project_id)
    report = review.report(current)
    found = next((d for d in report.definitions if d.target == body.target), None)
    if (
        found is None
        or found.review_id != body.review_id
        or not found.review_id
        or (body.version, body.source_revision) != (report.version, report.source_revision)
    ):
        raise coded(
            409, "knowledge.evidence_moved", "정의 또는 원문이 바뀌었습니다. 다시 검토하세요."
        )
    if not body.reason.strip():
        raise HTTPException(422, "직접 확정하는 이유를 적어 주세요.")
    held = load_snapshot(artifacts, current)
    ledger = review.kept(current, held)
    # The project's own from now on, in whosever words it was written: every text of it.
    ledger = ledger.model_copy(
        update={"words": {t: w for t, w in (ledger.words or {}).items() if t != body.target}}
    )
    ledger.definitions[body.target] = ledger.definitions[body.target].model_copy(
        update={
            "ownership": "person",
            "decided_by": principal.sub,
            "decision": f"evidence-retain:{body.review_id}",
            "reason": body.reason.strip(),
        }
    )
    snapshot = held.model_copy(
        update={
            "version": next_version(knowledge, project_id),
            "created_at": datetime.now(UTC),
        }
    )
    made = publish_version(
        artifacts,
        knowledge,
        snapshot,
        origin=f"evidence-retain:{body.review_id}",
        applied="approved",
        replaces=current.version,
        evidence=ledger,
        source_revision=body.source_revision,
    )
    request.app.state.published(project_id, made.version)
    return made
