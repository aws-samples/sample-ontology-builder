"""What the model cost is a metric of our own (CloudWatch embedded metric format, a line
the process's log holds): each use's tokens by kind and its dollars at its model's price,
by the path that answered and the model; its dollars in all besides, for the alarm. A
model with no price is counted, its dollars not said. `knoria_ops cost` reads the cost
back by day, path and model."""

import json

from application.questions import cost_metrics
from application.settings import QUESTION_MODELS, Settings
from core.bedrock import price_of, usd

TOKENS = {"input": 1_000, "cached": 50_000, "written": 20_000, "output": 300}
SONNET = "global.anthropic.claude-sonnet-5-5"
TOKEN_METRICS = {"InputTokens", "CachedTokens", "WrittenTokens", "OutputTokens"}


def said_line(capsys) -> dict:
    [line] = capsys.readouterr().out.splitlines()
    return json.loads(line)


def test_a_use_s_cost_is_one_metrics_line_by_path_and_model_and_in_all(capsys):
    cost_metrics.spent(TOKENS, SONNET, engine="queryspec")

    said = said_line(capsys)
    [directive] = said["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == "Knoria"
    assert directive["Dimensions"] == [["Engine", "Model"], []]
    names = {m["Name"] for m in directive["Metrics"]}
    assert names == TOKEN_METRICS | {"Uses", "ModelUsd"}
    assert (said["Engine"], said["Model"]) == ("queryspec", SONNET)
    assert (said["WrittenTokens"], said["ModelUsd"]) == (20_000, usd(TOKENS, SONNET))


def test_an_install_s_metrics_are_said_in_its_own_namespace(capsys, monkeypatch):
    # Two installs in one region alarm on their own questions alone (install-names.ts).
    from application.install_names import install_names

    monkeypatch.setenv("KNORIA_METRIC_NAMESPACE", "Knoria/acme")
    install_names.cache_clear()
    try:
        cost_metrics.spent(TOKENS, SONNET, engine="queryspec")
    finally:
        install_names.cache_clear()

    [directive] = said_line(capsys)["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == "Knoria/acme"


def test_each_model_is_priced_as_itself(capsys):
    dollars = []
    for model in QUESTION_MODELS:
        cost_metrics.spent(TOKENS, model, engine="direct")
        dollars.append(said_line(capsys)["ModelUsd"])
    assert dollars == [usd(TOKENS, m) for m in QUESTION_MODELS]
    assert len(set(dollars)) == len(dollars)


def test_every_model_a_question_may_pick_has_a_price():
    assert all(price_of(m) is not None for m in QUESTION_MODELS)


def test_a_model_without_a_price_is_counted_unpriced_not_priced_as_another(capsys):
    cost_metrics.spent(TOKENS, "global.anthropic.claude-sonnet-9", engine="direct")

    said = said_line(capsys)
    names = {m["Name"] for m in said["_aws"]["CloudWatchMetrics"][0]["Metrics"]}
    assert "ModelUsd" not in said and "ModelUsd" not in names
    assert said["UnpricedUses"] == 1 and said["InputTokens"] == 1_000


def test_a_question_nothing_answered_is_counted_as_none(capsys):
    cost_metrics.spent(TOKENS, SONNET, engine="")
    assert said_line(capsys)["Engine"] == "none"


CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS = "game_dw.sales_txn.sales_txn_rows"


def test_an_answered_question_says_its_cost_once_by_its_model(
    client, as_user, model, source_queries, monkeypatch, scoped
):
    said = []
    monkeypatch.setattr(
        cost_metrics, "spent", lambda tokens, model_id, engine: said.append((engine, model_id))
    )
    alice = as_user("alice")
    project_id = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    source = {"name": "DW", "config": CONFIG}
    client.post(f"/projects/{project_id}/sources", json=source, headers=alice)
    model.spec = scoped(
        project_id, {"answerable": True, "measures": [{"metric": ROWS, "label": "결제 건수"}]}
    )

    asked = {"question": "결제 건수"}
    client.post(f"/projects/{project_id}/questions", json=asked, headers=alice)

    # The source's tables were interpreted when it was connected: their cost is said too.
    [(engine, model_id)] = [(e, m) for e, m in said if e != "analysis"]
    # Asked with no model picked: the default answers it.
    assert (engine, model_id) == ("queryspec", Settings.model_fields["llm_model_id"].default)


def test_what_the_model_cost_is_read_back_by_day_path_and_model(monkeypatch):
    from datetime import UTC, datetime

    import boto3
    from moto import mock_aws

    opus = "global.anthropic.claude-opus-5-5"
    unpriced = "global.anthropic.claude-sonnet-9"
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        cloudwatch = boto3.client("cloudwatch")
        now = datetime.now(UTC)
        uses = [
            ("queryspec", SONNET, {"ModelUsd": 0.2}),
            ("queryspec", SONNET, {"ModelUsd": 0.1}),
            ("queryspec", opus, {"ModelUsd": 0.5}),
            ("direct", unpriced, {"UnpricedUses": 1}),
        ]
        for engine, model_id, cost in uses:
            dimensions = [{"Name": "Engine", "Value": engine}, {"Name": "Model", "Value": model_id}]
            values = {"Uses": 1, "WrittenTokens": 1_000, **cost}
            cloudwatch.put_metric_data(
                Namespace="Knoria",
                MetricData=[
                    {"MetricName": name, "Dimensions": dimensions, "Timestamp": now, "Value": v}
                    for name, v in values.items()
                ],
            )
        # The whole, for the alarm: read by neither path nor model.
        cloudwatch.put_metric_data(
            Namespace="Knoria",
            MetricData=[{"MetricName": "Uses", "Timestamp": now, "Value": 4}],
        )

        rows = cost_metrics.spend(days=2, cloudwatch=cloudwatch)

    today = now.date().isoformat()
    got = {
        (r.day, r.engine, r.model): (r.uses, r.usd and round(r.usd, 2), r.unpriced, r.written)
        for r in rows
    }
    assert got == {
        (today, "queryspec", SONNET): (2, 0.3, 0, 2_000),
        (today, "queryspec", opus): (1, 0.5, 0, 1_000),
        (today, "direct", unpriced): (1, None, 1, 1_000),
    }


def test_missing_usage_is_counted_without_claiming_zero_cost(capsys):
    import json

    cost_metrics.unmeasured(SONNET, "agent_chat")
    line = json.loads(capsys.readouterr().out)
    assert line["Uses"] == line["UnknownUsageUses"] == 1
    assert line["Engine"] == "agent_chat" and line["Model"] == SONNET
    assert "ModelUsd" not in line
    assert "InputTokens" not in line and "OutputTokens" not in line
