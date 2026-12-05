"""A relationship can be selected and executed without guessing from coverage."""

from datetime import date

import pytest
from test_query_semantics import column, join, on_duck, snapshot, table

from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.join_choice import apply, offer
from core.query.path import Path, PathAnswer
from core.query.spec import Dimension, Measure, QuerySpec


def world():
    flights = table(
        "d.flights",
        [
            column("id", "string", "identifier"),
            column("origin", "string", "identifier", label="출발 공항"),
            column("destination", "string", "identifier", label="도착 공항"),
        ],
        key_columns=["id"],
        key_verified=True,
    )
    airports = table(
        "d.airports",
        [column("id", "string", "identifier"), column("state", "string", "attribute")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
    )
    origin = join(flights.id, airports.id, ("origin", "id")).model_copy(
        update={"id": "origin", "coverage": 0.9991}
    )
    destination = join(flights.id, airports.id, ("destination", "id")).model_copy(
        update={"id": "destination", "coverage": 0.9993}
    )
    known = snapshot([flights, airports], [origin, destination])
    rows = {
        flights.id: [("1", "A", "B"), ("2", "A", "C"), ("3", "B", "C")],
        airports.id: [("A", "CA"), ("B", "NY"), ("C", "WA")],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=flights.id, aggregation="count", label="항공편")],
        dimensions=[Dimension(table=airports.id, column="state", label="주")],
    )
    return known, spec, rows


def ask(known, spec, run_sql):
    return answer(
        "주별 항공편 수",
        known,
        client=None,
        model_id="unused",
        engine=ReplayEngine(spec),
        run_sql=run_sql,
        today=date(2026, 11, 5),
        check=False,
        later=[Path("direct", lambda *_: pytest.fail("ambiguous paths must not fall back"))],
    )


def offered():
    known, spec, rows = world()
    result = ask(known, spec, lambda *_: pytest.fail("do not run before choosing a role"))
    assert result.status == "needs_clarification"
    assert result.clarification is not None
    assert not result.rows and not result.sql
    assert {tuple(o.join_path.via) for o in result.clarification.options} == {
        ("origin",),
        ("destination",),
    }
    return known, spec, rows, result


@pytest.mark.parametrize(
    "route,expected",
    [("origin", {"CA": 2, "NY": 1}), ("destination", {"NY": 1, "WA": 2})],
)
def test_role_choice_changes_only_the_offered_reference_and_returns_the_right_rows(route, expected):
    known, spec, rows, result = offered()
    choice = next(o.join_path for o in result.clarification.options if o.join_path.via == [route])
    chosen = apply(known, result.spec, choice)
    assert chosen.dimensions[0].via == [route]
    assert not spec.dimensions[0].via
    completed = ask(known, chosen, on_duck(known, rows))
    assert completed.status == "answered"
    assert {row[0]: int(row[1]) for row in completed.rows} == expected
    [said] = [n for n in completed.notes if n.code == "join.selected"]
    picked = next(o for o in result.clarification.options if o.join_path == choice)
    assert said.params["relationship"] == picked.label
    assert said.params["reference"] == "주"


@pytest.mark.parametrize("route", ["origin", "destination"])
def test_the_real_pre_query_plan_names_the_role_without_changing_answer_notes(route):
    from core.query.spec_running import hearing_plans

    known, _spec, rows, result = offered()
    option = next(o for o in result.clarification.options if o.join_path.via == [route])
    chosen = apply(known, result.spec, option.join_path)
    baseline = ask(known, chosen, on_duck(known, rows))
    events = []
    heard = []
    execute = on_duck(known, rows)

    def planned(spec, notes):
        events.append("plan")
        heard.append([n for n in notes if n.code == "join.selected"])
        assert spec.dimensions[0].via == [route]

    def run(*args, **kwargs):
        # Check at the real execution boundary, not after _found has made the answer.
        assert events == ["plan"]
        [selected] = heard[0]
        assert selected.params == {"reference": "주", "relationship": option.label}
        events.append("query")
        return execute(*args, **kwargs)

    with hearing_plans(planned):
        completed = ask(known, chosen, run)
    assert events == ["plan", "query"]
    assert completed.status == baseline.status == "answered"
    assert completed.sql == baseline.sql
    assert completed.rows == baseline.rows
    assert completed.notes == baseline.notes
    assert len([n for n in completed.notes if n.code == "join.selected"]) == 1


def test_a_relationship_whose_meaning_changed_cannot_be_selected_from_an_old_offer():
    known, _spec, _rows, result = offered()
    choice = result.clarification.options[0].join_path
    changed = known.model_copy(
        update={
            "joins": [
                j.model_copy(update={"parent_conditions": [("state", "CA")]})
                if j.id in choice.via
                else j
                for j in known.joins
            ]
        }
    )
    with pytest.raises(ValueError, match="changed"):
        apply(changed, result.spec, choice)


def test_a_model_authored_invalid_path_is_asked_back_then_replaced_without_guessing():
    from test_query import FakeModel

    known, spec, rows = world()
    invalid = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"via": ["missing"]})]}
    )
    model = FakeModel(invalid.model_dump(mode="json"))
    asked = answer(
        "주별 항공편 수",
        known,
        client=model,
        model_id="scripted",
        run_sql=lambda *_: pytest.fail("an invalid path must not execute"),
        today=date(2026, 11, 5),
        later=[Path("direct", lambda *_: pytest.fail("an invalid path must not fall back"))],
    )
    assert asked.status == "needs_clarification"
    assert len(model.calls) == 1
    assert not asked.rows and not asked.sql
    assert len(asked.clarification.options) == 2
    selected = next(
        option for option in asked.clarification.options if option.join_path.via == ["destination"]
    )
    fixed = apply(known, asked.spec, selected.join_path)
    assert fixed.dimensions[0].via == ["destination"]
    assert invalid.dimensions[0].via == ["missing"]
    completed = ask(known, fixed, on_duck(known, rows))
    assert {row[0]: int(row[1]) for row in completed.rows} == {"NY": 1, "WA": 2}
    [said] = [n for n in completed.notes if n.code == "join.selected"]
    assert said.params["relationship"] == selected.label


def test_an_invalid_path_choice_changes_only_the_identified_reference():
    known, spec, _rows = world()
    first = spec.dimensions[0].model_copy(update={"label": "출발", "via": ["origin"]})
    second = spec.dimensions[0].model_copy(update={"label": "도착", "via": ["missing"]})
    invalid = spec.model_copy(update={"dimensions": [first, second]})
    result = ask(known, invalid, lambda *_: pytest.fail("do not run an invalid path"))
    assert result.status == "needs_clarification"
    assert {o.join_path.field for o in result.clarification.options} == {"dimensions.1"}
    choice = result.clarification.options[0].join_path
    fixed = apply(known, result.spec, choice)
    assert fixed.dimensions[0].via == ["origin"]
    assert fixed.dimensions[1].via == choice.via
    assert (
        offer(
            known,
            invalid,
            {"start": "d.flights", "goal": "d.airports", "field": "dimensions.99"},
            replace_invalid=True,
        )
        is None
    )


def test_recovery_never_chooses_the_only_remaining_safe_path_automatically():
    known, spec, _rows = world()
    known = known.model_copy(
        update={
            "joins": [
                j.model_copy(update={"coverage": 0.0}) if j.id == "origin" else j
                for j in known.joins
            ]
        }
    )
    invalid = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"via": ["missing"]})]}
    )
    later = []

    def declined(*_args):
        later.append(True)
        return PathAnswer(status="not_answerable", notes=["no answer"])

    result = answer(
        "주별 항공편 수", known, client=None, model_id="unused", engine=ReplayEngine(invalid),
        run_sql=lambda *_: pytest.fail("do not choose the remaining role"),
        today=date(2026, 11, 5), check=False, later=[Path("direct", declined)],
    )  # fmt: skip
    # The plan chooses no role; with no route to ask, the later path reads the question
    # (2026-12-05 ruling), and none answering, the plan's refusal is the answer.
    assert later == [True]
    assert result.status == "not_answerable"
    assert result.refusal.code == "path.invalid"
    assert result.clarification is None
    assert not result.rows and not result.sql
