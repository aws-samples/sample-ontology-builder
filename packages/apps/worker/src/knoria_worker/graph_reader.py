"""Read what the documents say about an answer, from Neptune (graph VPC, read only).

The query is fixed (core.documents.evidence); the caller names the project's
document graphs to read and the instances and words to look for, nothing more.
"""

import os
import time
from typing import Any

_IMPORT_STARTED = time.monotonic()
# Measure application dependency imports; the AWS REPORT contains full runtime init.
from adapters.execution import logs  # noqa: E402
from adapters.persistence import graph  # noqa: E402
from core.documents.evidence import graph_evidence_rows, graph_name  # noqa: E402
from core.query.execution_trace import Trace, span, tracing  # noqa: E402

logs.configure()
_IMPORT_MS = round((time.monotonic() - _IMPORT_STARTED) * 1000, 3)
_COLD = True


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    global _COLD
    cold, _COLD = _COLD, False
    started = time.monotonic()
    project_id = event["project_id"]
    request_id = str(getattr(context, "aws_request_id", ""))[:128]
    trace = Trace({"project_id": project_id, "lambda_request_id": request_id})
    metrics: dict[str, float] = {}
    with (
        tracing(trace),
        span(
            "graph.reader", cold_start=cold, module_import_ms=_IMPORT_MS if cold else 0.0
        ) as record,
    ):
        ours = graph_name(project_id, "document/")
        graphs = [g for g in event.get("graphs", []) if g.startswith(ours)]
        bindings = graph_evidence_rows(
            # Connected only when there is something to read.
            lambda query: graph.select(os.environ["KNORIA_GRAPH_ENDPOINT"], query, timings=metrics),
            graphs,
            event.get("entities", []),
            event.get("words", []),
            event.get("items", []),
        )
        record.update(graphs=len(graphs), bindings=len(bindings))
        timings = {
            **metrics,
            "cold_start": cold,
            # Python module imports only. Join AWS REPORT Init Duration by request ID
            # for the platform's full Lambda initialization; do not label this as it.
            "module_import_ms": _IMPORT_MS if cold else 0.0,
            "handler_ms": round((time.monotonic() - started) * 1000, 3),
            "lambda_request_id": request_id,
        }
        return {"bindings": bindings, "timings": timings}
