"""Operator adapters for metadata-sized table probes, using the deployed query worker."""

from collections.abc import Callable
from typing import Any

from application.knowledge.identifier_inventory import IdentifierInventory
from application.knowledge.identifier_migration import IdentifierMigrations
from application.knowledge.identifier_probes import ProbePlan, probe_plan
from application.knowledge.identifier_verification import BenchmarkCase
from application.projects.source_store import CsvConfig, load_catalog
from application.settings import Settings
from core.analysis.athena import QueryResult
from core.analysis.inventory import TableInventory
from core.knowledge.model import KnowledgeSnapshot


def _inventory(migrations: IdentifierMigrations) -> IdentifierInventory:
    if not isinstance(migrations.inventory, IdentifierInventory):
        raise ValueError("Metadata planning requires a source inventory")
    return migrations.inventory


def make_probe_plan(
    settings: Settings, migrations: IdentifierMigrations, snapshot: KnowledgeSnapshot
) -> ProbePlan:
    from knoria_ops import deployed_function

    from adapters.execution.lambdas import call

    catalogs, inventories, formats = {}, {}, {}
    worker = deployed_function("AnalysisWorker")
    required_sources = {table.source_id for table in snapshot.tables}
    for source in _inventory(migrations).sources.list(snapshot.project_id):
        if source.id not in required_sources:
            continue
        if source.capture is None:
            raise ValueError("A captured catalog is required for table verification")
        catalogs[source.id] = load_catalog(migrations.artifacts, source.capture.catalog_key)
        result = call(
            worker,
            {
                "action": "source_inventory",
                "project_id": snapshot.project_id,
                "source_id": source.id,
            },
            read_timeout=900,
        )
        if "tables" not in result:
            raise ValueError("The worker did not return a readable input inventory")
        inventories[source.id] = [TableInventory.model_validate(t) for t in result["tables"]]
        if isinstance(source.config, CsvConfig):
            formats[source.id] = "csv"
    return probe_plan(snapshot, catalogs, inventories, source_formats=formats)


def refreshed_plan(
    settings: Settings,
    migrations: IdentifierMigrations,
    snapshot: KnowledgeSnapshot,
    reviewed: ProbePlan,
) -> ProbePlan:
    from datetime import UTC, datetime

    if (
        not reviewed.ready
        or (reviewed.project_id, reviewed.base_version) != (snapshot.project_id, snapshot.version)
        or reviewed.expires_at <= datetime.now(UTC)
    ):
        raise ValueError("Review a complete, current scan plan for this active version")
    fresh = make_probe_plan(settings, migrations, snapshot)
    if not fresh.ready:
        raise ValueError("Fresh inventory cannot bound every table")

    def contents(plan: ProbePlan) -> list[dict[str, Any]]:
        return [
            case.model_dump(mode="json", exclude={"probe": {"checked_at"}}) for case in plan.cases
        ]

    if contents(fresh) != contents(reviewed):
        raise ValueError("Table inputs changed after scan-plan review; review the new plan")
    return fresh


def probe_executor(
    settings: Settings, migrations: IdentifierMigrations, project: str
) -> Callable[[KnowledgeSnapshot, BenchmarkCase, int], QueryResult]:
    from datetime import UTC, datetime, timedelta

    from knoria_ops import deployed_function

    from adapters.execution.analysis import worker_query
    from application.knowledge.identifier_probes import MAX_QUERY_BYTES

    query = worker_query(deployed_function("AnalysisWorker"), MAX_QUERY_BYTES)
    sources = {source.id: source for source in _inventory(migrations).sources.list(project)}

    def execute(snapshot: KnowledgeSnapshot, case: BenchmarkCase, budget: int) -> QueryResult:
        if case.probe is None:
            raise ValueError("This executor accepts only bounded table probes")
        if budget < max(1, case.probe.input_bytes) or case.probe.input_bytes > MAX_QUERY_BYTES:
            raise ValueError("The input bound does not fit the reserved query budget")
        if case.probe.checked_at < datetime.now(UTC) - timedelta(minutes=30):
            raise ValueError("Refresh the scan plan; its input bound expired")
        _, sql = case.probe.sql(snapshot)
        source = sources.get(case.probe.source_id)
        if snapshot.project_id != project or source is None or source.project_id != project:
            raise ValueError("Probe source is missing or belongs to another project")
        return query(source, lambda _: None, min(budget, MAX_QUERY_BYTES))(sql)

    return execute
