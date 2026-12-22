"""What the analysis found of a table, a column and a metric, beside it in the SQL writer's catalog
(settings.sql_findings, and wherever that writer may look at the data).

The catalog names things: a label, a type, the values of a column that has few. What the analysis
read beyond that stays with the knowledge: what one row is, a column's unit, how its text is
written (padded to a width, a number with its unit), that its source defines it nowhere, what the
rows without a value are, what a metric could not be sure of. A writer that is not told guesses
it, or looks in the data for what is known already (explore.py). Over the 18 public evaluation
databases all 2,286 columns were described, and 9 of the descriptions reached the writer.

It is the analysis's reading of a source, not a rule: said beside what it is of, after which a
term, a document, a metric's SQL or the person still holds. It is the first thing taken out of a
catalog past its size (trim.fit)."""

from typing import Any

from core.knowledge.model import ColumnKnowledge, MetricKnowledge, TableKnowledge
from core.prompts import text

# How much of one description is shown, and how many of a metric's open points.
SHOWN = 400
OPEN_POINTS = 3


def rules() -> str:
    """What the writer is told of them (query/direct/findings)."""
    return text("query/direct/findings").strip()


def _description(said: str, label: str) -> dict[str, str]:
    """`said`, where it says more than the label beside it."""
    said = said.strip()
    if not said or said.rstrip(".").casefold() == label.strip().casefold():
        return {}
    return {"description": said[:SHOWN]}


def of_table(table: TableKnowledge) -> dict[str, Any]:
    return {
        **({"grain": table.grain} if table.grain else {}),
        **_description(table.description, table.label),
    }


def of_column(column: ColumnKnowledge) -> dict[str, Any]:
    return {
        **_description(column.description, column.label),
        **({"unit": column.unit} if column.unit else {}),
        # A time that is not when the thing happened: chosen for a period, it counts wrong.
        **(
            {"moment": column.time_sense}
            if column.time_sense is not None and column.time_sense != "occurred"
            else {}
        ),
        **({"empty": column.empty_means.rows} if column.empty_means is not None else {}),
        **(
            {
                "outcomes": [
                    {k: v for k, v in o.model_dump(mode="json").items() if v}
                    for o in column.outcomes
                ]
            }
            if column.outcomes
            else {}
        ),
    }


def of_metric(metric: MetricKnowledge) -> dict[str, Any]:
    return {
        **_description(metric.description, metric.label),
        **({"unsettled": metric.unknowns[:OPEN_POINTS]} if metric.unknowns else {}),
    }
