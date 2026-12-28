"""A spec refused for the one row a definition keeps of each thing (spec OneRow), or for what it
asks of a row's thing elsewhere (ConditionTree.thing_rows), is left to a later path with no second
reading: the code placed it, and the writer of the spec, told that rows are not counted so, could
only leave the definition out. Synthetic data."""

import sys
from datetime import date
from pathlib import Path as File

import pytest

from core.query.answer import answer
from core.query.path import Path, PathAnswer

sys.path.insert(0, str(File(__file__).parent))
from test_held_answer import NoModel, Writes
from test_query_semantics import column, join, snapshot, table

T = date(2026, 9, 27)
CHECKS, TOOLS = "d.checks", "d.tools"
COLUMNS = [
    column("id", "bigint", "identifier"),
    column("tool", "string", "code"),
    column("done_on", "date", "time"),
    column("state", "string", "code", values=["ok", "off"]),
    column("minutes", "bigint", "measure"),
]
OF_TOOLS = [column("tool", "string", "identifier"), column("shed", "string", "code", values=["s"])]
KEY = {"key_columns": ["id"], "key_verified": True}
BY_DAY = KEY | {
    "temporal_partition_keys": ["done_on"],
    "latest_partition": {"done_on": "2026-09-26"},
}


def known(**key):
    tools = table(TOOLS, OF_TOOLS, "dimension", key_columns=["tool"], key_verified=True)
    return snapshot([table(CHECKS, COLUMNS, **key), tools], [join(CHECKS, TOOLS, ("tool", "tool"))])


OK = {"table": CHECKS, "column": "state", "op": "=", "value": "ok"}
IN_S = {"table": TOOLS, "column": "shed", "op": "=", "value": "s"}
JUNE = {"start": "2026-06-01", "end": "2026-06-30", "quote": "June 2026"}
LAST = {"by": "done_on"}


@pytest.mark.parametrize(
    ("knowledge", "kept", "period", "code"),
    [
        # In June, along the day that says which check of a tool is its last.
        (known(**KEY), LAST, JUNE, "condition.one_row_period"),
        # No column says which check of a tool is its one, and no key tells them apart.
        (known(), {"among": [OK]}, None, "condition.one_row_order"),
        # Of a table loaded by the day; of the checks of the tools of one shed.
        (known(**BY_DAY), LAST, None, "plan.unplanned"),
        (known(**KEY), LAST | {"among": [IN_S]}, None, "plan.unplanned"),
    ],
)
def test_no_second_reading_is_asked_for(knowledge, kept, period, code):
    one = {"one_row": {"table": CHECKS, "each": ["tool"], **kept}}
    took = {"table": CHECKS, "aggregation": "sum", "column": "minutes", "label": "minutes"}
    spec = {"answerable": True, "measures": [took], "filters": [one, OK]}
    if period is not None:
        spec["period"] = period | {"column": {"table": CHECKS, "column": "done_on"}}
    left_to_a_later_path(spec, knowledge, code)


@pytest.mark.parametrize("either", [False, True])
def test_nor_of_what_a_rows_thing_has_elsewhere(either):
    """Of a tool's checks a range of days before each row's own is not planned."""
    days = {"date": "done_on", "of": {"table": CHECKS, "column": "done_on"}, "start_days": -7}
    having = {"aggregation": "made", "figures": [{"aggregation": "count"}], "op": ">=", "value": 2}
    often = {
        "thing_rows": {"table": CHECKS, "within": "ever", "having": having, "end_days": 0} | days
    }
    took = {"table": CHECKS, "aggregation": "sum", "column": "minutes", "label": "minutes"}
    kept = [{"any_of": [often, OK]}] if either else [often]
    spec = {"answerable": True, "measures": [took], "filters": kept}
    left_to_a_later_path(spec, known(**KEY), "plan.unplanned")


def left_to_a_later_path(spec: dict, knowledge, code: str) -> None:
    """That what refuses `spec` is told to no second reading, and the next path answers."""
    period = spec.get("period")
    engine = Writes([spec])
    given = PathAnswer(status="answered", sql="SELECT 7 AS n", columns=["n"], rows=[["7"]])
    got = answer(
        "How long did the checks of shed s take that were ok"
        + (" in June 2026?" if period else "?"),
        knowledge,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=lambda *_: pytest.fail("a spec refused runs nothing"),
        today=T,
        later=[Path("direct", lambda *_: given)],
        check=False,
    )
    [fell] = got.fallthrough
    assert (got.status, got.engine, fell.code) == ("answered", "direct", code)
    assert len(engine.asked) == 1
