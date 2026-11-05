"""Operator adapters for metadata-sized table probes, using the deployed query worker."""

from collections.abc import Callable
from typing import Any, Protocol

from application.knowledge.identifier_inventory import IdentifierInventory
from application.knowledge.identifier_migration import IdentifierMigrations
from application.knowledge.identifier_probes import ProbePlan, probe_plan
from application.knowledge.identifier_verification import BenchmarkCase
from application.settings import Settings
from core.analysis.athena import QueryResult
from core.analysis.inventory import TableInventory
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.sources.athena_glue import DEFAULT_CATALOG
from core.sources.catalog import Catalog


class ReadAccounting(Protocol):
    def begin_read(self) -> str: ...
    def finish_read(self, ticket: str, scanned: int, *, known: bool) -> None: ...


def _inventory(migrations: IdentifierMigrations) -> IdentifierInventory:
    if not isinstance(migrations.inventory, IdentifierInventory):
        raise ValueError("Metadata planning requires a source inventory")
    return migrations.inventory


def make_probe_plan(
    settings: Settings, migrations: IdentifierMigrations, snapshot: KnowledgeSnapshot
) -> ProbePlan:
    from knoria_ops import deployed_function

    from adapters.execution.lambdas import call
    from adapters.execution.probe_payload import unpack_inventory

    catalogs, inventories, descriptors = {}, {}, {}
    worker = deployed_function("OperatorWorker")
    required_sources = {table.source_id for table in snapshot.tables}
    for source in _inventory(migrations).sources.list(snapshot.project_id):
        if source.id not in required_sources:
            continue
        requested = {
            f"{table.database}.{table.name}"
            for table in snapshot.tables
            if table.source_id == source.id
        }
        result = unpack_inventory(
            call(
                worker,
                {
                    "action": "source_probe_inventory",
                    "project_id": snapshot.project_id,
                    "source_id": source.id,
                    "tables": sorted(requested),
                },
                read_timeout=900,
            )
        )
        if (
            result.get("current_glue") is not True
            or result.get("athena_catalog") != DEFAULT_CATALOG
        ):
            raise ValueError("The worker did not return current Glue probe metadata")
        catalogs[source.id] = Catalog.model_validate(result["catalog"])
        inventories[source.id] = [TableInventory.model_validate(t) for t in result["tables"]]
        descriptors[source.id] = {
            name: value["digest"] for name, value in result["descriptors"].items()
        }
        if (
            {table.qualified_name for table in catalogs[source.id].tables} != requested
            or {table.table for table in inventories[source.id]} != requested
            or set(descriptors[source.id]) != requested
            or any(
                value["digest"] != fingerprint(value["descriptor"])
                for value in result["descriptors"].values()
            )
        ):
            raise ValueError("Current descriptors do not match the requested probe inventory")
    return probe_plan(snapshot, catalogs, inventories, descriptor_digests=descriptors)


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
    settings: Settings,
    migrations: IdentifierMigrations,
    project: str,
    *,
    accounting: ReadAccounting | None = None,
) -> Callable[[KnowledgeSnapshot, BenchmarkCase, int], QueryResult]:
    from datetime import UTC, datetime, timedelta

    from knoria_ops import deployed_function

    from adapters.execution.analysis import worker_query
    from application.knowledge.identifier_probes import MAX_QUERY_BYTES

    query = worker_query(
        deployed_function("OperatorWorker"), MAX_QUERY_BYTES, expected_catalog=DEFAULT_CATALOG
    )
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
        run = query(source, lambda _: None, min(budget, MAX_QUERY_BYTES))
        ticket = accounting.begin_read() if accounting else None
        try:
            result = run(sql)
        except BaseException as error:
            if accounting and ticket is not None:
                accounting.finish_read(
                    ticket,
                    getattr(error, "scanned_bytes", 0),
                    known=getattr(error, "billing_known", False) is True,
                )
            raise
        if accounting and ticket is not None:
            accounting.finish_read(ticket, result.scanned_bytes, known=result.billing_known)
        return result

    return execute
