"""Candidates come from independently extracted definitions, never grader output."""

from typing import Any

from fastapi import HTTPException, Request

from application.documents.document_store import load_analysis
from application.documents.proposal_review import change_for, document_source, review_key
from application.documents.source_knowledge import published
from application.knowledge.evaluation_improvement_models import IndependentCandidate
from core.query.execution_trace import fingerprint
from knoria_api.documents import permitted_document


def candidates(
    request: Request, project: str, user: str, document_id: str, cursor: str = ""
) -> dict[str, Any]:
    state = request.app.state
    # A reference input file is not independent evidence, even if someone also adds
    # it to the document library. Do not ask a model to decide this boundary.
    if any(c.origin_document == document_id for c in state.evaluations.cases(project)):
        raise HTTPException(422, "평가 기준으로 사용한 문서는 독립 근거로 선택할 수 없습니다.")
    document = permitted_document(
        state.projects, project, user, state.document_reads, document_id, state.document_access
    )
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
        kind, value = "", None
        if node["kind"] == "statement" and (statement := statements.get(node["origin_id"])):
            if statement.kind != "definition" or not statement.term.strip():
                continue
            kind, value = "term", {"term": node["label"], "meaning": node["description"]}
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
