import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_contract.api import ApiError, KnoriaApi
from mcp_contract.knowledge import definition, describe, metrics, source_context
from mcp_contract.server import build_server

from application.knowledge.knowledge_store import KnowledgeVersion
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge


@pytest.fixture
def known(api_app):
    now = datetime.now(UTC)
    metric = MetricKnowledge(
        id="shop.sales.amount",
        name="amount",
        label="Revenue",
        table="shop.sales",
        aggregation="sum",
        target_column="amount",
        time_column=None,
        filters=[{"column": "is_test", "op": "=", "value": "N"}],
        unverified="temporarily unavailable",
    )
    proposal = metric.model_copy(update={"aggregation": "count", "filters": []})
    snapshot = KnowledgeSnapshot(
        project_id="alpha",
        version=1,
        created_at=now,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=table,
                source_id="fixture",
                database=table.split(".")[0],
                name=table.split(".")[1],
                columns=[
                    ColumnKnowledge(name="amount", type="double"),
                    ColumnKnowledge(name="is_test", type="string"),
                ],
            )
            for table in ("shop.sales", "private.payroll")
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[
            metric.model_copy(update={"proposed": proposal}),
            metric.model_copy(update={"id": "private.payroll.amount", "table": "private.payroll"}),
        ],
    )
    for number in (1, 2):
        selected = (
            snapshot
            if number == 1
            else snapshot.model_copy(update={"version": 2, "metrics": [proposal]})
        )
        version = KnowledgeVersion(
            project_id="alpha",
            version=number,
            created_at=now,
            origin="fixture",
            applied="approved" if number == 1 else "automatic",
            status="published" if number == 1 else "candidate",
            snapshot_key=f"snapshot-{number}",
            ontology_key=f"ontology-{number}",
            mapping_key=f"mapping-{number}",
            tables=2,
            joins=0,
            metrics=len(selected.metrics),
            valid_metrics=len(selected.metrics),
        )
        api_app.state.artifacts.put_json(version.snapshot_key, selected.model_dump_json())
        api_app.state.knowledge.put_version(version)
        if number == 1:
            api_app.state.knowledge.activate(version, None)
    return api_app


def read(app, use, user="alice"):
    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {user}"},
        ) as client:
            return await use(KnoriaApi(client))

    return asyncio.run(scenario())


def test_full_metric_keeps_filters_and_distinguishes_active_and_candidate_knowledge(known):
    active = read(known, lambda api: definition(api, "alpha", "shop.sales.amount", None))
    assert active["definition"]["aggregation"] == "sum"
    assert active["definition"]["filters"] == [{"column": "is_test", "op": "=", "value": "N"}]
    assert "proposed" not in active["definition"]
    assert active["knowledge_version"] == 1 and active["selection"] == "active"
    assert active["applied"] == "approved"
    candidate = read(known, lambda api: definition(api, "alpha", "shop.sales.amount", 2))
    assert candidate["definition"]["aggregation"] == "count"
    assert candidate["knowledge_status"] == "candidate"
    assert candidate["selection"] == "explicit_version"
    assert known.state.knowledge.active("alpha").version == 1


def test_context_tool_uses_explicit_version_and_current_scope(known):
    view = read(known, lambda api: source_context(api, "alpha", 2, 0, 10), "limited")
    assert view["knowledge_version"] == 2
    assert view["knowledge_status"] == "candidate"
    assert view["selection"] == "explicit_version"
    assert view["tables"] == [] and view["terms"] == []
    assert "private.payroll" not in str(view)
    with pytest.raises(ApiError):
        read(known, lambda api: source_context(api, "alpha", None, 0, 10), "bob")


def test_context_read_is_available_in_the_private_bridge_without_context_writer_state(known):
    from knoria_api.auth import Principal
    from knoria_api.mcp_bridge import project_client

    del known.state.source_context
    del known.state.source_context_records
    del known.state.source_context_starter

    async def scenario():
        async with project_client(
            known, Principal(sub="limited", username="limited"), "alpha"
        ) as client:
            view = await client.call("get_source_context", version=2)
            assert view["knowledge_version"] == 2
            assert view["tables"] == []
            assert "private.payroll" not in str(view)

    asyncio.run(scenario())


def test_knowledge_tools_and_versions_obey_table_scope_and_preserve_unverified_status(known):
    found = read(known, lambda api: metrics(api, "alpha", None, "Revenue", 0, 10), "limited")
    assert [m["id"] for m in found["metrics"]] == ["shop.sales.amount"]
    assert found["metrics"][0]["unverified"] == "temporarily unavailable"
    tables = read(known, lambda api: describe(api, "alpha", None, None, 0, 1), "limited")
    assert [table["id"] for table in tables["tables"]] == ["shop.sales"]
    with pytest.raises(ToolError, match="not available"):
        read(known, lambda api: definition(api, "alpha", "private.payroll.amount", None), "limited")
    with pytest.raises(ApiError) as denied:
        read(known, lambda api: definition(api, "alpha", "shop.sales.amount", 1), "bob")
    assert denied.value.status == 404

    async def versions(api):
        result = await build_server(api).call_tool(
            "list_knowledge_versions", {"project_id": "alpha"}
        )
        return result.structured_content

    versions = read(known, versions, "limited")["versions"]
    assert [v["version"] for v in versions] == [2, 1]
    assert all(v["tables"] == 1 for v in versions)
    assert all("snapshot_key" not in v and "mapping_key" not in v for v in versions)
