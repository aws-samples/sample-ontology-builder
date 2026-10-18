"""The same scoped graph used by the UI, sized for model exploration."""

from typing import Any

from mcp_contract.api import Api, project_path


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
