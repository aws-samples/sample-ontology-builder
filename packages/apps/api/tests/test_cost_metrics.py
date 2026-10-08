"""What each question cost is a metric of our own (CloudWatch embedded metric format, a
line the worker's log holds): its tokens by kind and its dollars, by the path that
answered. No alarm reads it; `knoria_ops cost` does, when asked."""

import json

from application.questions import cost_metrics
from core.bedrock import usd

TOKENS = {"input": 1_000, "cached": 50_000, "written": 20_000, "output": 300}


def test_a_question_s_cost_is_one_metrics_line_by_the_path_that_answered(capsys):
    cost_metrics.question(TOKENS, engine="queryspec")

    [line] = capsys.readouterr().out.splitlines()
    said = json.loads(line)
    [directive] = said["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == "Knoria" and directive["Dimensions"] == [["Engine"]]
    names = {m["Name"] for m in directive["Metrics"]}
    assert names == {"InputTokens", "CachedTokens", "WrittenTokens", "OutputTokens", "ModelUsd"}
    assert said["Engine"] == "queryspec"
    assert (said["WrittenTokens"], said["ModelUsd"]) == (20_000, usd(TOKENS))


def test_a_question_nothing_answered_is_counted_as_none(capsys):
    cost_metrics.question(TOKENS, engine="")
    assert json.loads(capsys.readouterr().out)["Engine"] == "none"


CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS = "game_dw.sales_txn.sales_txn_rows"


def test_an_answered_question_says_its_cost_once(
    client, as_user, model, source_queries, monkeypatch
):
    said = []
    monkeypatch.setattr(cost_metrics, "question", lambda tokens, engine: said.append(engine))
    alice = as_user("alice")
    project_id = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    source = {"name": "DW", "config": CONFIG}
    client.post(f"/projects/{project_id}/sources", json=source, headers=alice)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS, "label": "결제 건수"}]}

    asked = {"question": "결제 건수"}
    client.post(f"/projects/{project_id}/questions", json=asked, headers=alice)

    assert said == ["queryspec"]


def test_what_questions_cost_is_read_back_by_day_and_path(monkeypatch):
    from datetime import UTC, datetime

    import boto3
    from moto import mock_aws

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        cloudwatch = boto3.client("cloudwatch")
        now = datetime.now(UTC)
        for engine, dollars in [("queryspec", 0.2), ("queryspec", 0.1), ("direct", 0.5)]:
            cloudwatch.put_metric_data(
                Namespace="Knoria",
                MetricData=[
                    {
                        "MetricName": name,
                        "Dimensions": [{"Name": "Engine", "Value": engine}],
                        "Timestamp": now,
                        "Value": value,
                    }
                    for name, value in (("ModelUsd", dollars), ("WrittenTokens", 1_000))
                ],
            )

        rows = cost_metrics.spend(days=2, cloudwatch=cloudwatch)

    today = now.date().isoformat()
    assert {(r.day, r.engine): (r.questions, round(r.usd, 2), r.written) for r in rows} == {
        (today, "queryspec"): (2, 0.3, 2_000),
        (today, "direct"): (1, 0.5, 1_000),
    }
