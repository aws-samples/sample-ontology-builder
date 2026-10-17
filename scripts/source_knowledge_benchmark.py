"""Measure source publication and reads on a fixed repeated-page fixture; no model/AWS calls."""

import argparse
import hashlib
import json
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from application.artifacts import InMemoryArtifactStore
from application.documents.collection_store import (
    Collection,
    CollectionImport,
    CollectionRepository,
    InMemoryCollectionRepository,
)
from application.documents.document_store import InMemoryDocumentFiles, InMemoryDocumentRepository
from application.documents.source_knowledge import SourceKnowledgeStore
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionRepository, InMemoryExpansionRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentRelation,
    DocumentSource,
    Evidence,
    Segment,
)


def measure(count: int) -> dict[str, Any]:
    records: ExpansionRepository = InMemoryExpansionRepository()
    documents = InMemoryDocumentRepository()
    collections: CollectionRepository = InMemoryCollectionRepository()
    store = SourceKnowledgeStore(
        records, InMemoryDocumentFiles(), documents, collections, InMemoryKnowledgeRepository()
    )
    intake = ExpansionIntake(ExpansionRegistry(records, InMemoryArtifactStore()))
    now = datetime.now(UTC)
    collections.put(
        Collection(
            id="site",
            project_id="benchmark",
            name="Repeated source",
            created_by="fixture",
            created_at=now,
            pending_import="crawl",
        ),
        None,
    )
    collections.put_import(
        CollectionImport(
            id="crawl",
            collection_id="site",
            project_id="benchmark",
            created_by="fixture",
            created_at=now,
            phase="analyzing",
            total=count,
        ),
        None,
    )
    text = "Product A supports Feature B."
    evidence = Evidence(segment=0, quote=text, start=0, end=len(text))
    elapsed = []
    for index in range(count):
        document = Document(
            id=f"page-{index:05d}",
            project_id="benchmark",
            name=f"Page {index}",
            media_type="text/markdown",
            uploaded_by="fixture",
            uploaded_at=now,
            status="analyzed",
            analysis_version=1,
            content_version=1,
            segments=1,
            sha256=hashlib.sha256(text.encode()).hexdigest(),
            source=DocumentSource(
                collection_id="site",
                import_id="crawl",
                path=f"{index}.md",
                metadata={"product": "A", "version": "1.0"},
            ),
        )
        analysis = DocumentAnalysis(
            project_id=document.project_id,
            document_id=document.id,
            version=1,
            content_version=1,
            created_at=now,
            model="fixture",
            prompt_version="fixture",
            entities=[
                DocumentEntity(id="a", name="Product A", concept="product", mentions=[evidence]),
                DocumentEntity(id="b", name="Feature B", concept="feature", mentions=[evidence]),
            ],
            relations=[
                DocumentRelation(
                    id="r", subject="a", object="b", predicate="supports", evidence=evidence
                )
            ],
        )
        documents.put_new(document)
        started = time.perf_counter()
        store.publish(document, analysis, [Segment(index=0, kind="section", text=text)])
        elapsed.append((time.perf_counter() - started) * 1000)
        intake.document(document, analysis)
        if index == 0:
            first = store.page("benchmark")
            assert first["has_usable_knowledge"] and first["canonical_version"] is None
    before = records.get("benchmark", "SOURCE_GRAPH_META")
    store.publish(document, analysis, [Segment(index=0, kind="section", text=text)])
    intake.document(document, analysis)
    assert records.get("benchmark", "SOURCE_GRAPH_META") == before
    timings = []
    for _ in range(30):
        started = time.perf_counter()
        page = store.page("benchmark")
        timings.append((time.perf_counter() - started) * 1000)
    cases, _ = records.page("benchmark", "CASE#", limit=1)
    assert cases == []
    assert page["indexed"]["documents"] == count
    return {
        "fixture": "repeated-source-pages-v1",
        "documents": count,
        "storage": "in-memory",
        "platform": platform.platform(),
        "model_calls": 0,
        "required_approvals": 0,
        "review_cases": 0,
        "repeat_publication_new_nodes": 0,
        "original_families": 1,
        "indexed": page["indexed"],
        "first_valid_to_index_ms": elapsed[0],
        "page_bytes": len(json.dumps(page, ensure_ascii=False).encode()),
        "page_read_median_ms": statistics.median(timings),
        "page_read_p95_ms": sorted(timings)[28],
        "note": "Synthetic local warm reads. These are not production/cloud p95 or cohort targets.",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--documents", type=int, default=1000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.documents <= 10000:
        parser.error("Choose 1..10000 documents")
    result = measure(args.documents)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
