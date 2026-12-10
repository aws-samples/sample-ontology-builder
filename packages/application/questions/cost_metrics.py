"""What the model cost, as metrics of our own (emf.py): one line each time a use of it
ends (a question, a steward or evaluator turn, a table interpreted, an evaluation's
answer or grade). Its tokens by kind (the cache written included, a cold question's
dearest part) and its dollars at the model's price (core.bedrock), by the path or use
(Engine) and the model it called (Model); and its dollars by neither, for the alarm on
what an hour costs. A model with no price is counted unpriced, its dollars not said.
`knoria_ops cost` reads them back by day, path and model."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from application.install_names import install_names
from application.questions.emf import say
from core.bedrock import usd

_TOKENS = {
    "input": "InputTokens",
    "cached": "CachedTokens",
    "written": "WrittenTokens",
    "output": "OutputTokens",
}
# By path and model, for the reports; and the whole, for the alarm (packages/infra).
DIMENSIONS = (("Engine", "Model"), ())


def spent(tokens: dict[str, int], model_id: str, engine: str, *, uses: int = 1) -> None:
    """One use's cost: `tokens` (core.bedrock.tokens_of, or their sum) spent on `model_id`
    by `engine` (the path that answered, '' none did; or the use: steward, analysis...).
    `uses` 0: more of a use said before (a call of a question ending after it was billed)."""
    values: dict[str, float] = {name: tokens.get(kind, 0) for kind, name in _TOKENS.items()}
    values["Uses"] = uses
    dollars = usd(tokens, model_id)
    if dollars is None:
        values["UnpricedUses"] = uses  # its tokens are counted, its cost is not known
    else:
        values["ModelUsd"] = dollars
    say(
        values,
        {"ModelUsd": "None"},
        DIMENSIONS,
        {"Engine": engine or "none", "Model": model_id or "unknown"},
    )


def unmeasured(model_id: str, engine: str) -> None:
    """A request ended without usage: count it without claiming zero tokens or dollars."""
    say(
        {"Uses": 1, "UnknownUsageUses": 1},
        {},
        DIMENSIONS,
        {"Engine": engine or "none", "Model": model_id or "unknown"},
    )


@dataclass(frozen=True)
class Spent:
    """A day's uses of one model by one path (none: nothing answered), and their cost;
    `usd` None when none of them was priced (`unpriced` of them were not)."""

    day: str
    engine: str
    model: str
    uses: int
    usd: float | None
    unpriced: int
    written: int
    unknown: int = 0


def spend(days: int, cloudwatch: Any) -> list[Spent]:
    """What the model cost each day of the last `days`, by path and model, read back from
    the metrics `spent` said (CloudWatch ListMetrics and GetMetricData)."""
    namespace = install_names().metric_namespace
    listed = cloudwatch.get_paginator("list_metrics").paginate(
        Namespace=namespace, MetricName="Uses"
    )
    pairs = sorted(
        {
            (named["Engine"], named["Model"])
            for page in listed
            for m in page["Metrics"]
            if {"Engine", "Model"} == set(named := {d["Name"]: d["Value"] for d in m["Dimensions"]})
        }
    )
    queries = []
    for i, (engine, model) in enumerate(pairs):
        for key, name in (
            ("usd", "ModelUsd"),
            ("uses", "Uses"),
            ("unpriced", "UnpricedUses"),
            ("written", "WrittenTokens"),
            ("unknown", "UnknownUsageUses"),
        ):
            metric = {
                "Namespace": namespace,
                "MetricName": name,
                "Dimensions": [
                    {"Name": "Engine", "Value": engine},
                    {"Name": "Model", "Value": model},
                ],
            }
            queries.append(
                {
                    "Id": f"{key}_{i}",
                    "MetricStat": {"Metric": metric, "Period": 86400, "Stat": "Sum"},
                }
            )
    if not queries:
        return []
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    found: dict[tuple[str, str, str], dict[str, float]] = {}
    for start in range(0, len(queries), 500):
        result = cloudwatch.get_metric_data(
            MetricDataQueries=queries[start : start + 500],
            StartTime=today - timedelta(days=days - 1),
            EndTime=today + timedelta(days=1),
        )
        for series in result["MetricDataResults"]:
            key, index = series["Id"].split("_")
            engine, model = pairs[int(index)]
            for at, value in zip(series["Timestamps"], series["Values"], strict=True):
                found.setdefault((at.date().isoformat(), engine, model), {})[key] = value
    return [
        Spent(
            day,
            engine,
            model,
            int(v.get("uses", 0)),
            v.get("usd"),
            int(v.get("unpriced", 0)),
            int(v.get("written", 0)),
            int(v.get("unknown", 0)),
        )
        for (day, engine, model), v in sorted(found.items())
        if v.get("uses")
    ]
