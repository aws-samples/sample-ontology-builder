"""Bounded collection reads for answers, using the same publications as document tools."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import HTTPException
from mcp_contract.documents import describe

from application.documents.collection_store import (
    answer_metadata,
    publication_order,
    selected_publications,
)
from application.documents.document_store import load_analysis


def member_units(state: Any, head: Any, item: Any, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Use published/retained membership, including kept missing files and failed replacements."""
    allowed = {*head.document_ids, *head.retained_document_ids}
    if (
        item.id == head.pending_import
        and item.id != head.active_import
        and (
            item.phase in {"analyzing", "review"}
            or (item.phase == "failed" and not head.active_import)
        )
    ):
        allowed.update(head.pending_ids())
        if not head.pending_document_ids:  # Imports written before explicit pending membership.
            allowed.update(unit["document_id"] for unit in plan["units"])
    groups: dict[str, dict[str, Any]] = {}
    represented = set()
    for unit in [*plan["units"], *plan.get("missing", [])]:
        ids = {unit["document_id"], unit.get("previous_id", "")} & allowed
        if not ids:
            continue
        group = groups.setdefault(
            unit["path"],
            {
                "path": unit["path"],
                "title": unit.get("title", ""),
                "document_ids": set(),
            },
        )
        group["document_ids"].update(ids)
        represented.update(ids)
    # Older manifests may not describe every retained member. Read only those descriptors.
    for doc in state.document_reads.get_many(item.project_id, sorted(allowed - represented)):
        if doc.source and doc.source.collection_id == head.id:
            group = groups.setdefault(
                doc.source.path,
                {
                    "path": doc.source.path,
                    "title": doc.source.title,
                    "document_ids": set(),
                },
            )
            group["document_ids"].add(doc.id)
    return sorted(groups.values(), key=lambda unit: unit["path"])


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
        for unit in member_units(state, head, item, plan)
        if not query or query.casefold() in f"{unit['path']} {unit['title']}".casefold()
    ]
    selected = units[offset : offset + limit]
    preferred = selected_publications(head, item)
    if (
        not head.pending_document_ids
        and item.id == head.pending_import
        and item.id != head.active_import
    ):
        preferred.update(unit["document_id"] for unit in plan["units"])
    documents = {
        doc.id: answer_metadata(doc, state.source_knowledge)
        for doc in state.document_reads.get_many(
            item.project_id, [id for u in selected for id in sorted(u["document_ids"])]
        )
    }

    def entry(unit: dict[str, Any]) -> dict[str, Any] | None:
        available = [documents[id] for id in unit["document_ids"] if id in documents]
        if not available:
            return None
        document = max(available, key=lambda doc: publication_order(doc, preferred))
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
        "source_documents": [result["document"] for result in items],
        "items": items,
        "total": len(units),
        "next_offset": offset + limit if offset + limit < len(units) else None,
        "authority": "source_assertion",
    }
