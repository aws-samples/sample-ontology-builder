"""A scoped person's SQL runs in a session the engine holds to their tables: the policy
names theirs alone (and what the rules they cannot see read), it goes with the query
to the worker, and to AWS as the session's; a scope too fine for it is refused before
any query, coded; a source the engine cannot hold is the firewall's alone."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from adapters.execution import analysis as execution_analysis
from adapters.warehouse import athena_glue as glue_access
from application.projects.source_store import CaptureSummary, Source
from application.questions.question_runner import QuestionRunner
from core.query.firewall import DataScope, Refused
from core.sources import scope_policy
from core.sources.athena_glue import AthenaGlueConfig
from core.sources.catalog import Catalog, Column, Table

NOW = datetime.now(UTC)
CONFIG = AthenaGlueConfig(
    role_arn="arn:aws:iam::210987654321:role/Customer",
    region="ap-northeast-2",
    databases=["dw"],
    output_location="s3://customer-results/athena/",
)


def source(**config):
    return Source(
        id="source-0000000000w1",
        project_id="project-0000000000p1",
        kind="athena_glue",
        name="dw",
        config=CONFIG.model_copy(update=config),
        created_at=NOW,
        updated_at=NOW,
        capture=CaptureSummary(captured_at=NOW, table_count=2, catalog_key="catalog.json"),
    )


CATALOG = Catalog(
    captured_at=NOW,
    databases=["dw"],
    tables=[
        Table(
            database="dw",
            name=n,
            location=f"s3://lake/dw/{n}/",
            columns=[Column(name="x", type="int")],
        )
        for n in ("sales", "salaries")
    ],
)


def runner(found, catalog=CATALOG):
    ran: list[tuple[str, str | None]] = []

    def scoped(source, policy, asked=None):
        return lambda sql: ran.append((sql, policy))

    held = SimpleNamespace(
        sources=SimpleNamespace(get=lambda *_: found),
        query_factory=lambda *_: lambda sql: ran.append((sql, None)),
        scoped_query=scoped,
        artifacts=SimpleNamespace(get_json=lambda key: catalog.model_dump_json()),
        _places={},
    )
    held._scope_policy = lambda *a: QuestionRunner._scope_policy(held, *a)
    held._located = lambda *a: QuestionRunner._located(held, *a)
    held._csv_policy = lambda *a: QuestionRunner._csv_policy(held, *a)
    held._copy_policy = lambda *a: QuestionRunner._copy_policy(held, *a)
    held.policy_for = lambda *a: QuestionRunner.policy_for(held, *a)
    return held, ran


def snapshot():
    from test_query_semantics import column, table
    from test_query_semantics import snapshot as made

    return made(
        [
            table(f"dw.{n}", [column("x", "int", "measure")]).model_copy(
                update={"source_id": "source-0000000000w1"}
            )
            for n in ("sales", "salaries")
        ]
    )


@pytest.fixture(autouse=True)
def semantics_path(monkeypatch):
    import sys
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "core/tests"))
    del sys


def test_a_scoped_person_s_query_runs_in_a_session_held_to_their_tables():
    held, ran = runner(source())
    scope = DataScope(tables=frozenset({"dw.sales"}))

    QuestionRunner.sql_runner(held, "p", snapshot(), scope)("dw.sales", "SELECT x FROM dw.sales")

    [(_, policy)] = ran
    granted = json.loads(policy)
    tables = [
        r for s in granted["Statement"] if "glue:GetTable" in s["Action"] for r in s["Resource"]
    ]
    assert "arn:aws:glue:ap-northeast-2:210987654321:table/dw/sales" in tables
    assert not [r for r in tables if "salaries" in r or r.endswith("/*")]


def test_a_row_rule_is_held_by_a_table_the_person_may_not_read_themselves():
    # They may read sales alone, and of them store 1's: a store's row says whose a sale is,
    # and it is read for that rule, by no SQL written for them.
    from test_query_semantics import column, join, table
    from test_query_semantics import snapshot as made

    from core.query.firewall import visible
    from core.query.row_scope import RowScope

    whole = made(
        [
            table("dw.sales", [column("x", "int", "measure"), column("till", "int", "identifier")]),
            table(
                "dw.tills",
                [column("till", "int", "identifier"), column("store", "int", "identifier")],
                role="dimension",
            ),
            table("dw.salaries", [column("x", "int", "measure")]),
        ],
        [join("dw.sales", "dw.tills", ("till", "till"))],
    )
    whole = whole.model_copy(
        update={
            "tables": [
                t.model_copy(update={"source_id": "source-0000000000w1"}) for t in whole.tables
            ]
        }
    )
    catalog = CATALOG.model_copy(
        update={
            "tables": [
                *CATALOG.tables,
                Table(database="dw", name="tills", location="s3://lake/dw/tills/", columns=[]),
            ]
        }
    )
    held, ran = runner(source(), catalog)
    scope = DataScope(
        tables=frozenset({"dw.sales"}),
        rows=(RowScope(values=frozenset({"1"}), table="dw.tills", column="store"),),
    )
    run = QuestionRunner.sql_runner(held, "p", visible(whole, scope), scope)

    run("dw.sales", "SELECT x FROM dw.sales")

    [(sql, policy)] = ran
    assert '"dw"."tills"' in sql and "IN ('1')" in sql
    assert "table/dw/tills" in policy and "table/dw/sales" in policy
    assert "salaries" not in policy
    with pytest.raises(Refused):
        run("dw.sales", "SELECT till FROM dw.tills")
    assert len(ran) == 1


def test_a_table_read_twice_runs_as_the_kept_rows_in_both_places():
    """A sale that corrects an earlier one, in SQL written for a person kept to store 1: what runs
    names the sales twice, and each time as theirs alone."""
    import sqlglot
    from sqlglot import exp
    from test_query_semantics import column, join, table
    from test_query_semantics import snapshot as made

    from core.query.firewall import visible
    from core.query.row_scope import RowScope

    of = ("sale", "corrects", "till")
    whole = made(
        [
            table("dw.sales", [column(c, "int", "identifier") for c in of]),
            table("dw.tills", [column(c, "int", "identifier") for c in ("till", "store")]),
        ],
        [
            join("dw.sales", "dw.tills", ("till", "till")),
            join("dw.sales", "dw.sales", ("corrects", "sale")),
        ],
    )
    there = {"source_id": "source-0000000000w1"}
    whole = whole.model_copy(update={"tables": [t.model_copy(update=there) for t in whole.tables]})
    held, ran = runner(source())
    scope = DataScope(rows=(RowScope(values=frozenset({"1"}), table="dw.tills", column="store"),))
    run = QuestionRunner.sql_runner(held, "p", visible(whole, scope), scope)

    run("dw.sales", "SELECT a.sale FROM dw.sales a JOIN dw.sales b ON a.corrects = b.sale")

    [(sql, _)] = ran
    read = [*sqlglot.parse_one(sql, dialect="trino").find_all(exp.Table)]
    assert sorted(t.name for t in read) == ["sales", "sales", "tills", "tills"]
    for sales in (t for t in read if t.name == "sales"):
        kept = sales.find_ancestor(exp.Select).args["where"].sql(dialect="trino")
        assert kept.startswith('WHERE "till" IN (SELECT') and "IN ('1')" in kept


def test_a_person_with_no_table_scope_runs_as_before():
    held, ran = runner(source())

    QuestionRunner.sql_runner(held, "p", snapshot(), DataScope())(
        "dw.sales", "SELECT x FROM dw.sales"
    )

    assert ran == [("SELECT x FROM dw.sales", None)]


def test_a_scope_the_engine_cannot_hold_is_refused_by_its_code_before_any_query():
    many = Catalog(
        captured_at=NOW,
        databases=["dw"],
        tables=[
            Table(database="dw", name=f"t{i:03d}", location=f"s3://lake/dw/t{i:03d}/", columns=[])
            for i in range(80)
        ]
        + CATALOG.tables,
    )
    held, ran = runner(source(), many)
    readable = frozenset({"dw.sales", *(f"dw.t{i:03d}" for i in range(79))})

    with pytest.raises(Refused, match=r"scope\.policy_too_large"):
        QuestionRunner.sql_runner(held, "p", snapshot(), DataScope(tables=readable))(
            "dw.sales", "SELECT x FROM dw.sales"
        )
    assert ran == []


def test_a_source_glue_does_not_guard_is_the_firewall_s_alone(caplog):
    import logging

    caplog.set_level(logging.INFO, logger="application.questions.scoped_sql")
    held, ran = runner(source(connection="jdbc"))

    QuestionRunner.sql_runner(held, "p", snapshot(), DataScope(tables=frozenset({"dw.sales"})))(
        "dw.sales", "SELECT x FROM dw.sales"
    )

    assert ran == [("SELECT x FROM dw.sales", None)]
    assert "scope.engine_unenforced source_kind=jdbc" in caplog.text


def test_the_policy_goes_with_the_query_to_the_worker_and_to_aws(monkeypatch):
    sent = {}
    monkeypatch.setattr(
        execution_analysis.lambdas,
        "call",
        lambda name, event, **_: (
            sent.update(event) or {"columns": [], "rows": [], "scanned_bytes": 0}
        ),
    )
    execution_analysis.worker_scoped_query("worker")(source(), '{"Version":"2012-10-17"}')(
        "SELECT 1"
    )
    assert sent["policy"] == '{"Version":"2012-10-17"}'

    asked = {}

    class Sts:
        def assume_role(self, **request):
            asked.update(request)
            return {
                "Credentials": {"AccessKeyId": "a", "SecretAccessKey": "b", "SessionToken": "c"},
                "PackedPolicySize": 12,
            }

    monkeypatch.setattr(glue_access.boto3, "client", lambda *a, **k: Sts())
    glue_access.assume(CONFIG, "project-0000000000p1", '{"Version":"2012-10-17"}')
    assert asked["Policy"] == '{"Version":"2012-10-17"}'
    asked.clear()
    glue_access.assume(CONFIG, "project-0000000000p1")
    assert "Policy" not in asked  # a person with no scope: the role's session as before


def test_the_policy_only_names_tables_the_source_holds():
    policy = json.loads(
        scope_policy.session_policy(
            account="210987654321",
            region="ap-northeast-2",
            workgroup="primary",
            output_location="s3://r/",
            readable={"dw.sales", "other.table"},
            known=[scope_policy.Located("dw", "sales", "s3://lake/dw/sales/")],
        )
    )
    assert "other" not in json.dumps(policy)


def test_the_owner_is_told_whether_the_engine_holds_the_scope_they_set(app, client, as_user):
    from application.projects.repository import Role

    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    connected = client.post(
        f"/projects/{project}/sources",
        json={
            "name": "DW",
            "config": {
                "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
                "region": "ap-northeast-2",
                "databases": ["game_dw"],
                "output_location": "s3://results/athena/",
            },
        },
        headers=as_user("alice"),
    ).json()
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    tables = app.state.question_runner.snapshot(project).tables

    said = client.put(
        f"/projects/{project}/members/vera/scope",
        json={"tables": [tables[0].id], "denied_columns": []},
        headers=as_user("alice"),
    ).json()

    assert said["engine"] == {connected["id"]: "held"}


def test_a_scoped_member_s_csv_questions_are_read_as_the_csv_reader_held_to_the_policy(
    monkeypatch,
):
    from adapters.warehouse import source_access as warehouse_access
    from application.projects.source_store import CsvConfig
    from application.settings import get_settings

    monkeypatch.setenv(
        "KNORIA_CSV_SCOPED_READER_ROLE_ARN", "arn:aws:iam::123456789012:role/CsvScopedReader"
    )
    monkeypatch.setenv("KNORIA_CSV_QUERY_OUTPUT", "s3://lake/athena-results/")
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    get_settings.cache_clear()
    csv = source().model_copy(
        update={"kind": "csv_upload", "config": CsvConfig(glue_database="dw", tables=[])}
    )
    held, ran = runner(csv)

    QuestionRunner.sql_runner(held, "p", snapshot(), DataScope(tables=frozenset({"dw.sales"})))(
        "dw.sales", "SELECT x FROM dw.sales"
    )
    [(_, policy)] = ran
    assert ":123456789012:table/dw/sales" in policy and "salaries" not in policy
    assert "arn:aws:s3:::lake/athena-results/project-0000000000p1/*" in policy

    asked = {}

    class Sts:
        def assume_role(self, **request):
            asked.update(request)
            return {
                "Credentials": {"AccessKeyId": "a", "SecretAccessKey": "b", "SessionToken": "c"}
            }

    monkeypatch.setattr(warehouse_access.boto3, "client", lambda *a, **k: Sts())
    warehouse_access.session_for(csv, policy)
    assert asked["RoleArn"].endswith(":role/CsvScopedReader") and asked["Policy"] == policy
    get_settings.cache_clear()


def test_the_scope_probe_reads_inside_and_is_refused_outside_saying_what_aws_took(monkeypatch):
    from application.settings import get_settings
    from core.analysis.athena import QueryFailed, QueryResult
    from knoria_worker import analysis_worker

    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    get_settings.cache_clear()
    held, _ = runner(source())
    monkeypatch.setattr(analysis_worker, "_questions", lambda: held)
    asked = {}

    class Sts:
        def assume_role(self, **request):
            asked.update(request)
            return {
                "Credentials": {"AccessKeyId": "a", "SecretAccessKey": "b", "SessionToken": "c"},
                "PackedPolicySize": 31,
            }

    monkeypatch.setattr(analysis_worker.boto3, "client", lambda *a, **k: Sts())

    def query(session, target, sql, **_):
        if "salaries" in sql:
            raise QueryFailed("AccessDeniedException: glue:GetTable")
        return QueryResult(["_col0"], [["1"]], 0)

    monkeypatch.setattr(analysis_worker, "run_query", query)
    monkeypatch.setattr(analysis_worker, "target_for", lambda *a: None)

    said = analysis_worker._scope_probe(
        {"project_id": "p", "source_id": "s", "inside": "dw.sales", "outside": "dw.salaries"}
    )

    assert said["packed_percent"] == 31 and said["inside"] == "read"
    assert said["outside"].startswith("refused: AccessDenied")
    assert "salaries" not in asked["Policy"]
    get_settings.cache_clear()


PARTITIONED = Catalog(
    captured_at=NOW,
    databases=["kcopy_i1"],
    tables=[
        Table(
            database="kcopy_i1",
            name=n,
            location=f"s3://copies/i1/lake/{n}/",
            columns=[Column(name="x", type="int")],
            partition_keys=[Column(name="base_dt", type="string")],
        )
        for n in ("sales", "salaries")
    ],
)


def test_the_scope_probe_reads_a_partition_named_by_its_values_as_the_copy_reader(
    monkeypatch,
):
    """A query naming a partition's values is read by glue:GetPartition; the
    probe asks one, as a scoped person's would be, on a copied warehouse too."""
    from application.projects.source_store import WarehouseCopyConfig
    from application.settings import get_settings
    from core.analysis.athena import QueryFailed, QueryResult
    from knoria_worker import analysis_worker

    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    reader = "arn:aws:iam::123456789012:role/CopyScopedReader"
    monkeypatch.setenv("KNORIA_COPY_SCOPED_READER_ROLE_ARN", reader)
    monkeypatch.setenv("KNORIA_COPIES_BUCKET", "copies")
    get_settings.cache_clear()
    copied = source().model_copy(
        update={
            "kind": "warehouse_copy",
            "config": WarehouseCopyConfig(import_id="i1", glue_database="kcopy_i1"),
        }
    )
    held, _ = runner(copied, PARTITIONED)
    monkeypatch.setattr(analysis_worker, "_questions", lambda: held)
    asked = {}

    class Sts:
        def assume_role(self, **request):
            asked.update(request)
            return {
                "Credentials": {"AccessKeyId": "a", "SecretAccessKey": "b", "SessionToken": "c"},
                "PackedPolicySize": 33,
            }

    monkeypatch.setattr(analysis_worker.boto3, "client", lambda *a, **k: Sts())
    ran = []

    def query(session, target, sql, **_):
        ran.append(sql)
        if "WHERE" in sql:
            raise QueryFailed("not authorized to perform: glue:GetPartition")
        if "salaries" in sql:
            raise QueryFailed("AccessDeniedException: glue:GetTable")
        return QueryResult(["_col0"], [["1"]], 0)

    monkeypatch.setattr(analysis_worker, "run_query", query)
    monkeypatch.setattr(analysis_worker, "target_for", lambda *a: None)

    said = analysis_worker._scope_probe(
        {
            "project_id": "p",
            "source_id": "s",
            "inside": "kcopy_i1.sales",
            "outside": "kcopy_i1.salaries",
            "partition": {"base_dt": "2026-10-01"},
        }
    )

    assert asked["RoleArn"] == reader and "ExternalId" not in asked
    assert "kcopy_i1" in asked["Policy"] and said["packed_percent"] == 33
    assert said["inside"] == "read" and said["outside"].startswith("refused")
    assert said["inside_partition"].startswith("refused: not authorized")
    assert """WHERE "base_dt" = '2026-10-01'""" in ran[-1]
    get_settings.cache_clear()


def test_the_scope_probe_is_an_operator_s_alone_no_api_path_asks_for_it(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "adapters/tests"))
    from code_paths import sources

    from knoria_worker import analysis_worker, operator_worker

    named = {where for f, where in sources() if "scope_probe" in f.read_text()}
    assert named == {
        "knoria_worker/analysis_worker.py",  # Shared implementation.
        "knoria_worker/operator_worker.py",  # Operator-only entrypoint.
    }
    assert "scope_probe" not in analysis_worker.ACTIONS
    assert "scope_probe" in operator_worker.ACTIONS
    # The API's one worker event for a source: a query, whatever it is asked.
    sent = {}
    monkeypatch.setattr(
        execution_analysis.lambdas,
        "call",
        lambda name, event, **_: (
            sent.update(event) or {"columns": [], "rows": [], "scanned_bytes": 0}
        ),
    )
    execution_analysis.worker_query("worker")(source(), lambda _: None)("SELECT 1")
    assert sent["action"] == "source_query"


def test_the_owner_sees_whether_the_engine_holds_each_member_s_scope_where_scopes_are_kept(
    app, client, as_user
):
    from application.projects.repository import Role
    from core.query.firewall import DataScope

    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    connected = client.post(
        f"/projects/{project}/sources",
        json={
            "name": "DW",
            "config": {
                "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
                "region": "ap-northeast-2",
                "databases": ["game_dw"],
                "output_location": "s3://results/athena/",
            },
        },
        headers=as_user("alice"),
    ).json()
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    first = app.state.question_runner.snapshot(project).tables[0].id
    app.state.projects.set_scope(project, "vera", DataScope(tables=frozenset({first})))

    listed = client.get(f"/projects/{project}/members", headers=as_user("alice")).json()
    vera = next(m for m in listed["members"] if m["sub"] == "vera")

    assert vera["engine"] == {connected["id"]: "held"}


def test_a_table_the_engine_says_is_not_there_under_a_scope_is_out_of_the_person_s_scope():
    """Athena says a table outside the session's policy does not exist (the scope
    probe: TABLE_NOT_FOUND). Told so, the person would read that the table is gone;
    it is theirs not to read, and said so by its code."""
    from core.analysis.athena import QueryFailed

    held, _ = runner(source())

    def refused(source, policy, asked=None):
        def query(sql):
            raise QueryFailed(
                "TABLE_NOT_FOUND: line 1:15: Table 'awsdatacatalog.dw.salaries' does not exist"
            )

        return query

    held.scoped_query = refused
    run = QuestionRunner.sql_runner(
        held, "p", snapshot(), DataScope(tables=frozenset({"dw.sales"}))
    )
    with pytest.raises(
        Refused, match=r"^\[source\.out_of_scope\] 읽을 수 있는 범위 밖의 테이블입니다"
    ):
        run("dw.sales", "SELECT x FROM dw.sales")


def _not_there(table):
    from core.analysis.athena import QueryFailed

    def made(*_args, **_kwargs):
        def query(sql):
            raise QueryFailed(
                f"TABLE_NOT_FOUND: line 1:15: Table 'awsdatacatalog.{table}' does not exist"
            )

        return query

    return made


def test_a_table_in_the_person_s_scope_that_is_not_there_is_said_missing_not_out_of_scope():
    """Only a table outside what the session's policy was built from is out of scope: one
    inside it that Athena cannot find is missing (or the catalog is stale), and says so."""
    from core.analysis.athena import QueryFailed

    held, _ = runner(source())
    held.scoped_query = _not_there("dw.sales")
    run = QuestionRunner.sql_runner(
        held, "p", snapshot(), DataScope(tables=frozenset({"dw.sales"}))
    )
    with pytest.raises(QueryFailed) as raised:
        run("dw.sales", "SELECT x FROM dw.sales")
    assert not isinstance(raised.value, Refused) and "TABLE_NOT_FOUND" in str(raised.value)


def test_an_owner_s_missing_table_is_missing():
    from core.analysis.athena import QueryFailed

    held, _ = runner(source())
    held.query_factory = _not_there("dw.salaries")
    run = QuestionRunner.sql_runner(held, "p", snapshot())
    with pytest.raises(QueryFailed) as raised:
        run("dw.sales", "SELECT x FROM dw.sales")
    assert "source.out_of_scope" not in str(raised.value)


def test_a_refusal_that_names_no_table_is_left_as_it_came():
    from core.analysis.athena import QueryFailed

    held, _ = runner(source())

    def vague(*_args, **_kwargs):
        def query(sql):
            raise QueryFailed("TABLE_NOT_FOUND")

        return query

    held.scoped_query = vague
    run = QuestionRunner.sql_runner(
        held, "p", snapshot(), DataScope(tables=frozenset({"dw.sales"}))
    )
    with pytest.raises(QueryFailed) as raised:
        run("dw.sales", "SELECT x FROM dw.sales")
    assert "source.out_of_scope" not in str(raised.value)


def test_current_account_scope_keeps_engine_restrictions(monkeypatch):
    from application.questions import scoped_sql
    from application.settings import Settings

    settings = Settings(
        auth_mode="dev",
        current_account_scoped_reader_role_arn="arn:aws:iam::123456789012:role/LocalReader",
    )
    monkeypatch.setattr(scoped_sql, "get_settings", lambda: settings)
    found = source(account_mode="current", role_arn="")
    held, _ = runner(found)
    policy = held.policy_for(found, {"dw.sales"})
    assert "123456789012" in policy and "table/dw/sales" in policy
    assert "salaries" not in policy
    settings.current_account_scoped_reader_role_arn = ""
    with pytest.raises(scope_policy.PolicyRefused, match=r"scope\.reader_missing"):
        held.policy_for(found, {"dw.sales"})
    # Changing only the display label must not bypass Glue scope enforcement.
    found.config.connection = "connector"
    with pytest.raises(scope_policy.PolicyRefused):
        held.policy_for(found, {"dw.sales"})
    found.config.catalog = "postgres"
    assert held.policy_for(found, {"dw.sales"}) is None
