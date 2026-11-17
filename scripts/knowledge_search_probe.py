"""What the knowledge search adds to a project's questions, on the deployed index: for each
question, the items its approved names seed (exact), those the search finds (words and
meaning, Nova), and the tables the linking starts from without and with them (BM25's, no
model pick: the model's pick is the same either way). Read-only: it searches, embeds the
questions (Nova, approved for questions 2026-11-16) and writes a local report.

    uv run python scripts/knowledge_search_probe.py <project_id> <questions.json> <out.json>

questions.json: a list of {"No": ..., "질문": ...} (the evaluation's gold) or of strings.
The report names the project's items: keep it under docs/local.
"""

import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))


def main(argv: list[str]) -> None:
    project, questions_path, out = argv
    from knoria_ops import deployed_settings

    from adapters.models.document_embeddings import DocumentEmbeddings
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.search_backends import backend, search_index
    from application.knowledge.knowledge_search import KnowledgeSearch
    from application.knowledge.knowledge_store import load_snapshot
    from application.search.search_index import SearchIndex
    from core.query.linking import MOST, index_for
    from core.query.prompt_knowledge import needed_tables
    from core.query.seeds import named

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = DynamoKnowledgeRepository(settings.table_name).active(project)
    if active is None:
        sys.exit("no active knowledge")
    snapshot = load_snapshot(artifacts, active)
    search = KnowledgeSearch(
        artifacts,
        search_index(settings, search=True) or SearchIndex(),
        DocumentEmbeddings(
            settings.document_embedding_model, settings.document_embedding_region, interactive=True
        ),
        settings.document_embedding_model,
        backend=backend(settings),
    )
    indexed = search.indexed_version(project)
    raw = json.loads(Path(questions_path).read_text())
    asked = [
        (str(q.get("No", i)), q["질문"]) if isinstance(q, dict) else (str(i), q)
        for i, q in enumerate(raw, 1)
    ]
    bm25 = index_for(snapshot)
    rows: list[dict[str, Any]] = []
    for number, question in asked:
        exact = named(snapshot, question)
        began = time.perf_counter()
        found = search.find(snapshot, question)
        search_ms = round((time.perf_counter() - began) * 1000)
        ranked = [i for i, _ in bm25.rank(question)][:MOST]
        before = needed_tables(snapshot, [*exact.table_ids(snapshot), *ranked], question)
        after = needed_tables(
            snapshot,
            [*exact.table_ids(snapshot), *found.tables, *ranked],
            question,
        )
        rows.append(
            {
                "no": number,
                "question": question,
                "search_ms": search_ms,
                "exact": {
                    "metrics": sorted(exact.metrics),
                    "terms": sorted(exact.terms),
                    "concepts": sorted(exact.concepts),
                },
                "found": {
                    "metrics": sorted(found.metrics),
                    "terms": sorted(found.terms),
                    "concepts": sorted(found.concepts),
                    "tables": sorted(found.tables),
                    "columns": sorted(found.columns),
                },
                "reasons": list(found.reasons),
                "tables_before": sorted(before),
                "tables_added": sorted(after - before),
            }
        )
        print(number, f"{search_ms}ms", "+tables", len(after - before), file=sys.stderr)
    summary = {
        "project": project,
        "version": active.version,
        "indexed_version": indexed,
        "questions": len(rows),
        "with_exact_seed": sum(bool(r["exact"]["metrics"] or r["exact"]["terms"]) for r in rows),
        "with_found_metric": sum(bool(r["found"]["metrics"]) for r in rows),
        "with_tables_added": sum(bool(r["tables_added"]) for r in rows),
        "search_ms_p50": sorted(r["search_ms"] for r in rows)[len(rows) // 2] if rows else 0,
        "search_ms_max": max((r["search_ms"] for r in rows), default=0),
    }
    Path(out).write_text(
        json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1)
    )
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
