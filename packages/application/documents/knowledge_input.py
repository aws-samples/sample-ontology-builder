"""Freeze a document attempt's ontology input, including the absence of knowledge."""

import json

from application.artifacts import ArtifactStore
from application.documents.document_store import JsonFiles, document_prefix
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from core.documents.model import Document, DocumentKnowledgeBasis
from core.knowledge.model import KnowledgeSnapshot


def input_key(project: str, document: str, version: int) -> str:
    return f"{document_prefix(project, document)}/knowledge-input/v{version:04d}.json"


def save_input(files: JsonFiles, document: Document, version: int) -> None:
    """Keep the admission record beside immutable analyses, after the work files go."""
    if document.knowledge_basis is None:
        raise ValueError("문서 분석의 입력 지식 버전이 없습니다.")
    files.put_json(
        input_key(document.project_id, document.id, version),
        json.dumps(
            {
                "format_version": 1,
                "project_id": document.project_id,
                "document_id": document.id,
                "analysis_version": version,
                "knowledge_version": document.knowledge_basis.version,
                "started_at": document.started_at.isoformat() if document.started_at else None,
            }
        ),
    )


def capture_basis(knowledge: KnowledgeRepository, project: str) -> DocumentKnowledgeBasis:
    number = knowledge.pointer(project)
    if number is not None:
        version = knowledge.get(project, number)
        if version is None or (version.project_id, version.version) != (project, number):
            raise ValueError(f"문서 분석에 사용할 활성 지식 v{number}을 읽을 수 없습니다.")
    return DocumentKnowledgeBasis(version=number)


def input_snapshot(
    knowledge: KnowledgeRepository, artifacts: ArtifactStore, document: Document
) -> KnowledgeSnapshot | None:
    basis = document.knowledge_basis
    if basis is None:
        raise ValueError("문서 분석의 입력 지식 버전이 없습니다. 새 분석으로 다시 시작하세요.")
    if basis.version is None:
        return None
    version = knowledge.get(document.project_id, basis.version)
    if version is None or (version.project_id, version.version) != (
        document.project_id,
        basis.version,
    ):
        raise ValueError(f"문서 분석에 고정한 지식 v{basis.version}을 읽을 수 없습니다.")
    snapshot = load_snapshot(artifacts, version)
    if (snapshot.project_id, snapshot.version) != (document.project_id, basis.version):
        raise ValueError("문서 분석의 입력 지식 범위나 버전이 일치하지 않습니다.")
    return snapshot
