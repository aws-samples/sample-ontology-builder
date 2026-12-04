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

    def probe_first(
        result, spec, snapshot, question, chosen, split, part, probe=None, *args, **kwargs
    ):
        attempts.append("probe")
        assert probe is not None
        probe(DEVICES, "device_id", "d1")
        return original(
            result, spec, snapshot, question, chosen, split, part, probe, *args, **kwargs
        )

    monkeypatch.setattr(module, "_what_it_asks", probe_first)
    spec = listing()
    before = spec.model_dump()
    result, events = run(spec)
    assert result.status == "needs_clarification"
    assert attempts == ["probe", "probe"]
    assert events[0] == "fresh" and events.count("fresh") == 1
    assert spec.model_dump() == before


EU, US = "dw.devices_eu", "dw.devices_us"
FAMILY_QUESTION = f"{AS}. 단말 식별자와 상태를 보여줘."
FAMILY_ROWS = {
    EU: [
        ("e1", "c-001", "ACTIVE", "N", "phone"),
        ("e2", "c-002", "ACTIVE", "N", "phone"),
        ("e3", "c-001", "ACTIVE", "Y", "phone"),
    ],
    US: [
        ("u1", "c-001", "ACTIVE", "N", "phone"),
        ("u2", "c-002", "ACTIVE", "N", "phone"),
        ("u3", "c-002", "ACTIVE", "Y", "phone"),
    ],
}


def family_known():
    from datetime import UTC, datetime

    from test_query_semantics import column, snapshot, table

    from core.knowledge.model import (
        Concept,
        ConceptBinding,
        FamilyPartition,
        TermKnowledge,
        TermRef,
    )

    tables = [
        table(
            name,
            [
                column("device_id", "string", "identifier"),
                column("customer_id", "string", "identifier", label="Customer"),
                column("state", "string", "code"),
                column("test_yn", "string", "code", excludes_rows_when="Y"),
                column("platform", "string", "code"),
            ],
            role="dimension",
            key_columns=["device_id"],
            key_verified=True,
        )
        for name in (EU, US)
    ]
    default = TermKnowledge(
        term="우리 회사",
        meaning="현재 고객사",
        default_filter=True,
        refers=[TermRef(table=name, column="customer_id", values=["c-001"]) for name in (EU, US)],
        source="test",
        added_by="reader",
        added_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    customer = Concept(
        name="customer",
        label="Customer",
        bindings=[
            ConceptBinding(
                table=name, columns=["customer_id"], aligned=True, identity_scope="issuer-a"
            )
            for name in (EU, US)
        ],
    )
    return snapshot(
        tables,
        terms=[default],
        partitioned_families=[
            FamilyPartition(
                members=[EU, US], key="device_id", held={EU: 30, US: 30}, shared=0, run="fixture"
            ),
        ],
    ).model_copy(update={"concepts": [customer]})


def family_listing(*, marked=False):
    return QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=EU, column="device_id", label="Device"),
            Dimension(table=EU, column="state", label="State"),
        ],
        asked_as=AS,
        combined=[EU] if marked else [],
    )


def run_family(spec, known, *, refresh=True):
    events = []
    db = loaded(known, FAMILY_ROWS)

    def sql(_table, text, *_checked, **_limits):
        events.append("sql")
        rows = [[None if value is None else str(value) for value in row] for row in _ran(db, text)]
        return QueryResult(["Device", "State"], rows, 0)

    def fresh(snapshot):
        events.append("fresh")
        return snapshot

    try:
        with asked_by_person(FAMILY_QUESTION):
            result = answer(
                FAMILY_QUESTION,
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


@pytest.mark.parametrize("marked", [False, True])
def test_confirmed_family_with_one_owner_asks_identically_without_measuring_dates(marked):
    known, spec = family_known(), family_listing(marked=marked)
    before_known, before_spec = known.model_dump(), spec.model_dump()
    baseline, baseline_events = run_family(spec, known, refresh=False)
    early, events = run_family(spec, known)
    assert early.status == baseline.status == "needs_clarification"
    assert early.clarification == baseline.clarification
    assert early.spec == baseline.spec
    assert early.spec.combined == [EU]
    assert baseline_events == events == []
    assert known.model_dump() == before_known and spec.model_dump() == before_spec


@pytest.mark.parametrize("choice,expected_ids", [(0, {"e1", "u1"}), (1, {"e1", "e2", "u1", "u2"})])
def test_chosen_combined_scope_still_refreshes_and_runs_both_regions_with_row_rules(
    choice, expected_ids
):
    known = family_known()
    offered, _ = run_family(family_listing(), known)
    taught = term_from_option(
        offered.clarification,
        offered.clarification.options[choice],
        source="conversation:scope",
        added_by="reader",
    )
    known = apply_change(known, TermAdd(term=taught))
    result, events = run_family(family_listing(), known)
    assert result.status == "answered", result.message
    assert {row[0] for row in result.rows} == expected_ids
    assert events[0] == "fresh" and events.count("fresh") == 1
    assert events.count("sql") == 1


@pytest.mark.parametrize(
    "difference", ["owner", "missing-owner", "issuer", "unaligned", "availability"]
)
def test_combined_family_with_different_owners_or_unavailable_data_keeps_normal_refresh(difference):
    module = importlib.import_module("core.query.answer")
    known = family_known()
    if difference == "owner":
        known.terms[0].refers[1].values = ["c-002"]
    elif difference == "missing-owner":
        known.terms[0].refers = known.terms[0].refers[:1]
    elif difference == "issuer":
        known.concepts[0].bindings[1].identity_scope = "issuer-b"
    elif difference == "unaligned":
        known.concepts[0].bindings[1].aligned = False
    else:
        known._data_availability = {US: {"state": "unknown", "as_of": str(T)}}
    result = module.Answer(
        question=FAMILY_QUESTION, status="running", knowledge_version=known.version
    )
    with asked_by_person(FAMILY_QUESTION):
        early = module._row_scope_before_fresh(
            result,
            family_listing(),
            known,
            FAMILY_QUESTION,
            T,
            (),
            split=True,
            part=False,
            replayed=True,
            answered=None,
        )
    assert early is None
    refreshed = []

    def fresh(snapshot):
        refreshed.append(True)
        raise RuntimeError("Stop at the preserved refresh boundary")

    _by_spec(
        FAMILY_QUESTION,
        known,
        engine=ReplayEngine(family_listing()),
        client=None,
        model_id="fake",
        run_sql=lambda *_: pytest.fail("No SQL before refresh"),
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
    assert refreshed == [True]


@pytest.mark.parametrize("gate", ["_what_it_asks", "_service_asks", "_metric_asks"])
def test_other_plan_rewrites_still_defer_combined_scope_preflight(gate, monkeypatch):
    module = importlib.import_module("core.query.answer")
    original = getattr(module, gate)

    def changed(*args, **kwargs):
        values = original(*args, **kwargs)
        changed_spec = values[0].model_copy(update={"offset": 1})
        if gate == "_what_it_asks":
            # Include the deferred metric path in this test matrix.
            args[-1].append(True)
        return (changed_spec, *values[1:])

    if gate == "_metric_asks":
        first = module._what_it_asks

        def defer(*args, **kwargs):
            values = first(*args, **kwargs)
            args[-1].append(True)
            return values

        monkeypatch.setattr(module, "_what_it_asks", defer)
    monkeypatch.setattr(module, gate, changed)
    result = module.Answer(question=FAMILY_QUESTION, status="running", knowledge_version=1)
    with asked_by_person(FAMILY_QUESTION):
        early = module._row_scope_before_fresh(
            result,
            family_listing(),
            family_known(),
            FAMILY_QUESTION,
            T,
            (),
            split=True,
            part=False,
            replayed=True,
            answered=None,
        )
    assert early is None


@pytest.mark.parametrize("gate", ["family_choice", "definition_choice", "_service_asks"])
def test_combined_scope_waits_for_existing_family_service_and_definition_questions(
    gate, monkeypatch
):
    module = importlib.import_module("core.query.answer")
    asking = Clarification(kind="choice", term="first", question="Resolve this earlier choice")
    if gate == "family_choice":
        monkeypatch.setattr(module, gate, lambda _snapshot, spec, *_args, **_kwargs: (spec, asking))
    elif gate == "definition_choice":
        monkeypatch.setattr(module, gate, lambda *_args, **_kwargs: asking)
    else:

        def earlier(result, spec, snapshot, *_args, **_kwargs):
            return spec, module._asked_back(result, snapshot, asking), None

        monkeypatch.setattr(module, gate, earlier)
    result, events = run_family(family_listing(), family_known())
    assert result.status == "needs_clarification" and result.clarification == asking
    assert events == ["fresh"]


def test_combined_scope_never_runs_an_earlier_required_probe_during_preflight(monkeypatch):
    module = importlib.import_module("core.query.answer")
    original = module._what_it_asks
    probes = []

    def probe_first(result, spec, snapshot, question, chosen, split, part, probe=None, *args):
        assert probe is not None
        probe(EU, "device_id", "e1")
        probes.append(True)
        return original(result, spec, snapshot, question, chosen, split, part, probe, *args)

    monkeypatch.setattr(module, "_what_it_asks", probe_first)
    result = module.Answer(question=FAMILY_QUESTION, status="running", knowledge_version=1)
    with asked_by_person(FAMILY_QUESTION):
        early = module._row_scope_before_fresh(
            result,
            family_listing(),
            family_known(),
            FAMILY_QUESTION,
            T,
            (),
            split=True,
            part=False,
            replayed=True,
            answered=None,
        )
    assert early is None and probes == [True]
