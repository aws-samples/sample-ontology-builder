"""Reproducible synthetic I/O measurements; no AWS or model calls."""

import json
import time
from datetime import UTC, datetime
from typing import Any

from rdflib import Graph, Literal, URIRef

from application.analysis import table_inputs
from application.analysis.analysis_store import AnalysisRun
from application.analysis.round_reads import RoundReads
from application.artifacts import InMemoryArtifactStore
from application.knowledge.graph_artifacts import save_modules
from core.analysis.athena import QueryResult
from core.sources.catalog import Catalog, Column, Table


class MeasuredStore(InMemoryArtifactStore):
    def __init__(self) -> None:
        super().__init__()
        self.bytes_written = 0

    def put_json(self, key: str, body: str) -> None:
        self.bytes_written += len(body.encode())
        super().put_json(key, body)


def checkpoint(incremental: bool) -> dict[str, Any]:
    store = MeasuredStore()
    reads = RoundReads(
        store, "synthetic/reads", resumed=False, incremental=incremental, save_every_s=0
    )

    def factory(source: Any, consume: Any, cap: int | None = None) -> Any:
        return lambda sql: QueryResult(["value"], [["x" * 8192]], 0)

    query = reads.factory(factory)(None, lambda _: None)
    started = time.perf_counter()
    for i in range(100):
        query(f"SELECT {i}")
    reads.save()
    return {"bytes_written": store.bytes_written, "elapsed_seconds": time.perf_counter() - started}


def run() -> dict[str, Any]:
    store = MeasuredStore()
    now = datetime(2026, 10, 1, tzinfo=UTC)
    catalog = Catalog(
        captured_at=now,
        databases=["db"],
        tables=[
            Table(
                database="db",
                name=f"t{i}",
                description="Synthetic table",
                columns=[
                    Column(name=f"c{j}", type="string", description="Source column")
                    for j in range(40)
                ],
            )
            for i in range(200)
        ],
    )
    analysis = AnalysisRun(
        id="run",
        project_id="synthetic",
        source_id="source",
        catalog_key="catalog",
        status="running",
        stage="profile",
        budget_bytes=0,
        table_count=200,
        started_at=now,
    )
    table_inputs.write(store, analysis, "profile", catalog)
    partitioned = sum(
        len(store.get_json(table_inputs.key(analysis, "profile", "db", f"t{i}")).encode())
        for i in range(200)
    )
    graph = Graph()
    for i in range(1000):
        graph.add(
            (URIRef(f"urn:synthetic:item/{i}"), URIRef("urn:synthetic:label"), Literal(f"Item {i}"))
        )
    first = save_modules(store, "synthetic", 1, {"ontology": graph, "mapping": Graph()})
    old = set(module.digest for module in first.graphs["ontology"])
    graph.set(
        (URIRef("urn:synthetic:item/20"), URIRef("urn:synthetic:label"), Literal("Edited item"))
    )
    before = store.bytes_written
    second = save_modules(store, "synthetic", 2, {"ontology": graph, "mapping": Graph()}, first)
    changed = set(module.digest for module in second.graphs["ontology"]) - old
    return {
        "synthetic": True,
        "table_inputs": {
            "tables": 200,
            "columns_per_table": 40,
            "full_catalog_repeated_bytes": 200 * len(catalog.model_dump_json().encode()),
            "partitioned_bytes": partitioned,
        },
        "checkpoints": {
            "reads": 100,
            "result_bytes": 8192,
            "legacy": checkpoint(False),
            "incremental_with_rollback_checkpoint": checkpoint(True),
        },
        "rdf": {
            "triples": len(graph),
            "modules": len(old),
            "changed_modules": len(changed),
            "changed_module_bytes_written": store.bytes_written - before,
            "full_ntriples_bytes": len(graph.serialize(format="nt").encode()),
        },
        "limitation": (
            "Synthetic local artifact I/O; not production latency or a customer workload."
        ),
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
