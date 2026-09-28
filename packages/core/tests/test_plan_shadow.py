"""The plan compiler beside phase 1 on the answer path (query/plan/shadow.py): the shadow
line written without changing the answer, and the shapes switched to the plan's SQL."""

import json
import logging
import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.analysis.athena import QueryResult
from knoria_core.query import plan as plan_compiler
from knoria_core.query.answer import answer
from knoria_core.query.engines import ReplayEngine
from knoria_core.query.plan import Unsupported, compile_plan
from knoria_core.query.plan.shadow import PlanUse, digest, unplanned_field
from knoria_core.query.spec import ColumnRef, Dimension, Gap, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T
from test_plan_shapes import ROWS
from test_query_semantics import _plain, _ran, loaded

JULY = Period(
    start=date(2026, 7, 1),
    end=date(2026, 7, 31),
    column=ColumnRef(table="dw.orders", column="ordered_on"),
)
BY_STATUS = QuerySpec(
    answerable=True,
    measures=[Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")],
    dimensions=[Dimension(table="dw.orders", column="status", label="상태")],
    period=JULY,
)
BINNED = BY_STATUS.model_copy(
    update={"dimensions": [Dimension(table="dw.orders", column="amt", label="금액대", bins=[2.0])]}
)


def _asked(spec: QuerySpec, plan: PlanUse, snapshot=SHOP):
    """The spec answered on DuckDB, and the SQL each run was given."""
    db = loaded(snapshot, ROWS)
    ran: list[str] = []

    def run_sql(base_table: str, sql: str, *checked: str, **_) -> QueryResult:
        ran.append(sql)
        rows = [[None if v is None else str(_plain(v)) for v in r] for r in _ran(db, sql)]
        return QueryResult(columns=[], rows=rows, scanned_bytes=1234)

    found = answer(
        "질문",
        snapshot,
        client=None,
        model_id="m",
        run_sql=run_sql,
        today=T,
        engine=ReplayEngine(spec),
        plan=plan,
    )
    return found, ran


def _lines(caplog) -> list[dict]:
    return [
        json.loads(r.getMessage().removeprefix("plan.shadow "))
        for r in caplog.records
        if r.getMessage().startswith("plan.shadow ")
    ]


def _same(a, b) -> bool:
    keep = {"status", "sql", "columns", "rows", "notes", "scanned_bytes"}
    return a.model_dump(include=keep) == b.model_dump(include=keep)


def test_the_shadow_line_is_written_and_the_phase_1_answer_is_unchanged(caplog):
    alone, _ = _asked(BY_STATUS, PlanUse())
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        shadowed, ran = _asked(BY_STATUS, PlanUse(shadow=True))
    assert shadowed.status == "answered" and _same(alone, shadowed)
    [line] = _lines(caplog)
    planned = compile_plan(SHOP, BY_STATUS, today_is=T, question="질문")
    # The spec as it compiled (settled).
    assert line["spec_hash"] == digest(shadowed.spec.model_dump_json())
    assert line["phase1_sql"] == digest(ran[0]) and line["plan_sql"] == digest(planned.sql)
    assert line["sql_equal"] is (ran[0] == planned.sql)
    assert line["ran"] == "phase1" and line["shapes"] == ["single"]
    assert line["scanned_bytes"] == 1234 and len(line["result"]) == 16
    assert line["plan_code"] is None and line["phase1_ms"] >= 0 and line["plan_ms"] >= 0
    # Digests and codes only: no table, column, value or label of the data.
    text = json.dumps(line, ensure_ascii=False)
    for named in ("orders", "status", "amt", "CANCEL", "OK", "금액", "상태"):
        assert named not in text


def test_nothing_of_the_plan_runs_or_is_logged_when_it_is_off(caplog, monkeypatch):
    monkeypatch.setattr(plan_compiler, "compile_plan", lambda *a, **k: pytest.fail("compiled"))
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        found, _ = _asked(BY_STATUS, PlanUse())
    assert found.status == "answered" and not _lines(caplog)


@pytest.mark.parametrize(
    ("raised", "code", "field", "error"),
    [
        (RuntimeError("boom"), "plan.crash", None, "RuntimeError"),
        (
            Unsupported("plan.unplanned", field="measures[0].gap"),
            "plan.unplanned",
            "measures[0].gap",
            None,
        ),
        (
            Unsupported("plan.unplanned", field="a name (with a value)"),
            "plan.unplanned",
            "digest:" + digest("a name (with a value)"),
            None,
        ),
    ],
)
def test_a_plan_refusal_or_crash_is_logged_and_changes_no_answer(
    caplog, monkeypatch, raised, code, field, error
):
    alone, _ = _asked(BY_STATUS, PlanUse())

    def refused(*_, **__):
        raise raised

    monkeypatch.setattr(plan_compiler, "compile_plan", refused)
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        # Switched too: a spec the plan does not plan runs phase 1.
        found, _ = _asked(BY_STATUS, PlanUse(shadow=True, shapes=frozenset({"single"})))
    assert _same(alone, found)
    [line] = _lines(caplog)
    assert (line["plan_code"], line["plan_field"], line["plan_error"]) == (code, field, error)
    assert line["plan_sql"] is None and line["sql_equal"] is False and line["ran"] == "phase1"


def test_with_the_switch_set_a_listed_shape_runs_the_plan_s_sql_and_another_phase_1(caplog):
    planned = compile_plan(SHOP, BY_STATUS, today_is=T, question="질문").sql
    alone, first = _asked(BY_STATUS, PlanUse())
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        switched, ran = _asked(BY_STATUS, PlanUse(shapes=frozenset({"single", "over"})))
    assert ran == [planned] and switched.status == "answered"
    assert (switched.columns, switched.rows) == (alone.columns, alone.rows)
    assert [line["ran"] for line in _lines(caplog)] == ["plan"]
    # A spec of a shape not listed runs phase 1; taking a shape out reverts it at once.
    binned_plan = compile_plan(SHOP, BINNED, today_is=T, question="질문").sql
    _, ran = _asked(BINNED, PlanUse(shapes=frozenset({"single"})))
    assert ran and ran[0] != binned_plan
    _, ran = _asked(BINNED, PlanUse(shapes=frozenset({"bins"})))
    assert ran == [binned_plan]
    _, ran = _asked(BY_STATUS, PlanUse(shapes=frozenset()))
    assert ran == first


def test_a_field_the_plan_does_not_plan_names_no_column_of_the_data():
    """The refusal of a time written as text names a code, not the column (it is logged)."""
    logs = next(t for t in SHOP.tables if t.id == "dw.logs")
    timed = logs.model_copy(
        update={
            "columns": [
                c.model_copy(update={"values": ["2026-07-01 10:00:00"]})
                if c.name == "event_dt"
                else c
                for c in logs.columns
            ]
        }
    )
    snapshot = SHOP.model_copy(
        update={"tables": [timed if t.id == "dw.logs" else t for t in SHOP.tables]}
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.logs",
                aggregation="avg",
                label="간격",
                gap=Gap(by="event_dt", per="user_id", unit="hour"),
            )
        ],
    )
    with pytest.raises(Unsupported) as refused:
        compile_plan(snapshot, spec, today_is=T)
    assert refused.value.params["field"] == "time.text_form"
    assert unplanned_field(refused.value.params["field"]) == "time.text_form"
