"""Recommendations, explicit evaluation, bounded automation and portable semantic assets."""

import json
import time
from collections import OrderedDict
from datetime import UTC, datetime
from functools import partial
from threading import RLock
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, TypeAdapter

from adapters.models.expansion import compare_candidates
from application.documents.proposal_review import change_for, meaning
from application.knowledge.expansion_assets import (
    asset_digest,
    export_asset,
    instantiate,
    validate_asset,
)
from application.knowledge.expansion_automation import (
    eligible_support_attachment,
    reviewed_evaluation,
)
from application.knowledge.expansion_basis import canonical_snapshot, matches_current, review_basis
from application.knowledge.expansion_comparisons import compare_basis, pair_key, record_comparison
from application.knowledge.expansion_models import (
    AutomationPolicy,
    Candidate,
    DomainAsset,
    ReviewedCandidate,
    Suggestion,
)
from application.knowledge.expansion_publication import publish_decision
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_suggestions import (
    CandidateIndex,
    LabelledPair,
    evaluate,
)
from application.projects.access import Role, require_whole_data
from application.projects.repository import knowledge_languages
from core.knowledge.edit import Change
from core.knowledge.identifier_references import current_change
from core.knowledge.model import STORED
from knoria_api.auth import CurrentPrincipal
from knoria_api.expansion import (
    ReviewRoute,
    current,
    expanded_candidate,
    registry,
    require_review_mode,
)
from knoria_api.projects import Repository as ProjectRepo

_index_lock = RLock()
router = APIRouter(
    prefix="/projects/{project_id}/knowledge/review",
    tags=["knowledge review"],
    route_class=ReviewRoute,
)


def candidate_payload(service: ExpansionRegistry, candidate: Candidate) -> dict[str, Any]:
    return meaning(
        TypeAdapter(Change).validate_json(
            service.artifacts.get_json(candidate.payload_key),
            context=STORED,
        )
    )


def candidate_index(request: Request, project: str) -> CandidateIndex:
    service = registry(request)
    # Recommendations may lag ingestion briefly; publication validates live cases.
    # A project-wide write counter would serialize otherwise independent documents.
    generation = int(time.monotonic() // 5)
    cache_key = (project, generation)
    with _index_lock:
        indexes = cast(
            OrderedDict[tuple[str, int], CandidateIndex],
            getattr(request.app.state, "expansion_indexes", OrderedDict()),
        )
        request.app.state.expansion_indexes = indexes
        if cache_key in indexes:
            indexes.move_to_end(cache_key)
            return indexes[cache_key]
    candidates: list[Candidate] = []
    after = ""
    while True:
        rows, following = service.records.page(project, "CANDIDATE#", 100, after)
        candidates.extend(Candidate.model_validate(row.data) for row in rows)
        if following is None:
            break
        after = following
    index = CandidateIndex(
        candidates,
        lambda candidate: candidate.search_text or candidate.label,
    )
    with _index_lock:
        for prior in list(indexes):
            if prior[0] == project:
                indexes.pop(prior)
        indexes[cache_key] = index
        while len(indexes) > 4:
            indexes.popitem(last=False)
    return index


@router.get("/candidates/{candidate_id}/suggestions")
def suggestions(
    project_id: str,
    candidate_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    registry(request).candidate(project_id, candidate_id)
    service = registry(request)
    return {
        "items": [
            {
                **item.model_dump(),
                "other": expanded_candidate(
                    service,
                    service.candidate(project_id, item.other_candidate_id),
                    languages=knowledge_languages(request.app.state.projects, project_id),
                ),
                "comparison_basis": compare_basis(
                    service, project_id, candidate_id, item.other_candidate_id
                ),
                "judgment": (
                    known.data
                    if (
                        known := service.records.get(
                            project_id, pair_key(candidate_id, item.other_candidate_id)
                        )
                    )
                    else None
                ),
            }
            for item in candidate_index(request, project_id).suggest(candidate_id)
        ]
    }


class Compare(BaseModel):
    other_candidate_id: str


@router.post("/candidates/{candidate_id}/compare")
def compare(
    project_id: str,
    candidate_id: str,
    body: Compare,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    service = registry(request)
    left = service.candidate(project_id, candidate_id)
    right = service.candidate(project_id, body.other_candidate_id)
    runner = request.app.state.question_runner
    compared = compare_candidates(
        runner.model_client(),
        runner.model_id,
        left,
        right,
        candidate_payload(service, left),
        candidate_payload(service, right),
    )
    if service.candidate(project_id, left.id).semantic_revision != left.semantic_revision or (
        service.candidate(project_id, right.id).semantic_revision != right.semantic_revision
    ):
        raise HTTPException(409, "추천을 비교하는 동안 후보가 바뀌었습니다.")
    return compared.model_dump()


class PairLabel(BaseModel):
    left: str
    right: str
    expected: Literal["possible_same", "related", "different_scope", "conflict"]
    reason: str = Field(min_length=1)
    split: Literal["training", "validation"] = "validation"


class ComparisonDecision(BaseModel):
    other_candidate_id: str
    relation: Literal["possible_same", "related", "different_scope", "conflict", "separate"]
    basis: str
    reason: str = Field(min_length=1, max_length=4000)
    revision: int = Field(default=0, ge=0)


@router.post("/candidates/{candidate_id}/comparison-decisions")
def decide_comparison(
    project_id: str,
    candidate_id: str,
    body: ComparisonDecision,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return record_comparison(
        registry(request),
        project_id,
        candidate_id,
        body.other_candidate_id,
        body.relation,
        body.basis,
        body.reason,
        principal.sub,
        body.revision,
    )


class EvaluationInput(BaseModel):
    labels: list[PairLabel] = Field(min_length=1, max_length=1000)
    title: str = Field(min_length=1, max_length=200)
    synthetic: bool = True
    semantic: bool = False


@router.get("/tools-context")
def tools_context(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    after: str = "",
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    service = registry(request)
    snapshot = current(request, project_id)
    rows, following = service.records.page(project_id, "COMPARISON#", 100, after)
    labels = [
        {
            "left": row.data["left"],
            "right": row.data["right"],
            "expected": row.data["relation"],
            "reason": row.data["reason"],
        }
        for row in rows
        if "#HISTORY#" not in row.key
        and row.data["relation"] != "separate"
        and compare_basis(service, project_id, row.data["left"], row.data["right"])
        == row.data["basis"]
    ]
    return {
        "definitions": {
            "concepts": [{"name": item.name, "label": item.label} for item in snapshot.concepts],
            "relations": [
                {"name": item.name, "label": item.label} for item in snapshot.relation_types
            ],
            "terms": [{"name": item.term, "label": item.term} for item in snapshot.terms],
        },
        "labels": labels,
        "next": following,
    }


@router.post("/recommendation-evaluations")
def evaluate_recommendations(
    project_id: str,
    body: EvaluationInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    index = candidate_index(request, project_id)
    if any(
        label.left not in index.items or label.right not in index.items for label in body.labels
    ):
        raise HTTPException(422, "평가할 후보를 현재 프로젝트에서 찾을 수 없습니다.")
    service = registry(request)
    runner = request.app.state.question_runner

    def judged(left: Candidate, right: Candidate) -> Suggestion:
        return compare_candidates(
            runner.model_client(),
            runner.model_id,
            left,
            right,
            candidate_payload(service, left),
            candidate_payload(service, right),
        )

    if body.semantic and len(body.labels) > 3:
        raise HTTPException(422, "모델 비교는 한 번에 세 쌍까지 실행하세요.")
    report = evaluate(
        index,
        [LabelledPair(**label.model_dump()) for label in body.labels],
        judge=judged if body.semantic else None,
    )
    report.update(
        {
            "project_id": project_id,
            "reviewed_by": principal.sub,
            "title": body.title,
            "synthetic": body.synthetic,
            "semantic_model": runner.model_id if body.semantic else "",
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    key = registry(request).artifact(project_id, report)
    return {"key": key, "report": report}


class PolicyInput(BaseModel):
    enabled: bool
    kinds: list[str] = Field(default_factory=list, max_length=20)
    scopes: list[dict[str, str]] = Field(default_factory=list, max_length=50)
    max_cases: int = Field(default=10, ge=1, le=100)
    evaluation_key: str = ""
    revision: int = 0


@router.get("/automation")
def automation_policy(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    row = registry(request).records.get(project_id, "AUTOMATION")
    return {"policy": row.data if row else None, "revision": row.revision if row else 0}


@router.put("/automation")
def set_automation(
    project_id: str,
    body: PolicyInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    service = registry(request)
    if body.enabled:
        prefix = f"projects/{project_id}/expansion/content/"
        if not body.evaluation_key.startswith(prefix) or not body.kinds or not body.scopes:
            raise HTTPException(422, "검토한 평가와 자동화 범위를 지정하세요.")
        report = json.loads(service.artifacts.get_json(body.evaluation_key))
        if not reviewed_evaluation(project_id, report):
            raise HTTPException(422, "평가 기준을 충족하지 못했습니다.")
    policy = AutomationPolicy(
        project_id=project_id,
        enabled=body.enabled,
        kinds=body.kinds,
        scopes=body.scopes,
        max_cases=body.max_cases,
        evaluation_key=body.evaluation_key,
        updated_by=principal.sub,
        updated_at=datetime.now(UTC),
        revision=body.revision + 1,
    )
    service.records.transact(
        project_id,
        {"AUTOMATION": body.revision or None},
        {"AUTOMATION": policy.model_dump(mode="json")},
    )
    return policy.model_dump()


class RunAutomation(BaseModel):
    dry_run: bool = True


@router.post("/automation/run")
def run_automation(
    project_id: str,
    body: RunAutomation,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    service = registry(request)
    stored = service.records.get(project_id, "AUTOMATION")
    if stored is None:
        return {"items": [], "applied": 0}
    policy = AutomationPolicy.model_validate(stored.data)
    if not policy.enabled:
        return {"items": [], "applied": 0}
    if not body.dry_run:
        require_review_mode(request)
    report = json.loads(service.artifacts.get_json(policy.evaluation_key))
    decisions = request.app.state.expansion_decisions
    from knoria_api.expansion_publish import publish
    from knoria_api.knowledge_evidence import service as evidence_service

    evidence_review = evidence_service(request)
    found: list[dict[str, Any]] = []
    applied = 0
    after = ""
    snapshot = current(request, project_id)
    while len(found) < policy.max_cases:
        rows, following = service.records.page(project_id, "CANDIDATE#", 50, after)
        for row in rows:
            candidate = Candidate.model_validate(row.data)
            case = service.review(project_id, candidate.case_id)
            if case.state == "prepared":
                continue
            alternatives, more = service.candidates(project_id, case.id, limit=100)
            if more or any(
                other.id != candidate.id and other.status not in {"rejected", "separate"}
                for other in alternatives
            ):
                continue
            if candidate.decision_id:
                previous = decisions.decision(project_id, candidate.decision_id)
                consumed = next(
                    (
                        choice.support_revision
                        for choice in previous.selected
                        if choice.id == candidate.id
                    ),
                    0,
                )
                if candidate.support_revision <= consumed:
                    continue
            change = current_change(
                snapshot,
                TypeAdapter(Change).validate_json(
                    service.artifacts.get_json(candidate.payload_key),
                    context=STORED,
                ),
            )
            eligible, reason = eligible_support_attachment(
                policy, candidate, change, snapshot, report
            )
            if not eligible:
                continue
            references, _ = decisions._references(project_id, candidate, candidate.support_revision)
            if not references or any(
                source.state != "available"
                for source in evidence_review.sources(project_id, references)
            ):
                continue
            item = {"candidate_id": candidate.id, "reason": reason, "applied": False}
            if not body.dry_run:
                decision = decisions.prepare(
                    project_id,
                    case.id,
                    case.revision,
                    [
                        ReviewedCandidate(
                            id=candidate.id,
                            semantic_revision=candidate.semantic_revision,
                            support_revision=candidate.support_revision,
                            case_revision=case.revision,
                        )
                    ],
                    "adopt",
                    reason,
                    principal.sub,
                    f"auto-{candidate.id}-{candidate.support_revision}-{policy.revision}",
                    snapshot,
                    request.app.state.knowledge.source_revision(project_id),
                    support_only=True,
                )
                publish_decision(
                    decisions,
                    project_id,
                    decision.id,
                    request.app.state.knowledge,
                    request.app.state.knowledge_changes,
                    partial(
                        publish,
                        request,
                        projects,
                        principal.sub,
                        project_id,
                        base_version=snapshot.version,
                    ),
                )
                applied += 1
                item["applied"] = True
                snapshot = current(request, project_id)
            found.append(item)
            if len(found) >= policy.max_cases:
                break
        if following is None:
            break
        after = following
    return {"items": found, "applied": applied, "dry_run": body.dry_run}


class AssetExport(BaseModel):
    title: str
    description: str = ""
    selected: dict[str, list[str]]
    asset_id: str | None = None
    expected_version: int = 0
    dependencies: list[dict[str, str]] = Field(default_factory=list, max_length=20)


@router.post("/assets/export")
def export(
    project_id: str,
    body: AssetExport,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    asset = export_asset(current(request, project_id), body.title, body.description, body.selected)
    service = registry(request)
    head_key = f"ASSET_HEAD#{body.asset_id or asset.id}"
    head = service.records.get(project_id, head_key)
    if (head.data["version"] if head else 0) != body.expected_version:
        raise HTTPException(409, "에셋 버전이 바뀌었습니다.")
    asset = asset.model_copy(
        update={
            "id": body.asset_id or asset.id,
            "version": body.expected_version + 1,
            "dependencies": body.dependencies,
        }
    )
    asset = asset.model_copy(update={"digest": asset_digest(asset)})
    validate_asset(asset)
    check_dependencies(service, project_id, asset)
    key = service.artifact(project_id, asset.model_dump(mode="json"))
    version_key = f"ASSET#{asset.id}#{asset.version:08d}"
    service.records.transact(
        project_id,
        {head_key: head.revision if head else None, version_key: None},
        {
            head_key: {"version": asset.version, "key": key},
            version_key: {"digest": asset.digest, "key": key},
        },
    )
    return {"asset": asset.model_dump(), "key": key}


@router.post("/assets/import")
def import_asset(
    project_id: str,
    asset: DomainAsset,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    start: int | None = Query(default=None, ge=0),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return import_definitions(project_id, asset, {}, request, start)


def check_dependencies(service: ExpansionRegistry, project: str, asset: DomainAsset) -> None:
    for dependency in asset.dependencies:
        known = service.records.get(
            project, f"ASSET#{dependency['id']}#{int(dependency['version']):08d}"
        )
        if known is None or known.data["digest"] != dependency["digest"]:
            raise ValueError("Import the exact dependency version before using this asset")


def import_definitions(
    project_id: str,
    asset: DomainAsset,
    bindings: dict[str, str],
    request: Request,
    start: int | None = None,
) -> dict[str, Any]:
    definitions = instantiate(asset, bindings)
    if start is None and len(definitions) > 20:
        raise ValueError(
            "Use the paged import (start=0) for an asset with more than twenty definitions"
        )
    begin = start or 0
    if begin > len(definitions):
        raise ValueError("Asset import cursor is outside its definitions")
    end = min(begin + 20, len(definitions))
    service = registry(request)
    check_dependencies(service, project_id, asset)
    # Validate every definition before recording the import or any observation.
    prepared = []
    for value in definitions:
        change, _ = change_for(
            value["kind"],
            {key: item for key, item in value.items() if key != "kind"},
            None,
            f"asset:{asset.id}:{asset.version}",
            f"asset:{asset.id}",
            asset.created_at,
            [],
        )
        if change is None:
            raise ValueError("Asset definition cannot be converted into a reviewable change")
        if value["kind"] == "term":
            from core.knowledge.edit import TermAdd
            from core.knowledge.model import TermKnowledge

            change = TermAdd(
                term=TermKnowledge.model_validate(
                    {
                        **{key: item for key, item in value.items() if key != "kind"},
                        "source": f"asset:{asset.id}:{asset.version}",
                        "added_by": f"asset:{asset.id}",
                        "added_at": asset.created_at,
                    }
                )
            )
        prepared.append(change)
    version_key = f"ASSET#{asset.id}#{asset.version:08d}"
    known = service.records.get(project_id, version_key)
    if known and known.data["digest"] != asset.digest:
        raise HTTPException(409, "같은 에셋 버전에 다른 내용이 있습니다.")
    if known is None:
        key = service.artifact(project_id, asset.model_dump(mode="json"))
        service.records.transact(
            project_id,
            {version_key: None},
            {
                version_key: {"digest": asset.digest, "key": key},
            },
        )
    snapshot = current(request, project_id)
    candidates = []
    basis_snapshot = canonical_snapshot(snapshot, request.app.state.identifiers)
    from core.knowledge.proposal_identity import fingerprint

    for index in range(begin, end):
        value, change = definitions[index], prepared[index]
        candidate = service.observe(
            project_id,
            change,
            source_kind="asset",
            source_id=asset.id,
            content_version=str(asset.version),
            locator=f"definition:{index}",
            extractor="asset-1",
            run_id=fingerprint([asset.digest, bindings]),
            knowledge_version=0,
            original=value,
            review_basis=review_basis(change, basis_snapshot),
        )
        if not candidate.decision_id and matches_current(change, basis_snapshot):
            candidate = service.known(
                project_id,
                candidate.id,
                snapshot.version,
                review_basis(change, basis_snapshot),
                request.app.state.knowledge.source_revision(project_id),
            )
        candidates.append(candidate.id)
    return {
        "candidate_ids": candidates,
        "digest": asset.digest,
        "expectations": asset.expectations,
        "bindings": bindings,
        "base_version": snapshot.version,
        "next": end if end < len(definitions) else None,
    }


class AssetImport(BaseModel):
    asset: DomainAsset
    bindings: dict[str, str] = Field(default_factory=dict)


class ReconcileInput(BaseModel):
    after: str = Field(default="", max_length=200)
    document_ids: list[str] = Field(default_factory=list, max_length=10)


@router.post("/reconcile")
def reconcile_known(
    project_id: str,
    body: ReconcileInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    service = registry(request)
    if body.document_ids:
        from application.documents.document_store import load_analysis

        intake = request.app.state.expansion_intake
        if intake is None:
            raise HTTPException(409, "관찰 등록 모드를 켠 뒤 문서 등록을 재시도하세요.")
        for id in dict.fromkeys(body.document_ids):
            document = request.app.state.documents.get(project_id, id)
            if (
                document is None
                or document.status != "analyzed"
                or document.analysis_version is None
            ):
                raise HTTPException(409, "분석이 완료된 문서만 다시 등록할 수 있습니다.")
            analysis = load_analysis(
                request.app.state.document_files, project_id, id, document.analysis_version
            )
            intake.document(document, analysis)
    snapshot = canonical_snapshot(current(request, project_id), request.app.state.identifiers)
    revision = request.app.state.knowledge.source_revision(project_id)
    rows, following = service.records.page(project_id, "CANDIDATE#", 20, body.after)
    matched = 0
    for row in rows:
        candidate = Candidate.model_validate(row.data)
        if candidate.decision_id or candidate.status != "open":
            continue
        change: Change = TypeAdapter(Change).validate_json(
            service.artifacts.get_json(candidate.payload_key),
            context=STORED,
        )
        if matches_current(change, snapshot):
            service.known(
                project_id, candidate.id, snapshot.version, review_basis(change, snapshot), revision
            )
            matched += 1
    return {"matched": matched, "next": following}


@router.post("/assets/instantiate")
def instantiate_asset(
    project_id: str,
    body: AssetImport,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    start: int | None = Query(default=None, ge=0),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return import_definitions(project_id, body.asset, body.bindings, request, start)
