"""Spec replay: an evaluation's specs, compiled again and compared with the report."""

import json
import sys
from pathlib import Path

import pytest

from knoria_api.evaluation import EvalCase, evaluate
from knoria_api.replay import cases_of, replay
from knoria_core.analysis.athena import QueryResult
from knoria_core.query.spec import QuerySpec, spec_hash

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"
GOLD = "SELECT count(*) FROM game_dw.sales_txn"


@pytest.fixture
def project_id(client, as_user, model):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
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
    from knoria_api.probe import probe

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
    from knoria_api.workers import analysis_worker

    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    source_queries.result = QueryResult(["n"], [["3"]], 10)
    report = evaluated(app, project_id)
    cases = [c.model_dump(mode="json") for c in cases_of(report)]
    done = analysis_worker.handler(
        {"action": "replay", "project_id": project_id, "version": 1, "cases": cases}, None
    )
    assert done["knowledge_version"] == 1 and done["same_spec_different_result"] == 0
    assert json.loads(app.state.artifacts.get_json(done["key"]))["cases"][0]["same_result"]
    assert app.state.questions.list(project_id, 50) == []

    sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
    try:
        from knoria_ops import replay_lines
    finally:
        sys.path.pop(0)
    printed = replay_lines(done)
    assert "same spec, different result: 0 of 1" in printed
    assert "  =   =    =     O  | rows" in printed
