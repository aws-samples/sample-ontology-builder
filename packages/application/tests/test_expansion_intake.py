from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence


def test_document_replay_keeps_one_candidate_and_all_statement_sources():
    now = datetime(2026, 10, 1, tzinfo=UTC)
    document = Document(
        id="doc",
        project_id="project",
        name="Definitions",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=now,
        status="analyzed",
        analysis_version=1,
    )
    analysis = DocumentAnalysis(
        project_id="project",
        document_id="doc",
        version=1,
        created_at=now,
        model="synthetic",
        prompt_version="1",
        knowledge_version=7,
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind="definition",
                term="Customer",
                text="Account holder",
                evidence=Evidence(segment=i, quote="Account holder", start=0, end=14),
            )
            for i in range(300)
        ],
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    intake = ExpansionIntake(registry)
    first = intake.document(document, analysis)
    assert len(first) == 1
    assert intake.document(document, analysis) == first
    candidate = registry.candidate("project", first[0])
    assert candidate.supports == 300
    assert candidate.semantic_revision == 1
    cases, _ = registry.cases("project")
    assert len(cases) == 1
    supports, cursor = registry.supports("project", first[0], limit=100, at=150)
    rest, end = registry.supports("project", first[0], cursor, limit=100, at=150)
    assert len(supports) + len(rest) == 150 and end is None
