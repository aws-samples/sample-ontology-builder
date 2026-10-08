"""What each question cost, as metrics of our own: one line in CloudWatch's embedded
metric format on the worker's log, which CloudWatch reads as metrics in the Knoria
namespace (no call, no permission). Its tokens by kind (the cache written included, a
cold question's dearest part) and its dollars at knoria_core.bedrock.PRICES, by the path
that answered. No alarm reads them; `knoria_ops cost` does, when asked."""

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from knoria_core.bedrock import usd

NAMESPACE = "Knoria"
_TOKENS = {
    "input": "InputTokens",
    "cached": "CachedTokens",
    "written": "WrittenTokens",
    "output": "OutputTokens",
}


def question(tokens: dict[str, int], engine: str) -> None:
    """One question's cost; `engine` the path that answered ('' none did)."""
    values: dict[str, float] = {name: tokens.get(kind, 0) for kind, name in _TOKENS.items()}
    values["ModelUsd"] = usd(tokens)
    line = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": NAMESPACE,
                    "Dimensions": [["Engine"]],
                    "Metrics": [
                        {"Name": name, "Unit": "Count" if name != "ModelUsd" else "None"}
                        for name in values
                    ],
                }
            ],
        },
        "Engine": engine or "none",
        **values,
    }
    # Beside the JSON log lines, whole on a line of its own: CloudWatch reads it as is.
    print(json.dumps(line), flush=True)


@dataclass(frozen=True)
class Spent:
    """A day's questions answered by one path (none: nothing answered), and their cost."""

    day: str
    engine: str
    questions: int
    usd: float
    written: int


def spend(days: int, cloudwatch: Any) -> list[Spent]:
    """What questions cost each day of the last `days`, by the path that answered, read
    back from the metrics `question` said (CloudWatch ListMetrics and GetMetricData)."""
    listed = cloudwatch.get_paginator("list_metrics").paginate(
        Namespace=NAMESPACE, MetricName="ModelUsd"
    )
    engines = sorted(
        {d["Value"] for page in listed for m in page["Metrics"] for d in m["Dimensions"]}
    )
    queries = []
    for i, engine in enumerate(engines):
        for key, name, stat in (
            ("usd", "ModelUsd", "Sum"),
            ("questions", "ModelUsd", "SampleCount"),
            ("written", "WrittenTokens", "Sum"),
        ):
            metric = {
                "Namespace": NAMESPACE,
                "MetricName": name,
                "Dimensions": [{"Name": "Engine", "Value": engine}],
            }
            queries.append(
                {
                    "Id": f"{key}_{i}",
                    "MetricStat": {"Metric": metric, "Period": 86400, "Stat": stat},
                }
            )
    if not queries:
        return []
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    found: dict[tuple[str, str], dict[str, float]] = {}
    for start in range(0, len(queries), 500):
        result = cloudwatch.get_metric_data(
            MetricDataQueries=queries[start : start + 500],
            StartTime=today - timedelta(days=days - 1),
            EndTime=today + timedelta(days=1),
        )
        for series in result["MetricDataResults"]:
            key, index = series["Id"].split("_")
            engine = engines[int(index)]
            for at, value in zip(series["Timestamps"], series["Values"], strict=True):
                found.setdefault((at.date().isoformat(), engine), {})[key] = value
    return [
        Spent(day, engine, int(v.get("questions", 0)), v.get("usd", 0.0), int(v.get("written", 0)))
        for (day, engine), v in sorted(found.items())
    ]
