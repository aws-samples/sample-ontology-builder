"""Plain row listings can ask whose rows without first refreshing every data clock."""

import importlib
import sys
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.edit import TermAdd, apply_change
from core.query.answer import _by_spec, answer
from core.query.engines import ReplayEngine
from core.query.service_choice import asked_by_person
from core.query.spec import (
    Clarification,
    ColumnRef,
    Condition,
    Dimension,
    Funnel,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Step,
    Window,
)
from core.query.terms import term_from_option

sys.path.insert(0, str(Path(__file__).parent))
from test_default_filter import DEVICES, ROWS, TICKETS, T, devices, knowing
from test_query_semantics import _ran, loaded

AS = "I am reader-12"
QUESTION = f"{AS}. 서비스 svc-x 단말 식별자와 상태를 보여줘."


def listing():
    return QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=DEVICES, column="device_id", label="Device"),
            Dimension(table=DEVICES, column="state", label="State"),
        ],
        filters=[
            Condition(table=DEVICES, column="service", op="=", value="svc-x"),
            Condition(table=DEVICES, column="device_id", op="like", value="d%"),
        ],
        asked_as=AS,
    )


def run(spec, known=None, *, refresh=True, question=QUESTION):
    known = known or knowing()
    events = []
    db = loaded(known, ROWS)

    def sql(_table, text, *_checked, **_limits):
        events.append("sql")
        rows = [[None if v is None else str(v) for v in r] for r in _ran(db, text)]
        width = len(rows[0]) if rows else len(spec.dimensions) or 1
        return QueryResult([f"c{i}" for i in range(width)], rows, 0)

    def fresh(snapshot):
        events.append("fresh")
        return snapshot

    try:
        with asked_by_person(question):
            result = answer(
                question,
                known,
                engine=ReplayEngine(spec),
                client=None,
                model_id="fake",
                run_sql=sql,
                today=T,
                fresh=fresh if refresh else None,
            )
        return result, events
    finally:
        db.close()


def test_prefix_lookup_returns_identical_scope_options_before_any_refresh_or_sql():
    original = listing()
    known = knowing()
    before = known.model_dump()
    baseline, baseline_events = run(original, known, refresh=False)
    early, events = run(original, known)
    assert early.status == baseline.status == "needs_clarification"
    assert early.clarification == baseline.clarification
    assert early.spec == baseline.spec
    assert events == baseline_events == []
    assert original.defaulted == [] and known.model_dump() == before


@pytest.mark.parametrize("choice,expected", [(0, 2), (1, 4)])
def test_approved_scope_still_refreshes_before_normal_row_execution(choice, expected):
    known = knowing()
    offered, _ = run(listing(), known)
    taught = term_from_option(
        offered.clarification,
        offered.clarification.options[choice],
        source="conversation:scope",
        added_by="reader",
    )
    updated = apply_change(known, TermAdd(term=taught))
    result, events = run(listing(), updated)
    assert result.status == "answered" and len(result.rows) == expected
    assert events[0] == "fresh" and events.count("fresh") == 1
    assert events.count("sql") == 1


@pytest.mark.parametrize(
    "kind",
    [
        "scalar",
        "period",
        "relative-year",
        "rows-in",
        "time-grain",
        "window",
        "funnel",
        "containment",
        "code-set",
    ],
)
def test_temporal_nested_scalar_and_value_discovery_queries_keep_the_refresh_path(kind):
    spec = listing()
    if kind == "scalar":
        spec = devices(asked_as=AS)
    elif kind == "period":
        spec.period = Period(start=T, end=T, quote=str(T))
    elif kind == "relative-year":
        spec.period_relative = RelativePeriod(relative="named", month=7)
    elif kind == "rows-in":
        spec.rows_in = [RowsIn(table=TICKETS)]
    elif kind == "time-grain":
        spec.dimensions[0].time_grain = "month"
    elif kind == "window":
        spec.windows = [
            Window(
                column=ColumnRef(table=DEVICES, column="at"),
                anchor=ColumnRef(table=TICKETS, column="at"),
                end_days=7,
            )
        ]
    elif kind == "funnel":
        spec.funnel = Funnel(
            table=DEVICES,
            subject="device_id",
            time="at",
            steps=[Step(label="first"), Step(label="second")],
        )
    elif kind == "containment":
        spec.filters[1].value = "%device%"
    else:
        spec.filters[0].code_set = "set-1"
    called = []

    def fresh(snapshot):
        called.append("fresh")
        raise RuntimeError("Stop after proving the unchanged refresh boundary")

    _by_spec(
        QUESTION,
        knowing(),
        engine=ReplayEngine(spec),
        client=None,
        model_id="fake",
        run_sql=lambda *_: pytest.fail("No SQL before the recorded refresh"),
        today=T,
        history=None,
        answered=None,
        check=False,
        on_step=lambda _: None,
        split=True,
        part=False,
        chosen=(),
        fresh=fresh,
    )
    assert called == ["fresh"]


@pytest.mark.parametrize("gate", ["_what_it_asks", "_service_asks"])
def test_an_earlier_family_or_service_question_keeps_priority_and_normal_refresh(gate, monkeypatch):
    module = importlib.import_module("core.query.answer")
    asking = Clarification(kind="choice", term="service", question="Choose the service first")

    def earlier(result, spec, snapshot, *_args, **_kwargs):
        ended = module._asked_back(result, snapshot, asking)
        return (spec, ended) if gate == "_what_it_asks" else (spec, ended, None)

    monkeypatch.setattr(module, gate, earlier)
    result, events = run(listing())
    assert result.status == "needs_clarification"
    assert result.clarification == asking and events == ["fresh"]


def test_any_earlier_value_probe_declines_preflight_without_changing_input(monkeypatch):
    module = importlib.import_module("core.query.answer")
    original = module._what_it_asks
    attempts = []

    def probe_first(result, spec, snapshot, question, chosen, split, part, probe=None, *args):
        attempts.append("probe")
        assert probe is not None
        probe(DEVICES, "device_id", "d1")
        return original(result, spec, snapshot, question, chosen, split, part, probe, *args)

    monkeypatch.setattr(module, "_what_it_asks", probe_first)
    spec = listing()
    before = spec.model_dump()
    result, events = run(spec)
    assert result.status == "needs_clarification"
    assert attempts == ["probe", "probe"]
    assert events[0] == "fresh" and events.count("fresh") == 1
    assert spec.model_dump() == before
