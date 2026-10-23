"""What the API Lambda answers stays under what a Lambda may post (6 MB), however large the
project: 2026-10-11 a project of 202 tables, about a thousand metrics and three languages
had knowledge of 6.8 MB, 7.5 MB as the Lambda answered it, and its screen could not load
it (the runtime's 413). The screen and MCP read it by /knowledge/pages, a source's runs a
page of them at a time; anything else that nears the limit is logged, and one past it
answered as an error that says so."""

import asyncio
import base64
import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from mangum import Mangum
from mcp_contract import data
from mcp_contract import knowledge as knowledge_tools
from mcp_contract.api import KnoriaApi

from application.analysis.analysis_store import AnalysisRun, TableResult
from application.knowledge.knowledge_store import KnowledgeVersion, version_prefix
from application.projects.access import Role
from core.knowledge.model import KnowledgeSnapshot

TABLES, COLUMNS, METRICS = 200, 14, 1_000
# Below the limit by a margin: a page that grows a little still goes.
MARGIN = 5_000_000


def _forms(label: str, description: str) -> dict:
    return {
        lang: {
            "label": f"{label} ({lang})",
            "description": f"{description} [{lang}]",
            "synonyms": [f"{label} {lang} 하나", f"{label} {lang} 둘"],
            "origin": "generated",
            "basis": "0" * 16,
        }
        for lang in ("en", "ja")
    }


def large_snapshot(project_id: str) -> KnowledgeSnapshot:
    """Synthetic knowledge of the 2026-10-11 project's shape and size (its words made up)."""
    words = "이 컬럼은 하루 단위로 집계한 사용자 활동 기록의 값을 담고 있습니다"
    tables, metrics = [], []
    for t in range(TABLES):
        table_id = f"game_dw.events_{t:03d}"
        columns = [
            {
                "name": f"col_{c:02d}",
                "type": "string" if c % 3 else "bigint",
                "label": f"항목 {t}-{c}",
                "description": f"{words} ({t}, {c})",
                "source_description": f"원본 설명 {words[:20]} {c}",
                "role": "code" if c % 4 == 0 else "attribute",
                "synonyms": [f"항목{c}", f"필드{c}"],
                "values": [f"값{v:02d}" for v in range(10)],
                "i18n": _forms(f"항목 {t}-{c}", f"{words} ({t}, {c})"),
            }
            for c in range(COLUMNS)
        ]
        tables.append(
            {
                "id": table_id,
                "source_id": "source-000000000001",
                "database": "game_dw",
                "name": f"events_{t:03d}",
                "label": f"이벤트 {t}",
                "description": f"{words} 표 {t}",
                "role": "event",
                "grain": "하루 한 사용자",
                "columns": columns,
                "i18n": _forms(f"이벤트 {t}", f"{words} 표 {t}"),
            }
        )
    for m in range(METRICS):
        table_id = f"game_dw.events_{m % TABLES:03d}"
        metrics.append(
            {
                "id": f"{table_id}.metric_{m:04d}",
                "name": f"metric_{m:04d}",
                "label": f"지표 {m}",
                "description": f"{words} 지표 {m}",
                "synonyms": [f"지표{m}", f"수치{m}"],
                "table": table_id,
                "aggregation": "sum",
                "target_column": "col_00",
                "filters": [{"column": "col_01", "op": "=", "value": "값01"}],
                "time_column": None,
                "i18n": _forms(f"지표 {m}", f"{words} 지표 {m}"),
            }
        )
    pairs = [
        {
            "metrics": [metrics[2 * p]["id"], metrics[2 * p + 1]["id"]],
            "days": [
                {"day": f"2026-{d // 28 + 1:02d}-{d % 28 + 1:02d}", "values": [d, d + p]}
                for d in range(165)
            ],
            "agree": False,
        }
        for p in range(230)
    ]
    domains = [
        {
            "id": f"game_dw.events_{d:03d}.col_00",
            "table": f"game_dw.events_{d:03d}",
            "code_column": "col_00",
            "label_column": "col_01",
            "values": {f"C{v:04d}": f"코드 이름 {v}" for v in range(300)},
        }
        for d in range(50)
    ]
    joins = [
        {
            "id": f"j{j}",
            "child_table": f"game_dw.events_{j % TABLES:03d}",
            "parent_table": f"game_dw.events_{(j + 1) % TABLES:03d}",
            "pairs": [["col_00", "col_00"]],
            "cardinality": "N:1",
            "inner_safe": True,
        }
        for j in range(700)
    ]
    return KnowledgeSnapshot.model_validate(
        {
            "schema_version": 2,
            "project_id": project_id,
            "version": 1,
            "created_at": datetime.now(UTC).isoformat(),
            "analysis_runs": ["run-1"],
            "tables": tables,
            "joins": joins,
            "code_domains": domains,
            "concepts": [],
            "metrics": metrics,
            "definition_pairs": pairs,
        }
    )


def keep(app, snapshot: KnowledgeSnapshot, replaces: int | None = None) -> None:
    """The snapshot as its project's active knowledge, as published (without its graph)."""
    prefix = version_prefix(snapshot.project_id, snapshot.version)
    version = KnowledgeVersion(
        project_id=snapshot.project_id,
        version=snapshot.version,
        created_at=snapshot.created_at,
        origin="analysis:run-1",
        applied="automatic",
        snapshot_key=f"{prefix}/snapshot.json",
        ontology_key=f"{prefix}/ontology.ttl",
        mapping_key=f"{prefix}/mapping.ttl",
        tables=len(snapshot.tables),
        joins=len(snapshot.joins),
        metrics=len(snapshot.metrics),
        valid_metrics=len(snapshot.metrics),
        schema_version=snapshot.schema_version,
    )
    app.state.artifacts.put_json(version.snapshot_key, snapshot.model_dump_json())
    app.state.knowledge.claim(version)
    app.state.knowledge.activate(version, replaces)


def event(path: str, sub: str, query: str = "") -> dict:
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": query,
        "headers": {"host": "example.com", "authorization": f"Bearer {sub}"},
        "requestContext": {
            "http": {"method": "GET", "path": path, "protocol": "HTTP/1.1", "sourceIp": "1.1.1.1"},
            "stage": "$default",
        },
        "isBase64Encoded": False,
    }


@pytest.fixture
def lambda_handler(monkeypatch):
    """The Lambda entry point's module (test_lambda_handler's setting)."""
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.delenv("KNORIA_TABLE_NAME", raising=False)
    monkeypatch.setenv("KNORIA_ORIGIN_CHECK", "off")
    from application.settings import get_settings

    get_settings.cache_clear()
    from knoria_api import lambda_handler

    yield lambda_handler
    get_settings.cache_clear()


@pytest.fixture
def lambda_app(app, lambda_handler, monkeypatch):
    """The test's app behind the Lambda handler, as deployed (Mangum, the /api prefix)."""
    monkeypatch.setattr(
        lambda_handler, "_app", Mangum(app, lifespan="off", api_gateway_base_path="/api")
    )
    return lambda_handler.handler


@pytest.fixture(scope="module")
def large():
    return large_snapshot("project-00000000001a")


@pytest.fixture
def project(app, client, as_user, large):
    project_id = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    keep(app, large.model_copy(update={"project_id": project_id}))
    return project_id


def read_pages(handler, project_id: str, sub: str, version: int | None = None) -> tuple[dict, list]:
    """The knowledge as the screen reads it (web lib/paged.ts): its pages, joined."""
    path = f"/api/projects/{project_id}/knowledge/pages"
    base = f"version={version}&" if version else ""
    responses, assembled, query = [], bytearray(), base
    while True:
        response = handler(event(path, sub, query), None)
        responses.append(response)
        assert response["statusCode"] == 200, response["body"][:300]
        page = json.loads(response["body"])
        if page["encoding"] == "json":
            return page["data"], responses
        assembled.extend(base64.b64decode(page["chunk"]))
        if page["next_offset"] is None:
            assert len(assembled) == page["total_bytes"]
            return json.loads(assembled), responses
        query = f"{base}offset={page['next_offset']}&revision={page['revision']}"


def test_the_synthetic_knowledge_is_as_large_as_the_project_that_failed(large):
    assert len(large.model_dump_json().encode()) > 6_500_000


def test_a_large_projects_knowledge_reaches_its_reader_whole_in_pages_under_the_limit(
    lambda_handler, lambda_app, project, large
):
    stored = json.loads(large.model_copy(update={"project_id": project}).model_dump_json())

    read, responses = read_pages(lambda_app, project, "alice")

    assert len(responses) > 1
    assert all(lambda_handler.posted_bytes(r) < MARGIN for r in responses)
    assert read["snapshot"] == stored
    assert read["version"]["version"] == 1
    # An earlier version is read so too.
    assert read_pages(lambda_app, project, "alice", version=1)[0] == read


def over_http(lambda_handler, lambda_app, sizes: list[int]) -> KnoriaApi:
    """An MCP client configured over HTTP (stdio), reaching the API as CloudFront does:
    each request a Lambda event, each answer as large as the handler posts it."""

    def in_own_loop(sent: dict) -> dict:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return lambda_app(sent, None)
        finally:
            loop.close()

    async def handle(request: httpx.Request) -> httpx.Response:
        sent = event("/api" + request.url.path, "alice", request.url.query.decode())
        # The handler runs its own event loop (Mangum), as a Lambda's does: in a thread.
        answered = await asyncio.to_thread(in_own_loop, sent)
        sizes.append(lambda_handler.posted_bytes(answered))
        return httpx.Response(
            answered["statusCode"],
            content=answered["body"].encode(),
            headers={"content-type": "application/json"},
        )

    return KnoriaApi(
        httpx.AsyncClient(base_url="http://knoria", transport=httpx.MockTransport(handle))
    )


def test_an_mcp_client_over_http_reads_a_large_projects_knowledge_in_pages_under_the_limit(
    lambda_handler, lambda_app, project, large, monkeypatch
):
    monkeypatch.setattr(data, "KNOWLEDGE_JOINED", data.Joined(most=2))  # none joined before
    sizes: list[int] = []
    api = over_http(lambda_handler, lambda_app, sizes)

    async def scenario():
        whole, selected = await knowledge_tools.snapshot(api, project, None)
        listed = await knowledge_tools.metrics(api, project, None, "", 0, 5)
        described = await knowledge_tools.describe(api, project, None, None, 0, 5)
        first = await data.read(api, project, "knowledge")
        return whole, selected, listed, described, first

    whole, selected, listed, described, first = asyncio.run(scenario())

    assert len(whole["tables"]) == TABLES and selected["knowledge_version"] == 1
    assert listed["totals"]["metrics"] == METRICS and len(listed["metrics"]) == 5
    assert described["knowledge_version"] == 1
    # The resource pages it again, by its own (MCP's) page size, of the same bytes.
    assert first["encoding"] == "base64-json" and first["total_bytes"] > 6_500_000
    assert max(sizes) < MARGIN
    # Read whole once (three pages); the tools after it are sent only the first page of
    # the bytes they were shown before (mcp_contract.data.KNOWLEDGE_JOINED), and a
    # pending-definitions read beside list_metrics.
    pages = [s for s in sizes if s > 1_000_000]
    assert len(pages) == 3 + 3


def test_a_member_kept_to_part_of_the_data_reads_only_that_part_in_pages(
    app, lambda_app, client, project, as_user
):
    alice = as_user("alice")
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    shown = "game_dw.events_007"
    client.put(f"/projects/{project}/members/vera/scope", json={"tables": [shown]}, headers=alice)

    read, _ = read_pages(lambda_app, project, "vera")

    assert [t["id"] for t in read["snapshot"]["tables"]] == [shown]
    assert {m["table"] for m in read["snapshot"]["metrics"]} == {shown}
    assert read["version"]["tables"] == 1


def test_a_page_of_knowledge_changed_since_its_first_is_refused(
    app, lambda_app, client, project, as_user, large
):
    path = f"/api/projects/{project}/knowledge/pages"
    first = json.loads(lambda_app(event(path, "alice"), None)["body"])
    # The knowledge changes between the reader's pages: a second version becomes active.
    keep(app, large.model_copy(update={"project_id": project, "version": 2, "tables": []}), 1)

    query = f"offset={first['next_offset']}&revision={first['revision']}"
    later = lambda_app(event(path, "alice", query), None)

    assert later["statusCode"] == 409


def test_a_response_past_the_limit_is_answered_as_an_error_and_logged(
    lambda_handler, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING, logger="knoria_api.lambda_handler")
    # A response as large as the whole knowledge was in one (before /pages): 7.5 MB.
    body = json.dumps({"snapshot": "매출" * 1_250_000}, ensure_ascii=False)
    monkeypatch.setattr(lambda_handler, "_app", lambda event, context: {"body": body})

    response = lambda_handler.handler(event("/api/health", "alice"), None)

    assert response["statusCode"] == 500
    assert "크기" in json.loads(response["body"])["detail"]
    assert "response.too_large" in caplog.text


def test_a_response_near_the_limit_goes_and_is_logged(lambda_handler, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="knoria_api.lambda_handler")
    body = json.dumps({"rows": "x" * (lambda_handler.NEAR + 1000)})
    monkeypatch.setattr(lambda_handler, "_app", lambda event, context: {"body": body})

    response = lambda_handler.handler(event("/api/health", "alice"), None)

    assert response == {"body": body}
    assert "response.large" in caplog.text


CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


def large_run(project_id: str, source_id: str, n: int) -> AnalysisRun:
    """A run as large as one may be kept (a DynamoDB item, at most 400 KB): many tables,
    each with why it failed."""
    return AnalysisRun(
        id=f"run-{n:04d}",
        project_id=project_id,
        source_id=source_id,
        catalog_key="catalog.json",
        status="succeeded",
        stage="publish",
        budget_bytes=1,
        table_count=1_400,
        tables=[
            TableResult(
                database="game_dw",
                table=f"events_{t:04d}",
                status="failed",
                scanned_bytes=0,
                error="HIVE_BAD_DATA: 읽지 못한 파일 " * 5,
            )
            for t in range(1_400)
        ],
        started_at=datetime(2026, 10, 1, tzinfo=UTC) + timedelta(hours=n),
        finished_at=datetime(2026, 10, 1, tzinfo=UTC) + timedelta(hours=n, minutes=5),
    )


def test_a_sources_runs_are_answered_a_page_at_a_time_however_many_it_has(
    app, client, as_user, lambda_handler, lambda_app
):
    project_id = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()["id"]
    run = large_run(project_id, source, 0)
    assert 350_000 < len(run.model_dump_json().encode()) < 400_000
    for n in range(1, 41):
        app.state.analyses.put(large_run(project_id, source, n))

    path = f"/api/projects/{project_id}/sources/{source}/analyses"
    seen, query, sizes = [], "", []
    while True:
        response = lambda_app(event(path, "alice", query), None)
        assert response["statusCode"] == 200, response["body"][:300]
        sizes.append(lambda_handler.posted_bytes(response))
        page = json.loads(response["body"])
        seen += [r["id"] for r in page["analyses"]]
        if page["next"] is None:
            break
        query = f"before={page['next']}"

    assert max(sizes) < MARGIN
    # Newest first, every run once: the one the source's connection ran (now), then the 40
    # put here, of earlier days.
    made = [f"run-{n:04d}" for n in range(40, 0, -1)]
    assert seen[1:] == made and len(set(seen)) == 41
    # One older than the first page is there by its id.
    old = lambda_app(event(f"{path}/run-0001", "alice"), None)
    assert old["statusCode"] == 200
