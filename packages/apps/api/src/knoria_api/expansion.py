"""Project-wide review of reusable knowledge, with private prepared changes and source proofs."""

import json
from collections.abc import Callable, Coroutine
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from starlette.responses import Response

from application.knowledge import candidate_texts
from application.knowledge.expansion_basis import validate_selected
from application.knowledge.expansion_decisions import ExpansionDecisions
from application.knowledge.expansion_evidence import ExpansionEvidence
from application.knowledge.expansion_models import (
    Candidate,
    DecisionRecord,
    ReviewCase,
    ReviewedCandidate,
)
from application.knowledge.expansion_publication import publish_decision, published_version
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict
from application.knowledge.identifier_manifest import first_snapshot
from application.knowledge.impact_reading import (
    asked_questions,
    held_back,
    held_message,
    impact_token,
    referenced_questions,
)
from application.knowledge.knowledge_store import load_snapshot
from application.knowledge.review_applicability import CandidateNotApplicable, candidate_issues
from application.knowledge.review_lifecycle import superseded_case
from application.projects.access import Role, require_whole_data
from application.projects.repository import knowledge_languages
from core.knowledge.edit import apply_changes
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from knoria_api.auth import CurrentPrincipal
from knoria_api.errors import coded
from knoria_api.evaluation_review import EvaluationReceipt, checked_evaluation
from knoria_api.projects import Repository as ProjectRepo


class ReviewRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original(request)
            except CandidateNotApplicable as error:
                raise HTTPException(
                    422,
                    {
                        "code": "knowledge.candidate_not_applicable",
                        "message": str(error),
                        "issues": error.issues,
                    },
                ) from error
            except ExpansionConflict as error:
                raise HTTPException(409, str(error)) from error
            except LookupError as error:
                raise HTTPException(404, str(error)) from error
            except ValueError as error:
                raise HTTPException(422, str(error)) from error

        return handle


router = APIRouter(
    prefix="/projects/{project_id}/knowledge/review",
    tags=["knowledge review"],
    route_class=ReviewRoute,
)


@router.get("/settings")
def settings(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    mode = request.app.state.connection_settings.knowledge_review_mode
    return {"mode": mode, "enabled": True, "manual_review": True}


def registry(request: Request) -> ExpansionRegistry:
    stored: ExpansionRegistry = request.app.state.expansion_registry
    return stored


def require_review_mode(request: Request) -> None:
    """Optional automation keeps its existing rollout gate; manual review does not."""
    if request.app.state.connection_settings.knowledge_review_mode != "review":
        raise HTTPException(409, "자동화는 지식 검토 모드에서 설정할 수 있습니다.")


def current(request: Request, project: str) -> KnowledgeSnapshot:
    knowledge = request.app.state.knowledge
    active = knowledge.active(project)
    return load_snapshot(request.app.state.artifacts, active) if active else first_snapshot(project)


def reconcile_reviews(request: Request, project: str) -> None:
    lifecycle = getattr(request.app.state, "review_lifecycle", None)
    if lifecycle is not None:
        lifecycle.ensure_current(project)


def case_payload(service: ExpansionRegistry, case: ReviewCase) -> dict[str, Any]:
    result = case.model_dump()
    superseded = superseded_case(service, case)
    if superseded:
        result["superseded"] = superseded
    return result


@router.get("/cases")
def cases(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    after: str = "",
    limit: int = Query(30, ge=1, le=100),
    include_resolved: bool = False,
    include_observations: bool = False,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    reconcile_reviews(request, project_id)
    from concurrent.futures import ThreadPoolExecutor

    from application.knowledge.expansion_basis import canonical_snapshot
    from application.knowledge.registration_review import case_view, classification
    from knoria_api.knowledge_evidence import service as evidence_service

    normalized = canonical_snapshot(current(request, project_id), request.app.state.identifiers)
    source_review = ExpansionEvidence(registry(request), evidence_service(request))
    found: list[ReviewCase] = []
    following = after
    # Bound cold reads even when most historical cases are resolved.
    for _ in range(5):
        page, following = registry(request).cases(project_id, following, limit - len(found))
        if not include_observations:
            with ThreadPoolExecutor(max_workers=8) as pool:
                dispositions = list(
                    pool.map(
                        lambda item: classification(registry(request), project_id, item),
                        page,
                    )
                )
            page = [
                item
                for item, disposition in zip(page, dispositions, strict=True)
                if disposition == "decision"
            ]
        page = [
            case_view(
                registry(request), project_id, source_review.view(project_id, item), normalized
            )
            for item in page
        ]
        found.extend(
            item for item in page if include_resolved or item.state in {"open", "prepared"}
        )
        if following is None or len(found) >= limit:
            break
    languages = _languages(request, project_id)
    texts = candidate_texts.read(registry(request).records, project_id, [item.id for item in found])
    return {
        "items": [
            {
                **case_payload(registry(request), item),
                "texts": candidate_texts.view(texts.get(item.id), (item.target, "", ()), languages),
            }
            for item in found
        ],
        "next": following,
    }


def _languages(request: Request, project_id: str) -> tuple[str, ...]:
    """The project's knowledge languages, its base first: those its proposals' words are
    prepared in (candidate_texts)."""
    return knowledge_languages(request.app.state.projects, project_id)


def expanded_candidate(
    registry: ExpansionRegistry,
    candidate: Candidate,
    snapshot: KnowledgeSnapshot | None = None,
    languages: tuple[str, ...] = (),
    *,
    case: ReviewCase | None = None,
) -> dict[str, Any]:
    result = candidate.model_dump()
    case = case or registry.review(candidate.project_id, candidate.case_id)
    result["case_revision"] = case.revision
    value = json.loads(registry.artifacts.get_json(candidate.payload_key))
    nested = value.get("term", value.get("relation", value.get("definition")))
    result["value"] = nested if isinstance(nested, dict) else value
    # Its words in the project's other languages, prepared when it was registered: read
    # as they are kept, none asked here (candidate_texts).
    held = candidate_texts.read(registry.records, candidate.project_id, [candidate.id])
    result["texts"] = candidate_texts.view(
        held.get(candidate.id), candidate_texts.words_of(value), languages
    )
    result["requires"] = []
    if snapshot is not None:
        issues = candidate_issues(registry, candidate, snapshot, value)
        if superseded_case(registry, case):
            issues.append({"code": "superseded", "reference": case.id})
        result["applicability"] = {"applicable": not issues, "issues": issues}
    if snapshot is not None and value.get("kind") == "relation_type.add":
        known = {concept.name for concept in snapshot.concepts}
        for name in dict.fromkeys((value["relation"]["domain"], value["relation"]["range"])):
            if name in known:
                continue
            found = registry.records.get(
                candidate.project_id,
                "TARGET#" + fingerprint(["concept", name, candidate.scope]),
            )
            if found is None and candidate.scope:
                found = registry.records.get(
                    candidate.project_id,
                    "TARGET#" + fingerprint(["concept", name, {}]),
                )
            result["requires"].append(
                {"target": name, "case_id": found.data["id"] if found else ""}
            )
    return result


@router.get("/cases/{case_id}")
def detail(
    project_id: str,
    case_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    after: str = "",
    limit: int = Query(50, ge=1, le=100),
    revision: int | None = None,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    reconcile_reviews(request, project_id)
    service = registry(request)
    case = service.review(project_id, case_id)
    from knoria_api.knowledge_evidence import service as evidence_service

    case = ExpansionEvidence(service, evidence_service(request)).view(project_id, case)
    if revision is not None and case.revision != revision:
        raise HTTPException(409, "검토 목록을 읽는 동안 대안이 바뀌었습니다.")
    candidates, following = service.candidates(project_id, case_id, after, limit)
    snapshot = current(request, project_id)
    from application.knowledge.expansion_basis import canonical_snapshot
    from application.knowledge.registration_review import candidate_view, case_view

    normalized = canonical_snapshot(snapshot, request.app.state.identifiers)
    case = case_view(service, project_id, case, normalized)
    candidates = [candidate_view(service, project_id, c, normalized) for c in candidates]
    if service.review(project_id, case_id).revision != case.revision:
        raise HTTPException(409, "검토 목록을 읽는 동안 대안이 바뀌었습니다.")
    languages = _languages(request, project_id)
    held = candidate_texts.read(service.records, project_id, [case.id])
    return {
        "case": {
            **case_payload(service, case),
            "texts": candidate_texts.view(held.get(case.id), (case.target, "", ()), languages),
        },
        "decision": (
            request.app.state.expansion_decisions.decision(
                project_id, case.current_decision
            ).model_dump()
            if case.current_decision
            else None
        ),
        "candidates": [
            expanded_candidate(service, item, normalized, languages, case=case)
            for item in candidates
        ],
        "next": following,
    }


@router.get("/candidates/{candidate_id}/sources")
def sources(
    project_id: str,
    candidate_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    after: str = "",
    limit: int = Query(50, ge=1, le=100),
    revision: int | None = None,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    service = registry(request)
    supports, following = service.supports(project_id, candidate_id, after, limit, revision)
    from knoria_api.knowledge_evidence import service as evidence_service

    evidence = evidence_service(request)
    items = []
    for support in supports:
        item = support.model_dump()
        item["references"] = json.loads(service.artifacts.get_json(support.references_key))
        item["availability"] = (
            [source.model_dump() for source in evidence.sources(project_id, item["references"])]
            if support.source_kind == "document"
            else []
        )
        items.append(item)
    return {"items": items, "next": following}


@router.get("/cases/{case_id}/history")
def history(
    project_id: str,
    case_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    after: str = "",
    limit: int = Query(30, ge=1, le=100),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    service = registry(request)
    service.review(project_id, case_id)
    rows, following = service.records.page(project_id, f"CASE_DECISION#{case_id}#", limit, after)
    return {
        "items": [
            request.app.state.expansion_decisions.decision(project_id, row.data["id"]).model_dump()
            for row in rows
        ],
        "next": following,
    }


class Prepare(BaseModel):
    revision: int = Field(ge=1)
    selected: list[ReviewedCandidate] = Field(default_factory=list, max_length=10)
    action: Literal["adopt", "reject", "separate", "defer", "reopen"]
    reason: str = Field(min_length=1, max_length=4000)
    operation_id: str = Field(min_length=1, max_length=100)
    rejection_scope: Literal["project"] | None = None


@router.post("/cases/{case_id}/decisions")
def prepare(
    project_id: str,
    case_id: str,
    body: Prepare,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> DecisionRecord:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    decisions: ExpansionDecisions = request.app.state.expansion_decisions
    decision = decisions.prepare(
        project_id,
        case_id,
        body.revision,
        body.selected,
        body.action,
        body.reason,
        principal.sub,
        body.operation_id,
        current(request, project_id),
        request.app.state.knowledge.source_revision(project_id),
        rejection_scope=body.rejection_scope,
    )
    if body.action == "reject" and body.rejection_scope is None:
        from application.knowledge.registration_review import inspect_case

        info = inspect_case(
            registry(request), project_id, registry(request).review(project_id, case_id)
        )
        for document_id in info["blocked_sources"]:
            document = request.app.state.documents.get(project_id, document_id)
            if document is not None:
                request.app.state.source_knowledge.block(document, case_id, info["reason"])
        if info["blocked_sources"]:
            request.app.state.documents_gone(project_id)
    return decision


def _decided(
    request: Request, project_id: str, decision_id: str
) -> tuple[KnowledgeSnapshot, KnowledgeSnapshot, list[Any], int]:
    """The active knowledge, the knowledge the decision's changes make of it, the changes,
    and the sources' revision they were read on."""
    snapshot = current(request, project_id)
    source_revision = request.app.state.knowledge.source_revision(project_id)
    decisions = request.app.state.expansion_decisions
    decisions.check_basis(project_id, decisions.decision(project_id, decision_id), snapshot)
    sets = request.app.state.expansion_decisions.changes(project_id, decision_id)
    changes = [change for item in sets for change in item.changes]
    after = apply_changes(snapshot, changes)
    from application.knowledge.knowledge_store import prepare_snapshot
    from knoria_api.knowledge_changes import checked_sources
    from knoria_api.knowledge_evidence import service as evidence_service

    checked_sources(evidence_service(request), sets)
    after = prepare_snapshot(after, snapshot)
    validate_selected(changes, after)
    return snapshot, after, changes, source_revision


@router.get("/decisions/{decision_id}/impact")
def impact(
    project_id: str,
    decision_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    snapshot, _, changes, source_revision = _decided(request, project_id, decision_id)
    return {
        "base_version": snapshot.version,
        "impact_token": impact_token(
            project_id, snapshot.version, changes, source_revision=source_revision
        ),
        "summary": f"선택한 정의와 전제 {len(changes)}개를 검증했습니다.",
        "changes": [change.model_dump() for change in changes],
    }


class Apply(EvaluationReceipt):
    base_version: int
    impact_token: str


@router.post("/decisions/{decision_id}/apply")
def apply(
    project_id: str,
    decision_id: str,
    body: Apply,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> DecisionRecord:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    decision: DecisionRecord = request.app.state.expansion_decisions.decision(
        project_id, decision_id
    )
    if decision.state == "applied":
        return decision
    recovered = published_version(request.app.state.knowledge, project_id, set(decision.changesets))
    if recovered is not None:
        request.app.state.published(project_id, recovered)

        def already_published(*args: Any) -> Any:
            raise HTTPException(409, "발행 이력이 바뀌었습니다.")

        return publish_decision(
            request.app.state.expansion_decisions,
            project_id,
            decision_id,
            request.app.state.knowledge,
            request.app.state.knowledge_changes,
            already_published,
        )
    before, after, changes, source_revision = _decided(request, project_id, decision_id)
    expected = impact_token(project_id, before.version, changes, source_revision=source_revision)
    if (body.base_version, body.impact_token) != (before.version, expected):
        raise HTTPException(409, "검토한 영향이나 지식 버전이 바뀌었습니다.")
    checked_evaluation(request, project_id, body.impact_token, body)
    # As a candidate is: never breaking or changing a held answer unless it is meant.
    if not body.acknowledge_unverified:
        runner = request.app.state.question_runner
        store = getattr(request.app.state, "evaluations", None)
        asked = asked_questions(
            request.app.state.questions,
            project_id,
            referenced_questions(store.cases(project_id) if store else []),
        )
        found = held_back(
            before, after, asked, lambda snapshot: runner.sql_runner(project_id, snapshot)
        )
        if found:
            raise coded(409, "knowledge.held_answers", held_message(found))
    from knoria_api.expansion_publish import publish

    return publish_decision(
        request.app.state.expansion_decisions,
        project_id,
        decision_id,
        request.app.state.knowledge,
        request.app.state.knowledge_changes,
        lambda sets, knowledge: publish(
            request,
            projects,
            principal.sub,
            project_id,
            sets,
            knowledge,
            body.base_version,
        ),
    )
