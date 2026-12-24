"""Editors approve descriptions; every reader receives only the active, scoped projection."""

from collections import Counter
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from application.analysis.analysis_store import AnalysisRun
from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import KnowledgeRepository, find_version, load_snapshot
from application.knowledge.views import view_of
from application.projects.access import Role, require, require_whole_data
from application.projects.source_context import ContextService
from application.projects.source_context_objects import load_revisions
from application.projects.source_context_store import ContextChanged, ContextDraft, Phase
from core.query.firewall import EVERYTHING
from core.source_context.bind import open_conflicts
from core.source_context.model import (
    Binding,
    BindingStatus,
    Collection,
    CollectionChoice,
    Dataset,
    DatasetMatch,
    MaterialInput,
    MaterialRef,
    TermChoice,
)
from core.source_context.project import runtime_view
from core.source_context.terms import definitions, term_alternatives
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(prefix="/projects/{project_id}", tags=["source-context"])


MAX_REVIEW_TERMS = 2000


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateContext(Input):
    request_id: str = Field(min_length=1, max_length=160)
    materials: list[MaterialInput] = Field(min_length=1, max_length=16)
    source_id: str = Field(default="", max_length=160)


class VersionInput(Input):
    version: int = Field(ge=1)


class ReuseContext(Input):
    request_id: str = Field(min_length=1, max_length=160)


class ReviewInput(VersionInput):
    choices: list[CollectionChoice] | None = Field(default=None, max_length=2000)
    # The person's whole term list replaces the draft's (the review body is in S3, not the
    # draft's item). Three specs gave 821 terms: a limit of 300 refused
    # every save of them, the person's dropping of conflicting ones included.
    terms: list[TermChoice] | None = Field(default=None, max_length=MAX_REVIEW_TERMS)
    accepted: list[str] | None = Field(default=None, max_length=30000)
    # Selecting all exact matches is explicit and applies to this one reviewed version.
    accept_exact: bool = False
    resolved: list[str] | None = Field(default=None, max_length=30000)
    accept_add: list[str] = Field(default=[], max_length=200)
    accept_remove: list[str] = Field(default=[], max_length=200)


class SourceContextDraftView(BaseModel):
    id: str
    source_id: str
    phase: Phase
    version: int
    created_at: datetime
    updated_at: datetime
    materials: list[MaterialInput]
    material_refs: list[MaterialRef]
    confirmed_revision: str
    analysis_id: str
    base_version: int | None
    error: str
    analysis_status: str = ""
    knowledge_version: int | None = None
    candidate: bool = False


class ContextReview(BaseModel):
    draft: SourceContextDraftView
    datasets: list[Dataset] = []
    # How each dataset's collection was chosen. Empty for a body bound before this was
    # kept (`matched` false): binding it again chooses anew.
    matches: list[DatasetMatch] = []
    matched: bool = False
    # The person's own choices: a review sends them all back, changed (choices replace).
    choices: list[CollectionChoice] = []
    collections: list[Collection] = []
    terms: list[TermChoice] = []
    # Terms two materials define differently, each one's definition, for a person to keep
    # one (or state their own).
    term_definitions: dict[str, list[str]] = {}
    term_alternatives: dict[str, list[TermChoice]] = {}
    counts: dict[str, int] = {}
    accepted: int = 0
    # Columns that declarations describe differently, none of them chosen yet.
    open_conflicts: int = 0
    warnings: list[str] = []
    analysis: AnalysisRun | None = None


class BindingPage(BaseModel):
    version: int
    bindings: list[Binding]
    total: int
    next: int | None = None


class Capabilities(BaseModel):
    enabled: bool
    can_review: bool


class ContextStatus(BaseModel):
    enabled: bool
    active_revision: str = ""
    configured_revision: str = ""
    drafts: list[SourceContextDraftView] = []


class DraftList(BaseModel):
    drafts: list[SourceContextDraftView]


def service(request: Request) -> ContextService:
    found: ContextService = request.app.state.source_context
    return found


def enabled(request: Request) -> None:
    if not request.app.state.source_context_enabled:
        raise HTTPException(409, "연결 설명 자료 기능이 아직 활성화되지 않았습니다.")
    if request.app.state.source_context_starter is None:
        raise HTTPException(503, "설명 자료 준비 작업이 설정되지 않았습니다.")


def get(request: Request, project: str, id: str) -> ContextDraft:
    try:
        return service(request).get(project, id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


def review_view(request: Request, draft: ContextDraft) -> ContextReview:
    view = ContextReview(draft=SourceContextDraftView.model_validate(draft.model_dump()))
    if draft.body_key or (draft.confirmed_revision and draft.phase != "confirming"):
        context = service(request).body(draft)
        view.datasets = context.datasets
        view.collections = context.collections
        view.terms = context.terms
        mapped = {d.collection_id for d in context.datasets if d.collection_id}
        view.counts = dict(Counter(b.status for b in context.bindings if b.collection.id in mapped))
        view.accepted = sum(b.accepted for b in context.bindings)
        at = {b.id: b for b in context.bindings}
        view.open_conflicts = len(
            {frozenset([id, *at[id].conflicts]) for id in open_conflicts(context.bindings)}
        )
        view.warnings = context.warnings
        view.term_definitions = definitions(context.terms)
        view.term_alternatives = term_alternatives(
            [service(request).material(draft.project_id, ref) for ref in context.materials]
        )
        kept = service(request).matches(draft)
        if kept is not None:
            view.matches, view.choices, view.matched = kept.datasets, kept.choices, True
    if draft.analysis_id:
        view.analysis = request.app.state.analyses.get(draft.project_id, draft.analysis_id)
        if view.analysis:
            view.draft.analysis_status = view.analysis.status
            view.draft.knowledge_version = view.analysis.knowledge_version
            view.draft.candidate = bool(view.analysis.candidate or view.analysis.held_candidate)
    return view


@router.get("/source-context/capabilities")
def capabilities(
    request: Request, project_id: str, principal: CurrentPrincipal, projects: ProjectRepo
) -> Capabilities:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    can_review = (
        role.allows(Role.EDITOR) and projects.scope_of(project_id, principal.sub) == EVERYTHING
    )
    return Capabilities(
        enabled=bool(
            can_review
            and request.app.state.source_context_enabled
            and request.app.state.source_context_starter
        ),
        can_review=can_review,
    )


@router.post("/source-context", status_code=201)
def create(
    request: Request,
    project_id: str,
    body: CreateContext,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    enabled(request)
    if body.source_id and service(request).sources.get(project_id, body.source_id) is None:
        raise HTTPException(404, "연결을 찾지 못했습니다.")
    draft = service(request).create(
        project_id, principal.sub, body.materials, body.request_id, body.source_id
    )
    request.app.state.source_context_starter.start(draft)
    return review_view(request, get(request, project_id, draft.id))


@router.get("/source-context")
def list_drafts(
    request: Request, project_id: str, principal: CurrentPrincipal, projects: ProjectRepo
) -> DraftList:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return DraftList(
        drafts=[
            SourceContextDraftView.model_validate(d.model_dump())
            for d in service(request).records.list(project_id)
            if not d.source_id and d.phase not in {"failed", "stale", "cancelled"}
        ][:50]
    )


@router.get("/source-context/{draft_id}")
def read(
    request: Request,
    project_id: str,
    draft_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return review_view(request, get(request, project_id, draft_id))


@router.post("/source-context/{draft_id}/reuse", status_code=201)
def reuse(
    request: Request,
    project_id: str,
    draft_id: str,
    body: ReuseContext,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    enabled(request)
    return review_view(
        request, service(request).reuse(project_id, draft_id, principal.sub, body.request_id)
    )


@router.get("/source-context/{draft_id}/bindings")
def bindings(
    request: Request,
    project_id: str,
    draft_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    version: Annotated[int, Query(ge=1)],
    start: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    status: BindingStatus | None = None,
    query: Annotated[str, Query(max_length=200)] = "",
    accepted: bool | None = None,
    include_unmapped: bool = False,
    # Only the declarations a person has to choose between.
    conflicting: bool = False,
) -> BindingPage:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    draft = get(request, project_id, draft_id)
    if draft.version != version:
        raise ContextChanged(draft_id)
    context = service(request).body(draft)
    mapped = {d.collection_id for d in context.datasets if d.collection_id}
    choosing = open_conflicts(context.bindings) if conflicting else set()
    values = [
        b
        for b in context.bindings
        if (include_unmapped or b.collection.id in mapped)
        and (not conflicting or b.id in choosing)
        and (status is None or b.status == status)
        and (accepted is None or b.accepted == accepted)
        and (
            not query
            or query.casefold()
            in " ".join(
                [
                    b.claim.description,
                    ".".join(b.claim.path),
                    *(f"{target.table}.{target.column or ''}" for target in b.targets),
                ]
            ).casefold()
        )
    ]
    end = min(start + limit, len(values))
    return BindingPage(
        version=version,
        bindings=values[start:end],
        total=len(values),
        next=end if end < len(values) else None,
    )


@router.patch("/source-context/{draft_id}")
def review(
    request: Request,
    project_id: str,
    draft_id: str,
    body: ReviewInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    enabled(request)
    accepted = body.accepted
    if body.accept_add or body.accept_remove:
        if accepted is not None or body.accept_exact:
            raise HTTPException(422, "적용할 설명을 한 가지 방식으로 선택해 주세요.")
        draft = get(request, project_id, draft_id)
        if draft.version != body.version:
            raise ContextChanged(draft_id)
        accepted = sorted(
            (
                {b.id for b in service(request).body(draft).bindings if b.accepted}
                | set(body.accept_add)
            )
            - set(body.accept_remove)
        )
    if body.accept_exact:
        if body.choices is not None:
            raise HTTPException(422, "데이터 연결을 저장한 뒤 적용할 설명을 선택해 주세요.")
        draft = get(request, project_id, draft_id)
        if draft.version != body.version:
            raise ContextChanged(draft_id)
        accepted = [
            b.id
            for b in service(request).body(draft).bindings
            if b.status in {"exact", "structural"}
        ]
    updated = service(request).review(
        project_id,
        draft_id,
        body.version,
        body.choices,
        body.terms,
        accepted,
        body.resolved,
    )
    return review_view(request, updated)


@router.post("/source-context/{draft_id}/rebind")
def rebind(
    request: Request,
    project_id: str,
    draft_id: str,
    body: VersionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    enabled(request)
    draft = get(request, project_id, draft_id)
    if draft.version != body.version:
        raise ContextChanged(draft_id)
    source = service(request).sources.get(project_id, draft.source_id)
    if not source:
        raise HTTPException(404, "연결을 찾지 못했습니다.")
    return review_view(request, service(request).bind_source(draft, source))


@router.post("/source-context/{draft_id}/confirm")
def confirm(
    request: Request,
    project_id: str,
    draft_id: str,
    body: VersionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    enabled(request)
    return review_view(
        request, service(request).confirm(project_id, draft_id, body.version, principal.sub)
    )


@router.post("/source-context/{draft_id}/analyze", status_code=202)
def analyze(
    request: Request,
    project_id: str,
    draft_id: str,
    body: VersionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    enabled(request)
    draft = get(request, project_id, draft_id)
    if draft.version != body.version:
        raise ContextChanged(draft_id)
    if not draft.confirmed_revision:
        raise HTTPException(409, "설명 자료를 먼저 확정해 주세요.")
    if draft.analysis_id:
        run = request.app.state.analyses.get(project_id, draft.analysis_id)
        if run and run.status == "failed":
            draft = service(request).retry_analysis(draft)
        elif draft.error and (run is None or run.stage == "queued"):
            draft = service(request).retry_scheduling(draft)
    elif draft.error:
        draft = service(request).retry_scheduling(draft)
    # Visible before queueing: a rollback must also see an apply that has no run yet.
    draft = service(request).mark_applying(draft)
    try:
        request.app.state.source_context_starter.start(draft, "apply")
    except Exception:
        service(request).fail_job(project_id, draft_id, draft.attempt)
        raise
    return review_view(request, get(request, project_id, draft_id))


@router.post("/source-context/{draft_id}/retry", status_code=202)
def retry(
    request: Request,
    project_id: str,
    draft_id: str,
    body: VersionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    enabled(request)
    draft = service(request).retry(project_id, draft_id, body.version)
    request.app.state.source_context_starter.start(draft)
    return review_view(request, get(request, project_id, draft_id))


@router.post("/source-context/{draft_id}/cancel")
def cancel(
    request: Request,
    project_id: str,
    draft_id: str,
    body: VersionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextReview:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return review_view(request, service(request).cancel(project_id, draft_id, body.version))


@router.get("/sources/{source_id}/context")
def source_status(
    request: Request,
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> ContextStatus:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    svc = service(request)
    if svc.sources.get(project_id, source_id) is None:
        raise HTTPException(404, "연결을 찾지 못했습니다.")
    active = svc.knowledge.active(project_id)
    head = svc.records.head(project_id, source_id)
    ref = load_snapshot(svc.artifacts, active).source_context.get(source_id, "") if active else ""
    drafts = []
    for draft in svc.records.list(project_id):
        if draft.source_id != source_id or draft.phase == "cancelled":
            continue
        view = SourceContextDraftView.model_validate(draft.model_dump())
        if draft.analysis_id:
            run = request.app.state.analyses.get(project_id, draft.analysis_id)
            if run:
                view.analysis_status = run.status
                view.knowledge_version = run.knowledge_version
                view.candidate = bool(run.candidate or run.held_candidate)
        drafts.append(view)
    return ContextStatus(
        enabled=request.app.state.source_context_enabled,
        active_revision=ref,
        configured_revision=head.configured_revision if head else "",
        drafts=drafts,
    )


@router.get("/knowledge/source-context")
def effective(
    request: Request,
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    require(projects, project_id, principal.sub, Role.VIEWER)
    # Also mounted by the narrow MCP/answerer backend, which has no context writer,
    # source connection stores or analysis scheduler.
    knowledge: KnowledgeRepository = request.app.state.knowledge
    artifacts: ArtifactStore = request.app.state.artifacts
    found = (
        knowledge.active(project_id)
        if version is None
        else find_version(knowledge, project_id, version)
    )
    if not found:
        raise HTTPException(404, "그 버전의 지식이 없습니다.")
    scope = projects.scope_of(project_id, principal.sub)
    seen = view_of(artifacts, load_snapshot(artifacts, found), scope)
    return {
        "version": found.version,
        **runtime_view(seen, load_revisions(artifacts, seen), whole=scope == EVERYTHING),
    }
