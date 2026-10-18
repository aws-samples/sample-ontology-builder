"""Exercise new graph records through a prior release's actual source/answer readers."""

import json
from datetime import datetime

from application.artifacts import ArtifactStore


def write(table: str, bucket: str, at: datetime, artifacts: ArtifactStore) -> dict[str, str]:
    from adapters.persistence.agent_store import DynamoTurnRepository
    from adapters.persistence.document_collections import DynamoCollectionRepository
    from adapters.persistence.document_store import DynamoDocumentRepository
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.project_graph import DynamoGraphRepository
    from adapters.persistence.question_store import (
        DynamoConversationRepository,
        DynamoQuestionRepository,
    )
    from application.documents.document_store import save_analysis, save_segment
    from application.documents.source_knowledge import SourceKnowledgeStore
    from application.knowledge.project_graph_store import Guard
    from application.questions.agent_models import AgentTurn
    from application.questions.question_store import AnsweredScope, Conversation
    from core.documents.model import ClassProposal, Document, DocumentAnalysis, Evidence, Segment
    from core.project_graph.projection import source_projection
    from core.query.firewall import DataScope

    project, document_id, question_id = "project-graph-rollback", "graph-original", "graph-answer"
    text = "Registration requires consent."
    evidence = Evidence(segment=0, start=0, end=len(text), quote=text)
    document = Document(
        id=document_id,
        project_id=project,
        name="Guide",
        media_type="text/plain",
        uploaded_by="graph-owner",
        uploaded_at=at,
        status="analyzed",
        analysis_version=1,
        content_version=1,
        segments=1,
    )
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=document_id,
        version=1,
        content_version=1,
        created_at=at,
        model="fixture",
        prompt_version="fixture",
        class_proposals=[
            ClassProposal(name="registration", label="Registration", evidence=[evidence])
        ],
    )
    documents = DynamoDocumentRepository(table)
    documents.put_new(document)
    save_analysis(artifacts, analysis)
    segments = [Segment(index=0, kind="section", text=text)]
    save_segment(artifacts, project, document_id, segments[0], 1)
    records = DynamoExpansionRepository(table)
    source_store = SourceKnowledgeStore(
        records,
        artifacts,
        documents,
        DynamoCollectionRepository(table),
        DynamoKnowledgeRepository(table),
    )
    source_store.publish(document, analysis, segments)
    projection = source_projection(document, analysis, segments)
    key = f"projects/{project}/project-graph/fragments/{projection.input_fingerprint}.json"
    artifacts.put_json(key, projection.model_dump_json())
    graph = DynamoGraphRepository(table)
    ticket = graph.claim(
        project,
        "source-unit",
        projection.input_fingerprint,
        "fixture",
        (
            Guard(
                f"PROJECT#{project}",
                f"DOCUMENT#{document_id}",
                "document",
                document.model_dump_json(exclude={"extracted"}),
            ),
        ),
    )
    graph.publish(ticket, key)
    access_key = "DOCUMENT_ACCESS#document:" + document_id
    records.transact(
        project,
        {access_key: None},
        {
            access_key: {
                "readers": [],
                "reason": "Grant revoked",
                "decided_by": "graph-owner",
                "mode": "additional_readers",
            }
        },
    )
    turn = AgentTurn(
        id=question_id,
        project_id=project,
        user="graph-reader",
        request_id="graph-rollback-request",
        conversation_id="graph-history",
        question="What is required?",
        model_id="fixture",
        created_at=at,
        deadline=at,
        scope=AnsweredScope(),
        source_scope=AnsweredScope.of(DataScope(tables=frozenset())),
        source_revisions={document_id: {"analysis_version": 1}},
        status="completed",
        text="**자료 기준**\nRegistration requires consent.",
        answer_sections=[{"text": text, "kinds": ["source"], "references": [{"id": document_id}]}],
    )
    DynamoTurnRepository(table).create(turn)
    DynamoConversationRepository(table).put(
        Conversation(
            id=turn.conversation_id,
            project_id=project,
            title="Source question",
            created_by=turn.user,
            created_at=at,
            updated_at=at,
        )
    )
    DynamoQuestionRepository(table, artifacts).put(turn.display())
    return {"project": project, "document": document_id, "question": question_id, "artifact": key}


def read(table: str, artifacts: ArtifactStore, fixture: dict[str, str]) -> str:
    from adapters.persistence.document_collections import DynamoCollectionRepository
    from adapters.persistence.document_store import DynamoDocumentRepository
    from adapters.persistence.expansion_store import DynamoExpansionReader
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.question_store import DynamoQuestionRepository
    from application.documents.document_store import load_analysis, load_segment
    from application.documents.source_knowledge import SourceKnowledgeStore
    from application.questions.answer_scope import within_scope
    from core.query.firewall import DataScope

    project, document = fixture["project"], fixture["document"]
    documents = DynamoDocumentRepository(table)
    saved = documents.get(project, document)
    assert saved is not None and saved.analysis_version == 1
    assert load_segment(artifacts, project, document, 0, 1).text == "Registration requires consent."
    assert load_analysis(artifacts, project, document, 1).class_proposals[0].name == "registration"
    old_graph = SourceKnowledgeStore(
        DynamoExpansionReader(table),
        artifacts,
        documents,
        DynamoCollectionRepository(table),
        DynamoKnowledgeRepository(table),
    ).page(project)
    assert old_graph["nodes"], "new projection records broke the legacy source graph"
    protected = DynamoQuestionRepository(table, artifacts).get(project, fixture["question"])
    assert protected is not None
    assert within_scope(protected, DataScope(tables=frozenset()), lambda _: None).withheld
    stored = json.loads(artifacts.get_json(fixture["artifact"]))
    assert stored["nodes"] and all(n["classification_version"] for n in stored["nodes"])
    return (
        "original source graph reads; new typed projection ignored safely; "
        "revoked grant answer withheld"
    )
