"""One line in CloudWatch's embedded metric format: printed on the log of the process that
says it (the worker's Lambda, an AgentCore runtime), CloudWatch reads it as metrics in
the install's namespace (Settings.metric_namespace): no call, no permission. Its
dimensions are few and fixed (a model id, a path): never a project, a person or anything
of the customer's."""

import json
import time
from collections.abc import Sequence

from application.install_names import install_names


def say(
    values: dict[str, float],
    units: dict[str, str],
    dimensions: Sequence[Sequence[str]],
    properties: dict[str, str],
) -> None:
    """`values` (each in its unit of `units`, Count where none is named) as metrics of
    each of `dimensions`, a set of `properties`' names; [] a metric of them all."""
    line = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": install_names().metric_namespace,
                    "Dimensions": [list(d) for d in dimensions],
                    "Metrics": [{"Name": n, "Unit": units.get(n, "Count")} for n in values],
                }
            ],
        },
        **properties,
        **values,
    }
    # Beside the JSON log lines, whole on a line of its own: CloudWatch reads it as is.
    print(json.dumps(line), flush=True)
