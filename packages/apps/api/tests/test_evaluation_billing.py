"""An evaluation keeps what every answer path billed, not just its last successful
query. Missing meters in old reports stay unknown, including in totals and rankings."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from types import SimpleNamespace

import pytest

from application.questions.evaluation import (
    CaseResult,
    EngineResult,
    EvalCase,
    EvalPart,
    EvaluationReport,
    _engine_case,
    billing_summary,
    evaluate,
    metered_engine,
)
from core.analysis.athena import QueryResult
from core.query.path import Path, PathAnswer


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "billing"}, headers=as_user("alice")).json()["id"]


@pytest.fixture
def runner(app, client, project_id, as_user, model, source_queries, scoped):
    client.post(
        f"/projects/{project_id}/sources",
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
    )
    model.spec = scoped(
        project_id,
        {
            "answerable": True,
            "measures": [{"table": "game_dw.sales_txn", "aggregation": "count", "label": "건수"}],
        },
    )
    source_queries.result = QueryResult(["n"], [["3"]], 1000, types=("bigint",))
    return app.state.question_runner


def cases():
    return [
        EvalCase(
            id="count", question="결제 건수", gold_sql="SELECT count(*) FROM game_dw.sales_txn"
        )
    ]


def test_the_stored_report_keeps_the_answer_meter_beside_its_last_query(
    runner, project_id, monkeypatch
):
    ask = runner.ask

    def with_failed_read(*args, **kwargs):
        found = ask(*args, **kwargs)
        return found.model_copy(update={"billed_bytes": found.billed_bytes + 6000})

    monkeypatch.setattr(runner, "ask", with_failed_read)
    report = evaluate(runner, project_id, cases(), workers=1)
    saved = json.loads(report.model_dump_json())
    [case] = saved["cases"]
    assert case["answer_scanned_bytes"] == 1000
    assert case["billed_bytes"] == 7000
    assert case["gold_scanned_bytes"] == 1000
    assert saved["billing"]["total"] == {
        "billed_bytes": 7000,
        "known_bytes": 7000,
        "unknown_runs": 0,
    }
    assert EvaluationReport.model_validate(saved).billing == report.billing


@pytest.mark.parametrize("status", ["failed", "not_answerable"])
def test_a_refused_or_failed_answer_still_has_its_billed_queries(
    runner, project_id, monkeypatch, status
):
    from core.query.answer import Answer

    monkeypatch.setattr(
        runner,
        "ask",
        lambda *a, **k: Answer(
            question="q",
            status=status,
            knowledge_version=1,
            billed_bytes=9000,
        ),
    )
    [case] = evaluate(runner, project_id, cases(), workers=1).cases
    assert (case.status, case.answer_scanned_bytes, case.billed_bytes) == (status, 0, 9000)


def test_an_answer_lost_before_its_meter_returns_has_unknown_cost(runner, project_id, monkeypatch):
    def lost(*args, **kwargs):
        raise RuntimeError("answer lost after its reads")

    monkeypatch.setattr(runner, "ask", lost)
    report = evaluate(runner, project_id, cases(), workers=1)
    assert report.cases[0].billed_bytes is None
    assert report.billing["total"]["billed_bytes"] is None
    assert report.billing["total"]["unknown_runs"] == 1


def test_old_reports_keep_unknown_cost_and_do_not_turn_scanned_bytes_into_a_meter():
    old = CaseResult(
        id="old",
        question="q",
        tags=[],
        status="answered",
        match=True,
        answer_scanned_bytes=100,
        direct=EngineResult(status="answered", scanned_bytes=5),
    )
    assert old.billed_bytes is None and old.direct.billed_bytes is None
    report = EvaluationReport(
        project_id="p", knowledge_version=1, started_at=datetime.now(UTC), cases=[old]
    )
    assert report.billing["total"] == {"billed_bytes": None, "known_bytes": 0, "unknown_runs": 2}
    assert report.billing["costliest"] == []
    mixed = billing_summary([old.model_dump(), {"id": "new", "billed_bytes": 120}])
    assert mixed["total"] == {"billed_bytes": None, "known_bytes": 120, "unknown_runs": 2}
    assert mixed["costliest"] == [{"id": "new", "billed_bytes": 120}]
    assert mixed["incomplete_cases"] == 1


def test_costliest_cases_sum_independent_paths_and_keep_only_three_in_stable_order():
    cases = [
        {"id": "small", "billed_bytes": 1},
        {"id": "b", "billed_bytes": 20},
        {"id": "a", "billed_bytes": 10, "direct": {"billed_bytes": 10}},
        {"id": "largest", "billed_bytes": 0, "ontop": {"billed_bytes": 30}},
        {"id": "unknown", "billed_bytes": 100, "direct": {}},
    ]
    report = billing_summary(cases)
    assert report["costliest"] == [
        {"id": "largest", "billed_bytes": 30},
        {"id": "a", "billed_bytes": 20},
        {"id": "b", "billed_bytes": 20},
    ]
    assert report["by_path"]["queryspec"]["billed_bytes"] == 131
    assert report["by_path"]["ontop"]["billed_bytes"] == 30
    assert report["by_path"]["direct"] == {
        "billed_bytes": None,
        "known_bytes": 10,
        "unknown_runs": 1,
    }
    assert report["total"] == {"billed_bytes": None, "known_bytes": 171, "unknown_runs": 1}


def test_parallel_paths_do_not_share_a_meter_and_count_a_failed_run():
    together = Barrier(2)

    def build(billed):
        def run(text, snapshot, periods):
            billed.add(int(text))
            together.wait(timeout=5)
            if text == "20":
                raise RuntimeError("model failed after a query")
            billed.add(3)
            return PathAnswer(status="answered", columns=["n"], rows=[["1"]], scanned_bytes=3)

        return run

    engine = metered_engine(build)
    with ThreadPoolExecutor(max_workers=2) as pool:
        found = list(pool.map(lambda q: engine(q, None, ()), ["10", "20"]))
    assert [(a.status, a.billed_bytes) for a in found] == [("answered", 13), ("failed", 20)]
    for answer in found:
        result = _engine_case(
            lambda *a, answer=answer: answer, cases()[0], None, QueryResult(["n"], [["1"]], 0)
        )
        assert result.billed_bytes == answer.billed_bytes


def test_the_worker_returns_and_stores_each_path_s_own_meter(runner, project_id, monkeypatch):
    from knoria_worker import analysis_worker as worker

    runner.translate = lambda *args: "SELECT 1"
    monkeypatch.setattr(worker, "_runner_at", lambda *args: runner)
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: SimpleNamespace(
            ontop_function_name="translator",
            commit="synthetic-build",
        ),
    )

    def path(billed, amount):
        def run(*args):
            billed.add(amount)
            return PathAnswer(status="answered", columns=["n"], rows=[["3"]], scanned_bytes=2)

        return run

    monkeypatch.setattr(worker, "ontop_engine", lambda *a, billed, **k: path(billed, 300))
    monkeypatch.setattr(
        runner, "later", lambda *a, billed, **k: [Path("direct", path(billed, 500))]
    )
    report = worker._evaluate(
        {
            "project_id": project_id,
            "cases": [c.model_dump() for c in cases()],
        }
    )
    saved = json.loads(runner.artifacts.get_json(report["key"]))
    assert saved["billing"] == report["billing"]
    [case] = saved["cases"]
    assert (
        case["billed_bytes"],
        case["ontop"]["billed_bytes"],
        case["direct"]["billed_bytes"],
    ) == (
        1000,
        300,
        500,
    )
    assert saved["billing"]["total"]["billed_bytes"] == 1800


def test_a_compound_case_bills_its_parent_and_every_part(runner, project_id, monkeypatch):
    from core.query.answer import Answer

    answers = iter(
        [
            Answer(
                question="both",
                status="split",
                parts=["one", "two"],
                knowledge_version=1,
                billed_bytes=1000,
            ),
            *[
                Answer(
                    question="part",
                    status="answered",
                    knowledge_version=1,
                    columns=["n"],
                    rows=[["3"]],
                    column_types=["bigint"],
                    scanned_bytes=100,
                    billed_bytes=n,
                )
                for n in (2000, 3000)
            ],
        ]
    )
    monkeypatch.setattr(runner, "ask", lambda *a, **k: next(answers))
    gold = EvalPart(gold_sql=cases()[0].gold_sql)
    case = EvalCase(id="both", question="both", parts=[gold, gold])
    report = evaluate(runner, project_id, [case], workers=1)
    [found] = report.cases
    assert found.match_v2 and found.status == "split"
    assert (found.billed_bytes, found.answer_scanned_bytes, found.gold_scanned_bytes) == (
        6000,
        200,
        2000,
    )


def test_the_pick_s_bill_is_in_the_case_total_and_a_lost_pick_makes_it_unknown(
    runner, project_id, monkeypatch
):
    from application.questions import evaluation

    picked = evaluation.AfterPick(status="answered", match=True, billed_bytes=17)
    monkeypatch.setattr(evaluation, "_after_pick", lambda *a: picked)
    report = evaluate(runner, project_id, cases(), workers=1)
    assert report.cases[0].billed_bytes == 1017
    lost = evaluation.AfterPick(status="failed", billed_bytes=None)
    monkeypatch.setattr(evaluation, "_after_pick", lambda *a: lost)
    report = evaluate(runner, project_id, cases(), workers=1)
    assert report.cases[0].billed_bytes is None


def test_a_new_case_with_no_gold_runs_no_answer_and_has_a_zero_meter(runner, project_id):
    report = evaluate(runner, project_id, [EvalCase(id="unscored", question="q")], workers=1)
    assert report.cases[0].status == "no_gold"
    assert report.billing["total"] == {"billed_bytes": 0, "known_bytes": 0, "unknown_runs": 0}
