import pytest

from adapters.models.analysis import interpret_with_bedrock, read_references_with_bedrock
from adapters.warehouse.analysis import profile_source_table, source_query
from application.analysis.analysis import AlreadyRunning, InlineStarter, Pipeline, start_run
from application.settings import Settings
from knoria_api.app import create_app

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


@pytest.fixture
def source(client, project_id, as_user):
    return client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()


def analyses(client, source, as_user, user="alice"):
    return client.get(
        f"/projects/{source['project_id']}/sources/{source['id']}/analyses", headers=as_user(user)
    )


def test_connecting_a_source_starts_its_analysis(client, source, as_user, profiler):
    [run] = analyses(client, source, as_user).json()["analyses"]

    assert run["status"] == "succeeded"
    assert run["table_count"] == 2
    assert sorted(t["table"] for t in run["tables"]) == ["sales_txn", "user_mst"]
    assert run["scanned_bytes"] == 2_000
    assert sorted(profiler.calls) == ["sales_txn", "user_mst"]
    assert (run["interpreted"], run["metrics"]) == (2, 2)


def test_an_app_run_whole_has_references_read_unless_its_model_is_a_test_s_own_or_it_is_off(app):
    def reader(app):
        return app.state.analysis_starter._pipeline.references_fn

    assert reader(create_app(Settings(auth_mode="dev"))) is read_references_with_bedrock
    assert reader(create_app(Settings(auth_mode="dev", read_references=False))) is None
    assert reader(app) is None  # its tables are interpreted without a model


def test_each_table_interpreted_says_its_cost_by_the_model_that_read_it(
    app, client, project_id, as_user, monkeypatch
):
    from application.questions import cost_metrics

    said = []
    monkeypatch.setattr(
        cost_metrics,
        "spent",
        lambda tokens, model_id, engine: said.append((engine, model_id, tokens)),
    )
    pipeline = app.state.analysis_starter._pipeline
    interpreted = pipeline.interpret_fn

    def by_model(*args, **kwargs):
        found = interpreted(*args, **kwargs)
        update = {
            "model": "global.anthropic.claude-sonnet-5-5",
            "input_tokens": 7,
            "output_tokens": 3,
        }
        return found.model_copy(update=update)

    monkeypatch.setattr(pipeline, "interpret_fn", by_model)
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )

    assert said == 2 * [
        ("analysis", "global.anthropic.claude-sonnet-5-5", {"input": 7, "output": 3})
    ]


def test_an_analysis_says_what_each_stage_scanned(client, source, as_user):
    [run] = analyses(client, source, as_user).json()["analyses"]
    assert run["scanned_by_stage"]["profile"] == 2_000
    assert sum(run["scanned_by_stage"].values()) == run["scanned_bytes"]


def test_profiles_are_readable_per_table(client, source, as_user):
    [run] = analyses(client, source, as_user).json()["analyses"]
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses/{run['id']}"

    profile = client.get(f"{base}/profiles/game_dw/sales_txn", headers=as_user("alice")).json()
    assert (profile["table"], profile["status"], profile["sample_rows"]) == (
        "sales_txn",
        "profiled",
        10,
    )
    missing = client.get(f"{base}/profiles/game_dw/nope", headers=as_user("alice"))
    assert missing.status_code == 404


def test_a_failed_table_does_not_fail_the_run(client, project_id, as_user, profiler):
    profiler.fail = {"user_mst"}
    source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()

    [run] = analyses(client, source, as_user).json()["analyses"]
    assert run["status"] == "succeeded"
    assert {t["table"]: t["status"] for t in run["tables"]} == {
        "sales_txn": "profiled",
        "user_mst": "failed",
    }


def test_a_profile_refused_for_a_cause_outside_the_data_fails_the_run_and_publishes_nothing(
    app, client, project_id, as_user, profiler
):
    profiler.refuse = {"user_mst"}
    source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()

    [run] = analyses(client, source, as_user).json()["analyses"]
    assert run["status"] == "failed"
    assert "analysis.profiles_refused" in run["error"]
    assert "game_dw.user_mst (access.denied)" in run["error"]
    assert run["knowledge_version"] is None
    assert app.state.knowledge.list(project_id) == []


def test_a_table_read_in_part_for_the_data_s_own_cause_is_published_and_listed(
    app, client, project_id, as_user, profiler
):
    profiler.partial = {"user_mst"}
    source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()

    [run] = analyses(client, source, as_user).json()["analyses"]
    assert run["status"] == "succeeded"
    assert run["partial_tables"] == {"game_dw.user_mst": "HIVE_BAD_DATA: Malformed ORC file"}
    assert run["held_candidate"] == ""
    assert app.state.knowledge.active(project_id).version == run["knowledge_version"]


def test_a_first_version_with_a_table_not_read_waits_as_a_candidate_said_why(
    app, client, project_id, as_user, profiler
):
    profiler.fail = {"user_mst"}
    source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()

    [run] = analyses(client, source, as_user).json()["analyses"]
    assert run["status"] == "succeeded"
    assert run["held_candidate"].startswith("analysis.first_version_incomplete")
    assert app.state.knowledge.active(project_id) is None
    [version] = app.state.knowledge.list(project_id)
    assert (version.version, version.status) == (run["knowledge_version"], "candidate")


@pytest.mark.parametrize("settings", [Settings(auth_mode="dev", analysis_budget_bytes=1_000)])
def test_the_scan_budget_is_a_line_reported_not_a_stop(client, source, as_user):
    [run] = analyses(client, source, as_user).json()["analyses"]

    # Past the budget, every table is still read and the knowledge is published.
    assert sorted(t["status"] for t in run["tables"]) == ["profiled", "profiled"]
    assert run["scanned_bytes"] > run["budget_bytes"]
    assert run["status"] == "succeeded" and run["knowledge_version"] is not None


def test_rerun_on_request_and_one_at_a_time(app, client, source, as_user):
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    assert client.post(base, headers=as_user("alice")).status_code == 202
    assert len(analyses(client, source, as_user).json()["analyses"]) == 2

    class Never:
        def start(self, run):
            pass  # leaves the run "running"

    app.state.analysis_starter = Never()
    assert client.post(base, headers=as_user("alice")).status_code == 202
    assert client.post(base, headers=as_user("alice")).status_code == 409


def test_viewers_see_runs_but_cannot_start_one(app, client, source, as_user):
    from application.projects.access import Role

    app.state.projects.add_member(source["project_id"], "vera", Role.VIEWER)
    assert analyses(client, source, as_user, user="vera").status_code == 200
    started = client.post(
        f"/projects/{source['project_id']}/sources/{source['id']}/analyses", headers=as_user("vera")
    )
    assert started.status_code == 403


def test_pipeline_failure_is_recorded_on_the_run(app, source):
    pipeline = Pipeline(
        app.state.analyses,
        app.state.sources,
        app.state.artifacts,
        profile_fn=profile_source_table,
        query_factory=source_query,
        interpret_fn=interpret_with_bedrock,
    )
    # A stage of the whole run: a table's own stage failing fails that table alone
    # (test_analysis_progress.py).
    pipeline.profile_fn = app.state.analysis_starter._pipeline.profile_fn
    pipeline.link = lambda *_: (_ for _ in ()).throw(RuntimeError("athena exploded"))
    stored = app.state.sources.get(source["project_id"], source["id"])

    run = start_run(app.state.analyses, InlineStarter(pipeline), stored, 10**9)

    assert run.status == "failed"
    assert "athena exploded" in run.error
    with pytest.raises(AlreadyRunning):
        # A failed run does not block a new one; a running one does.
        app.state.analyses.put(run.model_copy(update={"status": "running"}))
        start_run(app.state.analyses, InlineStarter(pipeline), stored, 10**9)


def test_tables_done_are_counted_as_each_stage_ends(client, as_user):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    source = client.post(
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
    [run] = client.get(
        f"/projects/{project}/sources/{source['id']}/analyses", headers=as_user("alice")
    ).json()["analyses"]
    assert (run["profiled_done"], run["interpreted_done"]) == (2, 2)


def test_an_edit_a_reanalysis_could_not_apply_is_recorded_on_the_run(
    client, source, as_user, monkeypatch
):
    from application.analysis import analysis

    replayed = analysis.replay
    monkeypatch.setattr(
        analysis, "replay", lambda s: (replayed(s)[0], ["metric.update: 없는 지표 dw.gone"])
    )
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    assert latest["skipped_edits"] == ["metric.update: 없는 지표 dw.gone"]


@pytest.mark.parametrize("changed_source", [False, True])
def test_a_reanalysis_links_with_the_no_value_markers_the_knowledge_knows(
    client, source, as_user, monkeypatch, scoped, changed_source
):
    from application.analysis import analysis

    seen = []
    found = analysis.discover
    monkeypatch.setattr(
        analysis,
        "discover",
        lambda *a, **k: seen.append((k.get("markers"), k.get("defined_values"))) or found(*a, **k),
    )
    project = source["project_id"]
    table = f"{CONFIG['databases'][0]}.sales_txn"
    confirmed = client.post(
        f"/projects/{project}/knowledge/changes",
        json={
            "title": "no value",
            "changes": [
                {
                    "kind": "column.update",
                    "table": scoped(project, table),
                    "column": "guid",
                    "no_value_marker": "~",
                }
            ],
            "apply": True,
        },
        headers=as_user("alice"),
    )
    assert confirmed.status_code == 201, confirmed.text
    if changed_source:
        load_catalog = analysis.load_catalog

        def redefined(*args, **kwargs):
            catalog = load_catalog(*args, **kwargs).model_copy(deep=True)
            for captured_table in catalog.tables:
                for column in captured_table.columns:
                    if column.name == "guid":
                        column.description = "Normal: ~"
            return catalog

        monkeypatch.setattr(analysis, "load_catalog", redefined)
    client.post(f"/projects/{project}/sources/{source['id']}/analyses", headers=as_user("alice"))
    assert seen[-1][0] == ({} if changed_source else {table: {"guid": frozenset({"~"})}})
    if changed_source:
        assert "~" in seen[-1][1][table]["guid"]


def test_first_analysis_has_source_code_exceptions_without_existing_knowledge(app, project_id):
    from datetime import UTC, datetime

    from core.sources.catalog import Catalog, Column, Table

    catalog = Catalog(
        captured_at=datetime.now(UTC),
        databases=["d"],
        tables=[
            Table(
                database="d",
                name="t",
                columns=[
                    Column(
                        name="status", type="string", description="Type (No log:NO_LOG / Normal:_)"
                    ),
                    Column(name="unrelated", type="string"),
                ],
            )
        ],
    )
    markers, defined, by_day = app.state.analysis_starter._pipeline._link_values(
        project_id, "new-source", catalog
    )
    assert (markers, by_day) == ({}, ())
    assert "_" in defined["d.t"]["status"]
    assert "unrelated" not in defined["d.t"]


def test_the_movement_queries_have_a_cap_of_their_own_a_share_of_the_budget(
    client, source, as_user, monkeypatch, profiler, source_queries
):
    """Profiling is counted, never stopped: a run whose profiles used its whole budget
    still measures, within its own cap, and the run says each part and the cap."""
    from application.analysis import analysis
    from application.settings import Settings
    from core.analysis.athena import QueryResult
    from core.knowledge.semantics import MovementRead

    profiler.scanned = Settings.model_fields[
        "analysis_budget_bytes"
    ].default  # a table's profile: the whole default budget
    caps = []

    def measured(snapshot, query_within, budget):
        caps.append(budget)
        source_queries.result = QueryResult([], [], 7)
        query_within(budget)("SELECT 1")
        source_queries.result = QueryResult([], [], 0)
        read = MovementRead(table="dw.t", columns=1, bound_bytes=8, outcome="measured")
        return snapshot, [read]

    monkeypatch.setattr(analysis, "measure_semantics", measured)
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    cap = latest["budget_bytes"] // 2
    # The movement queries have half of it; the other half is reserved for what follows.
    assert caps == [cap // 2] and latest["semantics_budget_bytes"] == cap
    assert source_queries.limits[source_queries.sql.index("SELECT 1")] == cap // 2
    stages = latest["scanned_by_stage"]
    assert stages["profile"] >= latest["budget_bytes"] and stages["semantics"] == 7
    assert latest["scanned_bytes"] == sum(stages.values())
    assert [r["outcome"] for r in latest["semantics"]] == ["measured"]


def test_the_scope_values_are_measured_within_what_the_movements_left_of_their_share(
    client, source, as_user, monkeypatch, source_queries
):
    from application.analysis import analysis
    from core.analysis.athena import QueryResult
    from core.knowledge.discriminator import ScopeRead
    from core.knowledge.semantics import MovementRead

    def moved(snapshot, query_within, budget):
        read = MovementRead(
            table="dw.t", columns=1, bound_bytes=8, scanned_bytes=30, probe_bytes=10,
            outcome="measured",
        )  # fmt: skip
        return snapshot, [read]

    caps = []

    def scoped(snapshot, query_within, budget):
        caps.append(budget)
        source_queries.result = QueryResult([], [], 5)
        query_within(budget)("SELECT 2")
        source_queries.result = QueryResult([], [], 0)
        read = ScopeRead(members=["dw.a"], coded="dw.c", scanned_bytes=5, outcome="measured")
        return snapshot, [read]

    monkeypatch.setattr(analysis, "measure_semantics", moved)
    monkeypatch.setattr(analysis, "measure_scope_values", scoped)
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    share = latest["semantics_budget_bytes"]
    # What the movements left (40 of theirs), less the part held for the pairs.
    left = share - 40 - int((share - share // 2) * analysis.PUBLISH_SHARE)
    assert caps == [left]
    assert source_queries.limits[source_queries.sql.index("SELECT 2")] == left
    assert latest["scanned_by_stage"]["semantics"] == 5
    assert latest["scopes"] == [
        {
            "members": ["dw.a"],
            "coded": "dw.c",
            "bound_bytes": None,
            "scanned_bytes": 5,
            "estimate": None,
            "bound_note": "",
            "outcome": "measured",
            "reason": "",
        }
    ]


def test_definition_pairs_are_measured_within_what_the_row_identities_left(
    client, source, as_user, monkeypatch, source_queries
):
    from application.analysis import analysis
    from core.analysis.athena import QueryResult
    from core.knowledge.definitions import PairRead
    from core.knowledge.row_identity import RowIdentityRead

    def identified(snapshot, profiles, query_within, budget, done=None):
        return snapshot, [RowIdentityRead(table="dw.t", scanned_bytes=30, outcome="measured")]

    caps, read_on = [], []

    def paired(snapshot, query_within, budget, *, source_id, done, time_left):
        caps.append(budget)
        read_on.append((snapshot.edits, source_id))
        source_queries.result = QueryResult([], [], 7)
        query_within(budget)("SELECT 3")
        source_queries.result = QueryResult([], [], 0)
        read = PairRead(metrics=("dw.a.n", "dw.b.n"), scanned_bytes=7, outcome="measured")
        return snapshot, [read]

    monkeypatch.setattr(analysis, "measure_row_identities", identified)
    monkeypatch.setattr(analysis, "measure_definition_pairs", paired)
    replayed = analysis.replay

    def marked(snapshot):
        # People's corrections replayed, marked: what the pairs are read on is after it.
        after, skipped = replayed(snapshot)
        return after.model_copy(update={"edits": [*after.edits, {"kind": "replayed"}]}), skipped

    monkeypatch.setattr(analysis, "replay", marked)
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    scanned = sum(s["scanned_bytes"] or 0 for s in [*latest["semantics"], *latest["scopes"]])
    probed = sum(s.get("probe_bytes") or 0 for s in latest["semantics"])
    left = latest["semantics_budget_bytes"] - scanned - probed - 30
    assert caps == [left]
    assert source_queries.limits[source_queries.sql.index("SELECT 3")] == left
    assert latest["definition_pairs"] == [
        {
            "metrics": ["dw.a.n", "dw.b.n"],
            "bound_bytes": None,
            "scanned_bytes": 7,
            "estimate": None,
            "bound_note": "",
            "outcome": "measured",
            "reason": "",
        }
    ]
    # Read on the knowledge as published (merged, corrections replayed), not the fresh
    # analysis: once, for this source.
    [(edits, read_source)] = read_on
    assert {"kind": "replayed"} in edits and read_source == source["id"]


def test_movement_queries_that_spend_all_of_theirs_leave_the_stages_after_their_reserve(
    client, source, as_user, monkeypatch, source_queries
):
    """One movement query stopped at its cap spent the whole measuring share, and
    the family pick and the person key were not measured. The movements may spend half;
    the scope values, then the row identities, then the pairs, read the reserved half and
    whatever the stage before left of it, each read stopped past it as always."""
    from application.analysis import analysis
    from core.analysis.athena import QueryResult
    from core.knowledge.semantics import MovementRead

    caps = {}

    def spent_all(snapshot, query_within, budget):
        caps["movements"] = budget
        read = MovementRead(
            table="dw.t", columns=1, bound_bytes=budget * 9, scanned_bytes=budget,
            outcome="semantics.failed",
        )  # fmt: skip
        return snapshot, [read]

    def scoped(snapshot, query_within, budget):
        caps["scopes"] = budget
        source_queries.result = QueryResult([], [], 3)
        query_within(budget)("SELECT 4")
        source_queries.result = QueryResult([], [], 0)
        return snapshot, []

    monkeypatch.setattr(analysis, "measure_semantics", spent_all)
    monkeypatch.setattr(analysis, "measure_scope_values", scoped)
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    share = latest["semantics_budget_bytes"]
    assert caps["movements"] == share // 2
    reserve = share - share // 2
    # The reserve, less the part held for the pairs (no row identity read here).
    assert caps["scopes"] == reserve - int(reserve * analysis.PUBLISH_SHARE)
    assert source_queries.limits[source_queries.sql.index("SELECT 4")] == caps["scopes"]


def test_the_row_identities_are_read_at_publish_on_the_knowledge_as_merged(
    client, source, as_user, monkeypatch, source_queries
):
    """Which identifiers are of one thing is the concepts as merged, not one run's grouping
    of them (a run put a table's two payment ids in two concepts, the merge in
    one, and no identity was read): the row identities are read in the publish loop, after
    the merge and before the replay (a person's word on them wins), within what the scope
    values left; the scope values leave PUBLISH_SHARE of the reserve to them and the pairs."""
    from application.analysis import analysis
    from core.knowledge.discriminator import ScopeRead
    from core.knowledge.row_identity import RowIdentityRead

    order, caps, read_on, cached = [], {}, [], []

    def identified(snapshot, profiles, query_within, budget, done=None):
        order.append("identities")
        caps["identities"] = budget
        read_on.append(snapshot.edits)
        cached.append(done)
        return snapshot, [RowIdentityRead(table="dw.t", scanned_bytes=2, outcome="measured")]

    def greedy(snapshot, query_within, budget):
        order.append("scopes")
        caps["scopes"] = budget
        return snapshot, [
            ScopeRead(members=["dw.a"], coded="dw.c", scanned_bytes=budget, outcome="measured")
        ]

    replayed = analysis.replay

    def marked(snapshot):
        after, skipped = replayed(snapshot)
        return after.model_copy(update={"edits": [*after.edits, {"kind": "replayed"}]}), skipped

    monkeypatch.setattr(analysis, "measure_row_identities", identified)
    monkeypatch.setattr(analysis, "measure_scope_values", greedy)
    monkeypatch.setattr(analysis, "replay", marked)
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    share = latest["semantics_budget_bytes"]
    moved = sum(
        (m["scanned_bytes"] or 0) + (m.get("probe_bytes") or 0) for m in latest["semantics"]
    )
    held = int((share - share // 2) * analysis.PUBLISH_SHARE)
    assert order == ["scopes", "identities"]
    assert caps["scopes"] == share - moved - held
    assert caps["identities"] == held  # what the scope values left: the part held for it
    [edits] = read_on
    assert {"kind": "replayed"} not in edits  # before the replay
    assert cached == [{}]  # measured once, whatever the publish tries
    assert latest["row_identities"][0]["outcome"] == "measured"


def test_labels_the_model_gave_that_name_nothing_are_noted_on_the_run(
    client, source, as_user, monkeypatch
):
    from application.analysis import analysis

    # The fake's labels are names: none noted.
    assert analyses(client, source, as_user).json()["analyses"][0]["label_notes"] == []
    seen = []

    def notes(interpretations):
        seen.append(sorted(interpretations))
        return ["[label.not_a_name] table game_dw.sales_txn"]

    monkeypatch.setattr(analysis, "label_notes", notes)
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    # Read from every table's interpretation of the run.
    assert seen == [["game_dw.sales_txn", "game_dw.user_mst"]]
    assert latest["label_notes"] == ["[label.not_a_name] table game_dw.sales_txn"]


def test_tables_still_sharing_a_label_in_the_version_published_are_named_on_the_run(
    client, source, as_user, monkeypatch, scoped
):
    from application.analysis import analysis

    # The two tables the fake interprets are labelled apart: none named.
    assert analyses(client, source, as_user).json()["analyses"][0]["label_collisions"] == []
    seen = []

    def collisions(tables):
        seen.append(sorted(t.id for t in tables))
        return [["game_dw.sales_txn", "game_dw.user_mst"]]

    monkeypatch.setattr(analysis, "label_collisions", collisions)
    base = f"/projects/{source['project_id']}/sources/{source['id']}/analyses"
    client.post(base, headers=as_user("alice"))
    latest = analyses(client, source, as_user).json()["analyses"][0]
    # Read from what was published (every table of the knowledge), named as the run's.
    published = scoped(source["project_id"], ["game_dw.sales_txn", "game_dw.user_mst"])
    assert seen == [sorted(published)]
    assert latest["label_collisions"] == [["game_dw.sales_txn", "game_dw.user_mst"]]


def test_whether_a_column_holds_time_is_read_on_the_run_s_own_profile():
    from datetime import UTC, datetime

    from application.analysis.analysis import holds_time_on
    from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
    from core.sources.catalog import Catalog, Column, Table

    table = Table(
        database="dw",
        name="sales",
        columns=[
            Column(name="paid_at", type="string"),
            Column(name="guid", type="string"),
            Column(name="ts", type="timestamp"),
        ],
        partition_keys=[Column(name="base_dt", type="string")],
    )
    catalog = Catalog(captured_at=datetime.now(UTC), databases=["dw"], tables=[table])

    def seen(name, *values):
        return ColumnProfile(
            name=name,
            type="string",
            non_null=1,
            distinct=len(values),
            values_complete=True,
            values=[ValueCount(value=v, count=1) for v in values],
        )

    profile = TableProfile(
        database="dw",
        table="sales",
        status="profiled",
        columns=[
            seen("paid_at", "2026-07-29 17:01:13"),
            seen("guid", "u1"),
            seen("base_dt", "2026-07-29"),
        ],
    )
    holds = holds_time_on(catalog, {"dw.sales": profile})
    assert [holds("dw.sales", c) for c in ("paid_at", "base_dt", "ts", "guid")] == [
        True,
        True,
        True,
        False,
    ]
    assert holds("dw.other", "base_dt") is False  # no profile, a string: no time shown


@pytest.fixture
def client(reviewed_client):
    return reviewed_client


def test_a_metric_kept_over_a_scoped_reanalysis_keeps_its_time_column_verdict(
    app, client, project_id, as_user, connector, monkeypatch, scoped
):
    """A metric the analysis did not make, kept over it and checked again: its time column
    is read on the run's profile by its table's physical name, not its registry id (one
    asked by id found no profile, and said a timestamp held no time)."""
    from application.knowledge.knowledge_store import load_snapshot, publish_version
    from core.analysis.interpret import TIME_COLUMN_PROBLEM
    from core.knowledge.model import MetricKnowledge
    from core.sources.catalog import Column

    capture = connector.capture

    def with_time(config, session_name):
        found = capture(config, session_name)
        for table in found.tables:
            table.columns.append(Column(name="paid_at", type="timestamp"))
        return found

    monkeypatch.setattr(connector, "capture", with_time)
    source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()
    state = app.state
    first = load_snapshot(state.artifacts, state.knowledge.active(project_id))
    assert first.identifier_format == "scoped-v1"
    sales = scoped(project_id, "game_dw.sales_txn")
    paid = MetricKnowledge(
        id="metric_" + "e" * 32,
        name="paid",
        label="결제",
        table=sales,
        aggregation="count",
        target_column=None,
        time_column="paid_at",
    )
    kept = first.model_copy(update={"version": 2, "metrics": [*first.metrics, paid]})
    publish_version(
        state.artifacts, state.knowledge, kept, origin="test", applied="approved", replaces=1
    )
    again = client.post(
        f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice")
    )
    assert again.status_code == 202, again.text
    [run] = [
        r
        for r in analyses(client, source, as_user).json()["analyses"]
        if r["id"] == again.json()["id"]
    ]
    assert run["status"] == "succeeded", run
    # What it published, active or held as a candidate (none: nothing changed).
    after = load_snapshot(state.artifacts, state.knowledge.latest(project_id))
    [metric] = [m for m in after.metrics if m.id == paid.id]
    assert not [p for p in metric.problems if p.startswith(TIME_COLUMN_PROBLEM)], metric.problems


def test_latest_analysis_loads_only_two_complete_runs_and_keeps_full_history(
    app, client, source, as_user, monkeypatch
):
    from datetime import timedelta

    from application.projects.access import Role
    from core.query.firewall import DataScope

    project, source_id = source["project_id"], source["id"]
    repository = app.state.analyses._repository
    [base] = repository.list(project, source_id)
    same_time = base.started_at + timedelta(seconds=1)
    for id, started in (
        ("latest-a", same_time),
        ("latest-z", same_time),
        ("old-z", base.started_at - timedelta(hours=1)),
    ):
        repository.put(base.model_copy(update={"id": id, "started_at": started}))
    calls = []
    original = repository.list

    def listed(project_id, selected_source, *, limit=None):
        calls.append(limit)
        return original(project_id, selected_source, limit=limit)

    monkeypatch.setattr(repository, "list", listed)
    root = f"/projects/{project}/sources/{source_id}/analyses"
    first = client.get(root + "?limit=1", headers=as_user("alice"))
    assert first.status_code == 200
    assert calls == [2]
    assert [item["id"] for item in first.json()["analyses"]] == ["latest-z"]
    assert first.json()["analyses"][0]["tables"] == [item.model_dump() for item in base.tables]
    assert first.json()["next"] == "latest-z"
    second = client.get(root + "?limit=1&before=latest-z", headers=as_user("alice"))
    assert second.status_code == 200
    assert [item["id"] for item in second.json()["analyses"]] == ["latest-a"]
    assert calls[-1] is None
    history = client.get(root, headers=as_user("alice"))
    assert history.status_code == 200
    assert [item["id"] for item in history.json()["analyses"]] == [
        "latest-z",
        "latest-a",
        base.id,
        "old-z",
    ]
    assert history.json()["next"] is None
    assert calls[-1] is None
    app.state.projects.add_member(project, "limited", Role.VIEWER)
    app.state.projects.set_scope(project, "limited", DataScope(tables=["game_dw.user_mst"]))
    before = len(calls)
    assert client.get(root + "?limit=1", headers=as_user("limited")).status_code == 403
    assert client.get(root + "?limit=1", headers=as_user("outsider")).status_code == 404
    assert len(calls) == before


def test_latest_analysis_preserves_deadline_settlement_and_full_record(
    app, client, source, as_user
):
    from datetime import UTC, datetime, timedelta

    from application.analysis.deadlines import DEADLINE_PASSED, PIPELINE_DEADLINE

    project, source_id = source["project_id"], source["id"]
    repository = app.state.analyses._repository
    [base] = repository.list(project, source_id)
    old = datetime.now(UTC) - PIPELINE_DEADLINE - timedelta(hours=1)
    repository.put(base.model_copy(update={"status": "running", "started_at": old}))
    root = f"/projects/{project}/sources/{source_id}/analyses"
    result = client.get(root + "?limit=1", headers=as_user("alice"))
    assert result.status_code == 200
    [shown] = result.json()["analyses"]
    assert shown["status"] == "failed" and shown["error"] == DEADLINE_PASSED
    stored = repository.get(project, base.id)
    assert stored.status == "failed" and stored.error == DEADLINE_PASSED
    assert shown["tables"] == [item.model_dump() for item in base.tables]
    assert stored.tables == base.tables
    assert result.json()["next"] is None
