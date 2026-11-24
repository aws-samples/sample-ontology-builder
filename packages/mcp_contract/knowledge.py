"""Read the same scoped snapshots as the UI, with explicit versions and pagination."""

from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from core.query.grounding import rules
from mcp_contract.api import Api, bounded, project_path
from mcp_contract.data import api_pages
from mcp_contract.views import metric_view


async def snapshot(
    api: Api, project_id: str, version: int | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    path = project_path(project_id) + "/knowledge/pages"
    body, _ = await api_pages(api, path, {"version": version} if version is not None else None)
    found, record = body.get("snapshot"), body.get("version")
    if not isinstance(found, dict) or not isinstance(record, dict):
        raise ToolError("Knoria returned an invalid knowledge snapshot.")
    return found, {
        "knowledge_version": found["version"],
        "knowledge_status": record["status"],
        "applied": record["applied"],
        "selection": "active" if version is None else "explicit_version",
    }


# What the model is told of an undecided definition (list_metrics' pending_definitions).
UNDECIDED = (
    "A document defines these words otherwise than the listed metrics, and the project has "
    "not decided which definition applies. Do not choose one: pass a calculation to ask, "
    "which asks the person which definition to use; when explaining, give both with the "
    "document's citation."
)


async def pending_definitions(api: Api, project_id: str, query: str) -> list[dict[str, Any]]:
    """The undecided document definitions whose word or meaning says `query`; none for a
    reader the API does not show them to (not a whole-data member)."""
    try:
        body = await api.get(
            project_path(project_id) + "/knowledge/decisions/definitions",
            params={"query": query.strip()} if query.strip() else None,
        )
    except ToolError:
        # An auxiliary read: the metrics are listed without it (refused, or unreachable).
        return []
    return [
        {
            key: item.get(key)
            for key in ("word", "meaning", "document_id", "document_name", "citations", "metrics")
        }
        for item in body.get("items", [])
        # Confirmed conflicts only: one pending of its comparison asks nothing.
        if item.get("metrics")
    ][:20]


async def source_context(
    api: Api, project_id: str, version: int | None, offset: int, limit: int
) -> dict[str, Any]:
    # Read the selected version first so its status and the context cannot race an
    # activation. The API filters the context with the same current permission scope.
    _, selected = await snapshot(api, project_id, version)
    number = selected["knowledge_version"]
    body = await api.get(
        project_path(project_id) + "/knowledge/source-context", params={"version": number}
    )
    tables = [{"table": table, **value} for table, value in body.get("tables", {}).items()]
    terms, collections = body.get("terms", []), body.get("collections", [])
    total = max(len(tables), len(terms), len(collections))
    return bounded(
        {
            **selected,
            "rules": rules(),
            "tables": tables[offset : offset + limit],
            "terms": terms[offset : offset + limit],
            "collections": collections[offset : offset + limit],
            "totals": {"tables": len(tables), "terms": len(terms), "collections": len(collections)},
            "next_offset": offset + limit if offset + limit < total else None,
        }
    )


def version_view(record: dict[str, Any]) -> dict[str, Any]:
    return {
        key: record.get(key)
        for key in (
            "version",
            "created_at",
            "origin",
            "applied",
            "tables",
            "joins",
            "metrics",
            "valid_metrics",
            "status",
            "base_version",
        )
    }


async def metrics(
    api: Api,
    project_id: str,
    version: int | None,
    query: str,
    offset: int,
    limit: int,
) -> dict[str, Any]:
    knowledge, selected = await snapshot(api, project_id, version)
    labels = {t["id"]: t.get("label", "") for t in knowledge.get("tables", [])}
    words = query.strip().casefold()
    values = [
        metric
        for metric in knowledge.get("metrics", [])
        if metric.get("status") == "valid"
        and (
            not words
            or words
            in " ".join(
                [
                    metric.get("id", ""),
                    metric.get("label", ""),
                    metric.get("description", ""),
                    *metric.get("synonyms", []),
                ]
            ).casefold()
        )
    ]
    terms = [
        term
        for term in knowledge.get("terms", [])
        if not words
        or words
        in " ".join(
            [term.get("term", ""), term.get("meaning", ""), *term.get("synonyms", [])]
        ).casefold()
    ]
    undecided = await pending_definitions(api, project_id, query) if version is None else []
    return bounded(
        {
            **selected,
            # Documents' definitions of these words the metrics define otherwise, not
            # decided yet: shown so the model neither picks one nor reads them as approved.
            **(
                {"pending_definitions": undecided, "pending_definitions_rule": UNDECIDED}
                if undecided
                else {}
            ),
            "metrics": [
                metric_view(m, labels.get(m.get("table", ""), ""))
                for m in values[offset : offset + limit]
            ],
            "terms": [
                {
                    key: term.get(key, "" if key != "synonyms" else [])
                    for key in ("term", "meaning", "synonyms")
                }
                for term in terms[offset : offset + limit]
            ],
            "totals": {"metrics": len(values), "terms": len(terms)},
            "next_offset": offset + limit
            if max(len(values), len(terms)) > offset + limit
            else None,
        }
    )


async def definition(
    api: Api, project_id: str, metric_id: str, version: int | None
) -> dict[str, Any]:
    knowledge, selected = await snapshot(api, project_id, version)
    metric = next(
        (
            m
            for m in knowledge.get("metrics", [])
            if m["id"] == metric_id and m.get("status") == "valid"
        ),
        None,
    )
    if metric is None:
        raise ToolError("This metric is not available in the selected project's scoped knowledge.")
    # Pending alternatives must not silently become the operational definition.
    active = {k: v for k, v in metric.items() if k not in {"proposed", "alternatives"}}
    return bounded({**selected, "definition": active, "labels": _labels(knowledge, metric)})


def _labels(knowledge: dict[str, Any], metric: dict[str, Any]) -> dict[str, Any]:
    """The words a reader knows the definition's table and columns by (its ids are the
    definition's own): its table's label, and each named column's."""
    table: dict[str, Any] = next(
        (t for t in knowledge.get("tables", []) if t["id"] == metric.get("table")), {}
    )
    named = {
        metric.get("target_column"),
        metric.get("time_column"),
        *(f.get("column") for f in metric.get("filters", []) if isinstance(f, dict)),
    }
    return {
        "table": table.get("label", ""),
        "columns": {
            c["name"]: c.get("label", "")
            for c in table.get("columns", [])
            if c.get("name") in named and c.get("label")
        },
    }


async def describe(
    api: Api, project_id: str, table: str | None, version: int | None, offset: int, limit: int
) -> dict[str, Any]:
    knowledge, selected = await snapshot(api, project_id, version)
    if table:
        found = next((t for t in knowledge["tables"] if t["id"] == table), None)
        if found is None:
            raise ToolError(
                "This table is not available in the selected project's scoped knowledge."
            )
        columns = found.get("columns", [])
        return bounded(
            {
                **selected,
                "id": found["id"],
                "label": found.get("label", ""),
                "description": found.get("description", ""),
                "grain": found.get("grain", ""),
                "columns": [
                    {
                        "name": c["name"],
                        "type": c.get("type", ""),
                        "label": c.get("label", ""),
                        "description": str(c.get("description", ""))[:1500],
                        "role": c.get("role", ""),
                        "values": c.get("values", [])[:12],
                        "values_truncated": len(c.get("values", [])) > 12,
                    }
                    for c in columns[offset : offset + limit]
                ],
                "total": len(columns),
                "next_offset": offset + limit if len(columns) > offset + limit else None,
            }
        )
    values = {
        "concepts": [
            {
                key: c.get(key, []) if key == "synonyms" else c.get(key, "")
                for key in ("name", "label", "description", "synonyms")
            }
            for c in knowledge.get("concepts", [])
        ],
        "relations": [
            {"subject": r["subject"], "object": r["object"], "label": r.get("label", "")}
            for r in knowledge.get("concept_relations", [])
        ],
        "relation_types": [
            {
                **{
                    key: relation.get(key, "")
                    for key in ("name", "label", "description", "domain", "range")
                },
                # The value a use of it holds (a distance), when it has one.
                **({"parameter": relation["parameter"]} if relation.get("parameter") else {}),
            }
            for relation in knowledge.get("relation_types", [])
        ],
        # The named things definitions speak of, and the concepts defined in words with their
        # structure: what each is (its table, conditions, rows, relations to things with each
        # use's value, the concepts it is made of and confirmed a kind of, words no column says).
        "individuals": [
            {
                key: i.get(key, [] if key == "synonyms" else "")
                for key in ("name", "description", "kind_of", "synonyms")
            }
            for i in knowledge.get("individuals", [])
        ],
        "definitions": [
            {
                "term": t.get("term", ""),
                "meaning": t.get("meaning", ""),
                "structure": {
                    key: t["structure"][key]
                    for key in (
                        "table",
                        "conditions",
                        "related_rows",
                        "relations",
                        "uses",
                        "broader",
                        "unmapped",
                    )
                    if t["structure"].get(key)
                },
            }
            for t in knowledge.get("terms", [])
            if t.get("structure")
        ],
        "tables": [
            {key: table.get(key, "") for key in ("id", "label", "role", "grain")}
            for table in knowledge.get("tables", [])
        ],
        "joins": [
            {"from": j["child_table"], "to": j["parent_table"], "on": j["pairs"]}
            for j in knowledge.get("joins", [])
        ],
    }
    return bounded(
        {
            **selected,
            **{key: items[offset : offset + limit] for key, items in values.items()},
            "totals": {key: len(items) for key, items in values.items()},
            "next_offset": offset + limit
            if any(len(items) > offset + limit for items in values.values())
            else None,
        }
    )
