"""Candidates come from independently extracted definitions, never grader output."""

import hashlib
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, Request

from application.documents.document_store import load_analysis, original_key
from application.documents.proposal_review import change_for, document_source, review_key
from application.documents.source_knowledge import PREFIX, published, unit
from application.knowledge.evaluation_improvement_models import IndependentCandidate
from core.query.execution_trace import fingerprint
from knoria_api.documents import permitted_document


def document_identities(state: Any, document: Any) -> set[str]:
    identities = {"document:" + document.id}
    publication = published(document)
    hashes = {document.sha256, publication.sha256 if publication else ""}
    if not any(hashes):
        try:
            hashes.add(
                hashlib.sha256(
                    state.document_files.read(original_key(document), document.file_version)
                ).hexdigest()
            )
        except Exception as error:
            raise HTTPException(409, "원본 내용의 동일성을 확인할 수 없습니다.") from error
    identities.update("sha256:" + digest for digest in hashes if digest)
    if document.source:
        identities.add("unit:" + unit(document))
        identities.update("document:" + id for id in document.source.previous_document_ids)
    return identities


def require_independent(request: Request, project: str, document: Any) -> None:
    """Check source history and content, without passing any reference content to a model."""
    state = request.app.state
    origins = set()
    for case in state.evaluations.cases(project):
        if case.origin_document:
            origins.add(case.origin_document)
        before = case.revision
        while before > 1:
            history = state.evaluations.case_history(project, case.id, before)
            if not history:
                break
            origins.update(c.origin_document for c in history if c.origin_document)
            before = min(c.revision for c in history)
    identities = document_identities(state, document)
    for origin in sorted(origins):
        if "document:" + origin.removeprefix("document:") in identities or (
            remember_reference(state, project, origin) & identities
        ):
            raise HTTPException(
                422, "평가 기준으로 사용한 문서와 그 복사본은 독립 근거로 선택할 수 없습니다."
            )


def remember_reference(state: Any, project: str, origin: str, digest: str = "") -> set[str]:
    """Preserve source identity at registration, before later replacement or deletion."""
    if not origin:
        return set()
    store = state.evaluation_improvements
    key = "REFERENCE:" + fingerprint(origin)
    old = store.get(project, key)
    used = set(old[1]["identities"]) if old else set()
    if (
        origin.startswith("evaluation-import:")
        and any(identity.startswith("sha256:") for identity in used)
        and (not digest or "sha256:" + digest in used)
    ):
        return used
    used.add("document:" + origin.removeprefix("document:"))
    if digest:
        used.add("sha256:" + digest)
    source = state.documents.get(project, origin.removeprefix("document:"))
    if source is None:
        source = next(
            (
                d
                for d in state.documents.withdrawn_list(project)
                if d.id == origin.removeprefix("document:")
            ),
            None,
        )
    if source is not None:
        used.update(document_identities(state, source))
    elif origin.startswith("evaluation-import:"):
        session_id, _, file_id = origin.removeprefix("evaluation-import:").partition("/")
        session = state.evaluation_imports.get(project, session_id)
        file = next((f for f in session.files if f.id == file_id), None) if session else None
        if file and file.digest:
            used.add("sha256:" + file.digest)
    if not any(identity.startswith("sha256:") for identity in used):
        raise HTTPException(409, "평가 기준 원본의 동일성을 확인할 수 없습니다.")
    if old is None or used != set(old[1]["identities"]):
        store.put(project, key, {"identities": sorted(used)}, old[0] if old else None)
    return used


@dataclass
class SourceGuards:
    registry: dict[str, int] = field(default_factory=dict)
    documents: dict[str, str] = field(default_factory=dict)
    rejections: list[tuple[str, str]] = field(default_factory=list)


def source_guards(
    request: Request, project: str, user: str, values: list[IndependentCandidate]
) -> SourceGuards:
    state = request.app.state
    guards = SourceGuards()
    for value in values:
        document = state.documents.get(project, value.source_document)
        body = state.documents.publication_guard(project, value.source_document)
        if document is None or body is None:
            raise HTTPException(409, "독립 근거가 삭제되었습니다.")
        guards.documents[document.id] = body
        # Capture first, then validate. A concurrent withdrawal or publication must
        # not be blessed by a later read of its new revision.
        for key in (
            "SOURCE_BLOCK#" + document.id,
            "SOURCE_UNIT_BLOCK#" + unit(document),
            PREFIX + unit(document),
        ):
            row = state.source_knowledge.records.get(project, key)
            guards.registry[key] = row.revision if row else 0
        analysis = load_analysis(state.document_files, project, document.id, value.source_version)
        guards.rejections.append(
            (
                f"document:{document.id}",
                review_key(
                    project,
                    f"document:{document.id}",
                    value.changes,
                    document_source(document, analysis),
                    state.question_runner.snapshot(project),
                ),
            )
        )
        current_candidate(request, project, user, value)
    return guards


def candidates(
    request: Request, project: str, user: str, document_id: str, cursor: str = ""
) -> dict[str, Any]:
    state = request.app.state
    document = permitted_document(
        state.projects, project, user, state.document_reads, document_id, state.document_access
    )
    require_independent(request, project, document)
    publication = published(document)
    if publication is None or state.source_knowledge.blocked(document):
        raise HTTPException(409, "현재 사용할 수 있는 원문 분석이 필요합니다.")
    snapshot = state.question_runner.snapshot(project)
    graph = state.source_knowledge.page(project, cursor=cursor, document_id=document_id)
    analysis = load_analysis(
        state.document_files, project, document_id, publication.analysis_version
    )
    statements = {s.id: s for s in analysis.statements}
    classes = {c.name: c for c in analysis.class_proposals}
    review_source = document_source(document, analysis)
    source_digest = fingerprint([review_source, analysis.model_dump(mode="json")])
    found = []
    for node in graph["nodes"]:
        kind, value, relative = "", None, None
        if node["kind"] == "statement" and (statement := statements.get(node["origin_id"])):
            if statement.kind != "definition" or not statement.term.strip():
                continue
            kind, value = "term", {"term": node["label"], "meaning": node["description"]}
            relative = statement.shape.requester_relative if statement.shape else None
        elif node["kind"] == "concept" and (concept := classes.get(node["origin_id"])):
            kind, value = "concept", concept.model_dump(exclude={"evidence"})
        if value is None:
            continue
        evidence = state.source_knowledge.evidence(
            project, document_id, publication.analysis_version, node["page"], node["id"]
        )
        if not evidence["evidence"]:
            continue
        refs = [
            f"document:{document_id}#analysis-{publication.analysis_version}/segment-{e['segment']}"
            for e in evidence["evidence"]
        ]
        change, status = change_for(
            kind,
            value,
            snapshot,
            f"document:{document_id}",
            "source-document",
            analysis.created_at,
            refs,
        )
        if change is None or status != "new":
            continue
        key = review_key(project, f"document:{document_id}", [change], review_source, snapshot)
        if state.knowledge_changes.rejected(project, f"document:{document_id}", [key]):
            continue
        candidate = IndependentCandidate(
            id=fingerprint([document_id, node["id"], source_digest]),
            source_document=document_id,
            source_name=document.name,
            source_version=publication.analysis_version,
            source_digest=source_digest,
            changes=[change],
            title=node["label"][:160],
            node_id=node["id"],
            page=node["page"],
            evidence_refs=refs,
            requester_relative=relative,
        )
        found.append(candidate)
    return {"candidates": found, "next": graph.get("next")}


def current_candidate(
    request: Request, project: str, user: str, value: IndependentCandidate
) -> None:
    state = request.app.state
    document = permitted_document(
        state.projects,
        project,
        user,
        state.document_reads,
        value.source_document,
        state.document_access,
    )
    require_independent(request, project, document)
    publication = published(document)
    if publication is None or publication.analysis_version != value.source_version:
        raise HTTPException(409, "독립 근거의 버전이 바뀌었습니다.")
    analysis = load_analysis(
        state.document_files, project, document.id, publication.analysis_version
    )
    if (
        fingerprint([document_source(document, analysis), analysis.model_dump(mode="json")])
        != value.source_digest
    ):
        raise HTTPException(409, "독립 근거가 변경되었습니다.")
    evidence = state.source_knowledge.evidence(
        project, document.id, value.source_version, value.page, value.node_id
    )
    if not evidence["evidence"]:
        raise HTTPException(409, "원문 근거를 확인할 수 없습니다.")
    key = review_key(
        project,
        f"document:{document.id}",
        value.changes,
        document_source(document, analysis),
        state.question_runner.snapshot(project),
    )
    if state.knowledge_changes.rejected(project, f"document:{document.id}", [key]):
        raise HTTPException(409, "이 정의를 거절한 판단이 있습니다. 기존 검토에서 먼저 확인하세요.")
