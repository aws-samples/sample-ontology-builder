"""Read what the documents say about an answer, from Neptune (graph VPC, read only).

The query is fixed (core.documents.evidence); the caller names the project's
document graphs to read and the instances and words to look for, nothing more.
"""

import os
from typing import Any

from adapters.execution import logs
from adapters.persistence import graph
from core.documents.evidence import evidence_sparql, graph_name

logs.configure()


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    project_id = event["project_id"]
    ours = graph_name(project_id, "document/")
    graphs = [g for g in event.get("graphs", []) if g.startswith(ours)]
    query = evidence_sparql(graphs, event.get("entities", []), event.get("words", []))
    if not query:
        return {"bindings": []}
    return {"bindings": graph.select(os.environ["KNORIA_GRAPH_ENDPOINT"], query)}
