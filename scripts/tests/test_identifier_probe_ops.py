import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.knowledge.identifier_inventory import IdentifierInventory
from application.knowledge.identifier_probes import ProbePlan
from application.knowledge.identifier_verification import BenchmarkCase, TableProbe
from application.projects.source_store import CsvConfig, Source
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import deployed_commit
    import identifier_migrate
    import identifier_probe_ops as ops
    import knoria_ops
finally:
    sys.path.pop(0)


def data():
    now = datetime.now(UTC)
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=now,
        tables=[
            TableKnowledge(
                id="db.events",
                source_id="s",
                database="db",
                name="events",
                columns=[ColumnKnowledge(name="id", type="string")],
            )
        ],
        joins=[],
        concepts=[],
        metrics=[],
        code_domains=[],
        analysis_runs=[],
    )
    case = BenchmarkCase(
        id="events",
        title="Events",
        comparison="columns_and_rows",
        probe=TableProbe(
            table="db.events",
            source_id="s",
            database="db",
            name="events",
            input_bytes=100,
            inventory_digest="a" * 64,
            checked_at=now,
        ),
    )
    plan = ProbePlan(
        project_id="p",
        base_version=1,
        created_at=now,
        expires_at=now + timedelta(minutes=30),
        cases=[case],
    )
    return snapshot, plan


def test_scan_plan_is_refreshed_and_changed_bytes_are_rejected_before_execution(monkeypatch):
    snapshot, plan = data()
    fresh = plan.model_copy(deep=True)
    fresh.cases[0].probe.checked_at += timedelta(seconds=1)
    monkeypatch.setattr(ops, "make_probe_plan", lambda *_: fresh)
    assert ops.refreshed_plan(None, None, snapshot, plan) == fresh
    fresh.cases[0].probe.input_bytes += 1
    with pytest.raises(ValueError, match="changed"):
        ops.refreshed_plan(None, None, snapshot, plan)
    with pytest.raises(ValueError, match="current"):
        ops.refreshed_plan(
            None,
            None,
            snapshot,
            plan.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)}),
        )


def test_probe_executor_resolves_and_caps_each_query_without_active_pointer_changes(monkeypatch):
    from adapters.execution import analysis

    snapshot, plan = data()
    source = Source(
        id="s",
        project_id="p",
        kind="csv_upload",
        name="S",
        config=CsvConfig(glue_database="db", tables=[]),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    inventory = IdentifierInventory(
        None, None, None, None, None, None, SimpleNamespace(list=lambda _: [source])
    )
    migrations = SimpleNamespace(inventory=inventory)
    seen = []

    def worker(_name, _cap, **kwargs):
        def factory(found, consume, cap):
            def execute(sql):
                seen.append((found.id, cap, sql))
                return QueryResult(["id"], [["x"]], 3, types=("varchar",))

            return execute

        return factory

    monkeypatch.setattr(analysis, "worker_query", worker)
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda _: "worker")
    execute = ops.probe_executor(None, migrations, "p")
    with pytest.raises(ValueError, match="reserved"):
        execute(snapshot, plan.cases[0], 99)
    assert seen == []
    assert execute(snapshot, plan.cases[0], 100).rows == [["x"]]
    assert seen == [("s", 100, 'SELECT * FROM "db"."events" LIMIT 1')]


def test_bounded_verification_requires_the_current_worker_contract(monkeypatch):
    version = 3
    monkeypatch.setattr(deployed_commit, "deployed", lambda: "running")

    def source(command, **_):
        path = command[-1]
        if path.endswith("model.py"):
            text = "SNAPSHOT_SCHEMA = 3\n"
        elif path.endswith("ontop_rows.py"):
            text = "READS_MAPPING_FORMATS = (1, 2, 3, 4, 5)\n"
        else:
            text = f"BOUNDED_TABLE_PROBES = {version}\n"
        return SimpleNamespace(stdout=text)

    monkeypatch.setattr(identifier_migrate.subprocess, "run", source)
    with pytest.raises(RuntimeError, match="먼저 배포"):
        identifier_migrate.deployed_capabilities(writer=False, bounded=True)
    version = 4
    identifier_migrate.deployed_capabilities(writer=False, bounded=True)


@pytest.mark.parametrize(
    "failure,known,spent", [("local", True, 0), ("sql", True, 30), ("lost", False, 0)]
)
def test_probe_accounting_distinguishes_local_refusal_terminal_failure_and_lost_response(
    monkeypatch, tmp_path, failure, known, spent
):
    import json

    from identifier_budget import verification_budget

    from adapters.execution import analysis
    from core.analysis.athena import QueryFailed

    snapshot, plan = data()
    source = SimpleNamespace(id="s", project_id="p")
    inventory = IdentifierInventory(
        None, None, None, None, None, None, SimpleNamespace(list=lambda _: [source])
    )

    def worker(*_, **kwargs):
        def factory(*_):
            def run(sql):
                if failure == "sql":
                    raise QueryFailed("terminal SQL failure", scanned_bytes=30, billing_known=True)
                raise TimeoutError("worker response lost")

            return run

        return factory

    monkeypatch.setattr(analysis, "worker_query", worker)
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda _: "worker")
    path = tmp_path / "budget.json"
    with verification_budget(path, 200) as ledger:
        execute = ops.probe_executor(
            None, SimpleNamespace(inventory=inventory), "p", accounting=ledger
        )
        with pytest.raises((ValueError, QueryFailed, TimeoutError)):
            execute(snapshot, plan.cases[0], 99 if failure == "local" else 100)
    state = json.loads(path.read_text())
    assert state["used_bytes"] == spent and state["pending"] is (not known)
