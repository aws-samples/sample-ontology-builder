"""Bounded collection reads for answers, using the same publications as document tools."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import HTTPException
from mcp_contract.documents import describe

from application.documents.collection_store import answer_metadata
from application.documents.document_store import load_analysis


def reference(head: Any, item: Any) -> dict[str, str]:
    if item.id not in {head.active_import, head.pending_import} or item.phase == "cancelled":
        raise HTTPException(409, "현재 사용할 수 없는 자료 묶음입니다.")
    return {"collection_id": head.id, "import_id": item.id}


def read(
    state: Any, item: Any, head: Any, part: str, offset: int, limit: int, query: str
) -> dict[str, Any]:
    source = reference(head, item)
    if item.phase in {"uploaded", "preparing"}:
        return {
            "collection_source": source,
            "source_documents": [],
            "items": [],
            "total": 0,
            "status": "preparing",
            "next_offset": None,
        }
    plan = state.document_collections.manifest(item)
    if part in {"tables", "metadata"}:
        tables = (
            [
                {k: table.get(k) for k in ("path", "columns", "rows", "grouping")}
                for table in plan["tables"]
            ]
            if part == "tables"
            else []
        )
        return {
            "collection": {"id": head.id, "name": head.name},
            "import": {"id": item.id, "phase": item.phase},
            "collection_source": source,
            "source_documents": [],
            "items": tables[offset : offset + limit],
            "total": len(tables),
            "next_offset": offset + limit if offset + limit < len(tables) else None,
        }
    units = [
        unit
        for unit in plan["units"]
        if not query or query.casefold() in f"{unit['path']} {unit['title']}".casefold()
    ]
    selected = units[offset : offset + limit]
    documents = {
        doc.id: answer_metadata(doc, state.source_knowledge)
        for doc in state.document_reads.get_many(
            item.project_id, [u["document_id"] for u in selected]
        )
    }
    sources = [describe(doc.model_dump(mode="json")) for doc in documents.values()]

    def entry(unit: dict[str, Any]) -> dict[str, Any] | None:
        document = documents.get(unit["document_id"])
        if document is None:
            return None
        described = describe(document.model_dump(mode="json"))
        result = {"path": unit["path"], "document_id": document.id, "document": described}
        if part == "documents":
            return result
        if document.claims_withheld or document.analysis_version is None:
            return {**result, "claims_withheld": True}
        analysis = load_analysis(
            state.document_files, item.project_id, document.id, document.analysis_version
        )
        if part == "summary":
            return {
                **result,
                "summary": analysis.summary,
                "findings": [f.model_dump(mode="json") for f in analysis.overview.findings]
                if analysis.overview
                else [],
            }
        return {
            **result,
            "class_proposals": [p.model_dump(mode="json") for p in analysis.class_proposals],
            "relation_proposals": [p.model_dump(mode="json") for p in analysis.relation_proposals],
        }

    with ThreadPoolExecutor(max_workers=8) as pool:
        items = [result for result in pool.map(entry, selected) if result is not None]
    return {
        "collection": {"id": head.id, "name": head.name},
        "import": {"id": item.id, "phase": item.phase},
        "collection_source": source,
        "source_documents": sources,
        "items": items,
        "total": len(units),
        "next_offset": offset + limit if offset + limit < len(units) else None,
        "authority": "source_assertion",
    }
