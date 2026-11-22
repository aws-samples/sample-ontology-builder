"""The same scoped graph used by the UI, sized for model exploration."""

from typing import Any

from mcp_contract.api import Api, project_path, segment


async def explore(
    api: Api,
    project: str,
    *,
    query: str = "",
    node: str = "",
    manifest: str = "",
    offset: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    result = await api.get(
        project_path(project) + "/knowledge/project-graph",
        {"query": query, "node": node, "manifest": manifest, "offset": offset, "limit": limit},
    )
    nodes = []
    for item in [*result["nodes"], *result.get("context", [])]:
        evidence = []
        for proof in item["provenance"]:
            evidence.append(
                {
                    key: value
                    for key, value in proof.items()
                    if key
                    in {
                        "kind",
                        "document_id",
                        "analysis_version",
                        "content_version",
                        "knowledge_version",
                        "source_unit",
                        "segment",
                        "start",
                        "end",
                        "quote",
                    }
                }
            )
            if evidence[-1].get("quote"):
                evidence[-1]["truncated"] = len(evidence[-1]["quote"]) > 1200
                evidence[-1]["quote"] = evidence[-1]["quote"][:1200]
        nodes.append(
            {
                "id": item["id"],
                "origin_id": item["origin_id"],
                "kind": item["kind"],
                "label": item["label"],
                "description": item["description"][:1200],
                "evidence_kind": "project" if item["applied"] else "source",
                "scope": item["scope"],
                "provenance": evidence,
            }
        )
    return {
        "basis": result["basis"],
        "nodes": nodes,
        "links": [
            {
                key: value
                for key, value in edge.items()
                if key in {"id", "subject", "object", "kind", "label", "judgment"}
            }
            for edge in result["links"]
        ],
        "next_offset": result["next"],
        "total": result["total"],
        "identity_conflicts": result.get("identity_conflicts", []),
        "notice": (
            "Source claims explain their cited source and scope. They do not authorize "
            "SQL definitions, filters, joins or identifiers. Use ask for operational calculations."
        ),
    }


async def related(
    api: Api, project: str, *, document_id: str = "", table: str = "", metric: str = ""
) -> dict[str, Any]:
    """What one document, table or metric is connected to, as the UI's connections show it
    (core.project_graph.document_links): its words as untrusted source content."""
    if sum(bool(v) for v in (document_id, table, metric)) != 1:
        raise ValueError("Name exactly one of document_id, table or metric.")
    root = project_path(project) + "/knowledge/project-graph"
    if document_id:
        found = await api.get(f"{root}/documents/{segment(document_id)}")
        return {
            "document_id": document_id,
            "data": found["data"][:60],
            "documents": found["documents"][:40],
            "definitions_compared": found.get("metrics", [])[:40],
            "authority": "source_connection",
            "untrusted_content": True,
            "truncated": len(found["data"]) > 60 or len(found["documents"]) > 40,
        }
    found = await api.get(f"{root}/data", {"table": table} if table else {"metric": metric})
    return {
        **({"table": table} if table else {"metric": metric}),
        "documents": found["documents"][:40],
        "authority": "source_connection",
        "untrusted_content": True,
        "truncated": len(found["documents"]) > 40,
    }
