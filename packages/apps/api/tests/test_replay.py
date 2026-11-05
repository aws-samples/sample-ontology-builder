"""Spec replay: an evaluation's specs, compiled again and compared with the report."""

import json
import sys
from pathlib import Path

import pytest

from application.questions.evaluation import EvalCase, evaluate
from application.questions.replay import cases_of, replay
from core.analysis.athena import QueryResult
from core.query.spec import QuerySpec, spec_hash

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"
GOLD = "SELECT count(*) FROM game_dw.sales_txn"


@pytest.fixture
def project_id(client, as_user, model, scoped):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = scoped(
        project, {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    )
    return project


def evaluated(app, project_id):
    report = evaluate(
        app.state.question_runner,
        project_id,
        [EvalCase(id="rows", question="결제 건수", gold_sql=GOLD)],
        workers=1,
    )
    return json.loads(report.model_dump_json())


def test_a_report_keeps_each_case_s_spec_with_its_hash_its_gold_and_its_results(
    app, project_id, source_queries
):
    source_queries.result = QueryResult(["n"], [["3"]], 10)
    [case] = evaluated(app, project_id)["cases"]
    assert case["spec_hash"] == spec_hash(QuerySpec.model_validate(case["spec"]))
    assert case["gold_sql"] == GOLD
    assert case["answer_digest"] and case["gold_digest"] == case["answer_digest"]


def test_a_replay_compiles_the_kept_spec_without_the_model_and_says_what_changed(
    app, project_id, model, source_queries
):
    source_queries.result = QueryResult(["n"], [["3"]], 10)
    report = evaluated(app, project_id)
    asked = len(model.calls)

    again = replay(app.state.question_runner, project_id, cases_of(report), workers=1)
    [case] = again.cases
    assert len(model.calls) == asked  # the spec was given, not read again
    assert (case.same_spec, case.same_sql, case.same_result, case.match) == (
        True,
        True,
        True,
        True,
    )
    assert case.compared_by == "digest" and again.same_spec_different_result == 0

    # The data moved: the same spec and SQL, another result, and the gold agrees with it.
    source_queries.result = QueryResult(["n"], [["4"]], 25)
    [moved] = replay(app.state.question_runner, project_id, cases_of(report), workers=1).cases
    assert (moved.same_spec, moved.same_sql, moved.same_result, moved.match) == (
        True,
        True,
        False,
        True,
    )
    assert (moved.answer_scanned_bytes, moved.gold_scanned_bytes) == (25, 25)


def test_a_report_kept_before_hashes_is_compared_by_its_sample_and_takes_gold_given(
    app, project_id, source_queries
):
    source_queries.result = QueryResult(["n"], [["3"]], 10)
    report = evaluated(app, project_id)
    for case in report["cases"]:
        for field in ("spec_hash", "answer_digest", "gold_digest", "gold_sql"):
            case.pop(field)
    [case] = replay(
        app.state.question_runner, project_id, cases_of(report, {"rows": GOLD}), workers=1
    ).cases
    assert (case.same_spec, case.compared_by, case.same_result, case.match) == (
        None,
        "sample",
        True,
        True,
    )


def test_a_probe_report_is_replayed_by_its_shapes(app, project_id):
    from application.questions.probe import probe

    report = json.loads(
        probe(
            app.state.question_runner, project_id, workers=1, questions={"total": "결제 건수"}
        ).model_dump_json()
    )
    [shape] = [s for s in report["shapes"] if s["question"]]
    assert shape["spec_hash"] == spec_hash(QuerySpec.model_validate(shape["spec"]))
    [case] = replay(app.state.question_runner, project_id, cases_of(report), workers=1).cases
    assert (case.id, case.same_spec, case.same_sql) == ("total", True, True)


def test_the_worker_replays_over_a_named_version_and_the_ops_script_prints_it(
    app, project_id, settings, source_queries, monkeypatch
):
    from knoria_worker import analysis_worker, operator_worker

    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    source_queries.result = QueryResult(["n"], [["3"]], 10)
    report = evaluated(app, project_id)
    cases = [c.model_dump(mode="json") for c in cases_of(report)]
    done = operator_worker.handler(
        {"action": "replay", "project_id": project_id, "version": 1, "cases": cases}, None
    )
    assert done["knowledge_version"] == 1 and done["same_spec_different_result"] == 0
    assert json.loads(app.state.artifacts.get_json(done["key"]))["cases"][0]["same_result"]
    assert app.state.questions.list(project_id, 50) == []

    sys.path.insert(0, str(Path(__file__).parents[4] / "scripts"))
    try:
        from knoria_ops import replay_lines
    finally:
        sys.path.pop(0)
    printed = replay_lines(done)
    assert "same spec, different result: 0 of 1" in printed
    assert "  =   =    =     O   P  | rows" in printed
    assert "regressions (pinned, same spec, other SQL or result): 0" in printed


def test_a_replay_reads_the_data_clock_the_evaluation_kept_and_an_old_report_says_it_did_not(
    app, project_id, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from application.questions import local_time, question_runner

    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = snapshot.tables[0]
    dated = table.model_copy(
        update={
            "temporal_partition_keys": ["base_dt"],
            "latest_partition": {"base_dt": "2026-07-29"},
            "columns": [
                *table.columns,
                type(table.columns[0])(
                    name="base_dt", type="string", role="time", partition_key=True
                ),
            ],
        }
    )
    # On the class: a replay reads with a copy of the runner.
    monkeypatch.setattr(
        question_runner.QuestionRunner,
        "snapshot",
        lambda *_a, **_k: snapshot.model_copy(update={"tables": [dated]}),
    )
    now = datetime(2026, 9, 27, 9, tzinfo=UTC)
    monkeypatch.setattr(local_time, "now", lambda: now)
    newest = {"day": "2026-09-26"}
    ran: list[str] = []

    def query_factory(source, consume):
        def query(sql):
            ran.append(sql)
            if "$partitions" in sql:
                return QueryResult(["base_dt"], [[newest["day"]]], 0)
            return QueryResult(["n"], [["3"]], 10)

        return query

    runner.query_factory = query_factory
    report = evaluated(app, project_id)
    [case] = report["cases"]
    assert case["pins"] == {
        "today": "2026-09-27",
        "tables": {
            table.id: {
                "latest_partition": {"base_dt": "2026-09-26"},
                "newest_date": None,
                "earliest_date": None,
                "too_large": None,
                "unsized": False,
                "availability": "unknown",
                "availability_as_of": None,
            }
        },
    }
    assert "2026-09-26" in case["sql"]

    # A day later the table has a newer partition; the replay reads the kept one, and
    # measures nothing.
    now += timedelta(days=1)
    newest["day"] = "2026-09-27"
    ran.clear()
    [again] = replay(runner, project_id, cases_of(report), workers=1).cases
    assert not any("$partitions" in sql for sql in ran)
    assert (again.pinned, again.unpinned, again.same_sql, again.same_result) == (
        True,
        [],
        True,
        True,
    )

    # A report kept before pins is read on today's clock, and says so.
    del report["cases"][0]["pins"]
    replayed = replay(runner, project_id, cases_of(report), workers=1)
    [old] = replayed.cases
    assert (old.pinned, old.same_sql) == (False, False)
    assert "2026-09-27" in old.sql and old.message.startswith("고정값 없는 보고서")
    assert (replayed.unpinned_cases, replayed.regressions) == (1, 0)


def test_a_pinned_case_compiled_to_other_sql_is_counted_as_a_regression(app, project_id):
    report = evaluated(app, project_id)
    report["cases"][0]["sql"] = "SELECT 'what an earlier compiler wrote'"
    replayed = replay(app.state.question_runner, project_id, cases_of(report), workers=1)
    assert replayed.cases[0].same_sql is False and replayed.regressions == 1


def test_a_report_keeps_why_a_case_s_first_reading_was_read_again(
    app, project_id, model, source_queries
):
    source_queries.result = QueryResult(["n"], [["3"]], 10)
    good = model.spec
    model.spec = {
        "answerable": True,
        "measures": [{"table": "game_dw.no_such_table", "aggregation": "count", "label": "건수"}],
    }
    converse = model.converse

    def then_good(**request):
        answered = converse(**request)
        model.spec = good
        return answered

    model.converse = then_good
    [case] = evaluated(app, project_id)["cases"]
    assert case["status"] == "answered"
    # Its kind; the reason (the missing table) is the server log's, never the answer's.
    assert case["retried"] == "compile"


def test_a_replay_says_matches_gold_as_an_evaluation_does_by_type(
    app, project_id, source_queries, monkeypatch
):
    """Six significant digits call 36,799,686 the gold's 36,799,692; by type it is not."""
    import application.questions.replay as replaying

    source_queries.result = QueryResult(["n"], [["36799686"]], 10, types=("bigint",))
    report = evaluated(app, project_id)
    monkeypatch.setattr(
        replaying,
        "run_gold",
        lambda *_: QueryResult(["n"], [["36799692"]], 10, types=("bigint",)),
    )
    [case] = replay(app.state.question_runner, project_id, cases_of(report), workers=1).cases
    assert case.match is False
