import pytest

from application.projects.access import Role

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "workgroup": "primary",
    "output_location": "s3://results/athena/",
}


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def create_source(client, project_id, as_user, user="alice"):
    return client.post(
        f"/projects/{project_id}/sources",
        json={"name": "게임 DW", "config": CONFIG},
        headers=as_user(user),
    )


def test_connection_test_lists_databases(client, project_id, as_user, connector, settings):
    response = client.post(
        f"/projects/{project_id}/sources/athena-glue/databases",
        json={"role_arn": CONFIG["role_arn"], "region": "ap-northeast-2"},
        headers=as_user("alice"),
    )

    assert response.json() == {
        "databases": ["game_dw", "game_meta"],
        "analysis_budget": {
            "bytes": settings.analysis_budget_bytes,
            "default_bytes": settings.analysis_budget_bytes,
            "is_default": True,
            "min_bytes": 10 * 1024**3,
            "max_bytes": 10 * 1024**4,
        },
        "can_manage_budget": True,
    }
    assert connector.sessions == [project_id]


def test_unreachable_source_is_a_readable_422(client, project_id, as_user, connector):
    connector.fail = True
    response = client.post(
        f"/projects/{project_id}/sources/athena-glue/databases",
        json={"role_arn": CONFIG["role_arn"], "region": "ap-northeast-2"},
        headers=as_user("alice"),
    )

    assert response.status_code == 422
    assert "AccessDenied" in response.json()["detail"]


def test_create_captures_and_stores_the_catalog(client, project_id, as_user):
    source = create_source(client, project_id, as_user).json()

    assert source["capture"]["table_count"] == 2
    assert client.get(f"/projects/{project_id}/sources", headers=as_user("alice")).json() == {
        "sources": [source]
    }
    catalog = client.get(
        f"/projects/{project_id}/sources/{source['id']}/catalog", headers=as_user("alice")
    ).json()
    assert [t["name"] for t in catalog["tables"]] == ["sales_txn", "user_mst"]


def test_a_source_that_cannot_be_captured_is_not_saved(client, project_id, as_user, connector):
    connector.fail = True

    assert create_source(client, project_id, as_user).status_code == 422
    assert client.get(f"/projects/{project_id}/sources", headers=as_user("alice")).json() == {
        "sources": []
    }


def test_recapture_picks_up_added_and_removed_tables(client, project_id, as_user, connector):
    source = create_source(client, project_id, as_user).json()
    connector.tables = ["sales_txn", "refund_txn", "country_bas"]

    updated = client.post(
        f"/projects/{project_id}/sources/{source['id']}/capture", headers=as_user("alice")
    ).json()

    assert updated["capture"]["table_count"] == 3
    assert updated["capture"]["catalog_key"] != source["capture"]["catalog_key"]


def test_failed_recapture_keeps_the_previous_catalog(client, project_id, as_user, connector):
    source = create_source(client, project_id, as_user).json()
    connector.fail = True

    response = client.post(
        f"/projects/{project_id}/sources/{source['id']}/capture", headers=as_user("alice")
    )

    assert response.status_code == 422
    kept = client.get(
        f"/projects/{project_id}/sources/{source['id']}", headers=as_user("alice")
    ).json()
    assert kept["capture"] == source["capture"]
    assert "AccessDenied" in kept["last_error"]


def test_viewers_read_but_cannot_connect(app, client, project_id, as_user):
    source = create_source(client, project_id, as_user).json()
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)

    assert client.get(f"/projects/{project_id}/sources", headers=as_user("vera")).status_code == 200
    assert create_source(client, project_id, as_user, user="vera").status_code == 403
    recapture = client.post(
        f"/projects/{project_id}/sources/{source['id']}/capture", headers=as_user("vera")
    )
    assert recapture.status_code == 403


def test_non_members_cannot_see_sources(client, project_id, as_user):
    create_source(client, project_id, as_user)

    assert client.get(f"/projects/{project_id}/sources", headers=as_user("bob")).status_code == 404
    assert create_source(client, project_id, as_user, user="bob").status_code == 404


def test_unknown_source_is_404(client, project_id, as_user):
    response = client.get(f"/projects/{project_id}/sources/source-x", headers=as_user("alice"))
    assert response.status_code == 404


def test_sample_reads_an_unanalysed_catalog_table_with_a_bounded_result(
    app, client, project_id, as_user, source_queries, monkeypatch
):
    from application.projects.table_samples import SAMPLE_SCAN_BYTES
    from core.analysis.athena import QueryResult

    monkeypatch.setattr(app.state.analysis_starter, "start", lambda *_: None)
    source = create_source(client, project_id, as_user).json()
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    source_queries.result = QueryResult(["guid"], [[str(i)] for i in range(101)], 1234)
    response = client.post(
        f"/projects/{project_id}/sources/{source['id']}/sample",
        json={
            "database": "game_dw",
            "table": "sales_txn",
            "sql": "SELECT guid FROM game_dw.sales_txn",
        },
        headers=as_user("vera"),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["rows"]) == 100 and result["truncated"]
    assert result["scanned_bytes"] == 1234
    assert "LIMIT 101" in source_queries.sql[-1]
    assert source_queries.limits[-1] == SAMPLE_SCAN_BYTES
    assert app.state.knowledge.active(project_id) is None


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM game_dw.sales_txn",
        "SELECT * FROM game_dw.sales_txn; DROP TABLE game_dw.sales_txn",
        "SELECT * FROM game_dw.user_mst",
        "SELECT * FROM other.game_dw.sales_txn",
        "SELECT * FROM game_dw.sales_txn JOIN game_dw.user_mst USING (guid)",
        "SELECT 1",
    ],
)
def test_sample_refuses_writes_and_reads_outside_the_selected_table(
    client, project_id, as_user, source_queries, sql
):
    source = create_source(client, project_id, as_user).json()
    source_queries.sql.clear()
    result = client.post(
        f"/projects/{project_id}/sources/{source['id']}/sample",
        json={"database": "game_dw", "table": "sales_txn", "sql": sql},
        headers=as_user("alice"),
    )
    assert result.status_code == 422, result.text
    assert source_queries.sql == []


def test_sample_keeps_the_catalog_whole_data_permission_boundary(
    app, client, project_id, as_user, source_queries
):
    from core.query.firewall import DataScope

    source = create_source(client, project_id, as_user).json()
    source_queries.sql.clear()
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    app.state.projects.set_scope(
        project_id,
        "vera",
        DataScope(
            denied_columns=frozenset({"game_dw.sales_txn.guid"}),
        ),
    )
    url = f"/projects/{project_id}/sources/{source['id']}/sample"
    body = {"database": "game_dw", "table": "sales_txn", "sql": "SELECT * FROM game_dw.sales_txn"}
    assert client.post(url, json=body, headers=as_user("vera")).status_code == 403
    assert client.post(url, json=body, headers=as_user("bob")).status_code == 404
    assert source_queries.sql == []


def test_a_table_bucket_source_queries_its_own_catalog(client, project_id, as_user, settings):
    from application.projects.source_access import target_for
    from application.projects.source_store import Source

    response = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "레이크", "config": CONFIG | {"table_bucket": "game-lake"}},
        headers=as_user("alice"),
    )
    source = Source.model_validate(response.json())
    assert source.config.table_bucket == "game-lake"
    assert target_for(source, settings).catalog == "s3tablescatalog/game-lake"


def test_a_catalog_made_in_athena_is_where_its_source_queries(
    client, project_id, as_user, settings
):
    from application.projects.source_access import target_for
    from application.projects.source_store import Source

    response = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "주문 DB", "config": CONFIG | {"catalog": "game_postgres"}},
        headers=as_user("alice"),
    )
    source = Source.model_validate(response.json())
    assert target_for(source, settings).catalog == "game_postgres"


def test_the_external_id_is_the_projects_and_editors_see_it(app, client, project_id, as_user):
    response = client.get(
        f"/projects/{project_id}/sources/athena-glue/trust", headers=as_user("alice")
    )
    assert response.json() == {"external_id": f"knoria-{project_id}", "worker_role_arn": None}
    app.state.projects.add_member(project_id, "bob", Role.VIEWER)
    viewer = client.get(f"/projects/{project_id}/sources/athena-glue/trust", headers=as_user("bob"))
    assert viewer.status_code == 403


def test_the_trust_names_the_deployed_worker_role(app, client, project_id, as_user):
    role = "arn:aws:iam::123456789012:role/Knoria-acme2-Worker"
    app.state.connection_settings = app.state.connection_settings.model_copy(
        update={"worker_role_arn": role}
    )
    response = client.get(
        f"/projects/{project_id}/sources/athena-glue/trust", headers=as_user("alice")
    )
    assert response.json() == {"external_id": f"knoria-{project_id}", "worker_role_arn": role}


def test_the_worker_reaches_the_customer_for_the_api(monkeypatch, connector):
    from adapters.execution import lambdas, source_catalog
    from knoria_api import sources

    calls = []

    def call(name, payload, **_):
        calls.append(payload)
        return source_catalog.connect(connector, payload)

    monkeypatch.setattr(lambdas, "call", call)
    remote = source_catalog.WorkerAthenaGlueConnector("worker")
    access = sources.AthenaGlueAccess(role_arn=CONFIG["role_arn"], region="ap-northeast-2")
    assert remote.list_databases(access, "p1") == ["game_dw", "game_meta"]
    config = sources.AthenaGlueConfig(**CONFIG)
    assert [t.name for t in remote.capture(config, "p1").tables] == ["sales_txn", "user_mst"]
    assert [c["op"] for c in calls] == ["list_databases", "capture"]

    connector.fail = True
    with pytest.raises(sources.SourceUnreachable, match="AccessDenied"):
        remote.list_databases(access, "p1")


def test_a_second_source_reading_the_same_database_is_refused_only_under_legacy_knowledge(
    app, client, project_id, as_user
):
    from datetime import UTC, datetime

    from application.knowledge.knowledge_store import load_snapshot, publish_version
    from core.knowledge.model import KnowledgeSnapshot, TableKnowledge

    first = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    assert first.status_code == 201
    active = app.state.knowledge.active(project_id)
    assert load_snapshot(app.state.artifacts, active).identifier_format == "scoped-v1"
    # A new project's first analysis is scoped: each source's tables have ids of their own,
    # so a second source reading the same database overwrites nothing.
    again = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW 2", "config": CONFIG},
        headers=as_user("alice"),
    )
    assert again.status_code == 201, again.text

    # Under legacy knowledge its tables would be the first source's tables by name: one
    # would overwrite the other.
    legacy = client.post("/projects", json={"name": "old"}, headers=as_user("alice")).json()["id"]
    source = app.state.sources.get(project_id, first.json()["id"])
    app.state.sources.put(source.model_copy(update={"project_id": legacy, "id": "source-old"}))
    database = CONFIG["databases"][0]
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        KnowledgeSnapshot(
            project_id=legacy,
            version=1,
            created_at=datetime.now(UTC),
            analysis_runs=[],
            tables=[
                TableKnowledge(
                    id=f"{database}.sales_txn",
                    source_id="source-old",
                    database=database,
                    name="sales_txn",
                    columns=[],
                )
            ],
            joins=[],
            code_domains=[],
            concepts=[],
            metrics=[],
        ),
        origin="seed",
        applied="approved",
        replaces=None,
    )
    refused = client.post(
        f"/projects/{legacy}/sources",
        json={"name": "DW 2", "config": CONFIG},
        headers=as_user("alice"),
    )
    assert refused.status_code == 409 and database in refused.json()["detail"]
