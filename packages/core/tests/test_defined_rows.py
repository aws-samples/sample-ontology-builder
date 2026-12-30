"""A share of compared measures divides by the rows the measure holds a value on
("지연된 항공편 비율" with the cancelled flights, whose arrival delay is empty, in its
denominator reads 39.49% for 40.63%). Synthetic tables only."""

import sys
from pathlib import Path

import pytest

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Condition, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

TRIPS = table(
    "d.trips",
    [
        column("id", "string", "identifier"),
        column("late", "bigint", "measure"),
        column("seats", "bigint", "attribute"),
    ],
    key_columns=["id"],
    key_verified=True,
)
LATE = Filter(column="late", op=">", value="0")


def count(name, *filters, over=None):
    return MetricKnowledge(
        id=f"d.trips.{name}",
        name=name,
        label=name,
        table="d.trips",
        aggregation="count",
        target_column=None,
        filters=list(filters),
        time_column=None,
        divide_by=f"d.trips.{over}" if over else None,
    )


TRIPS_N = count("trips")
LATE_N = count("late_trips", LATE)
ROWS = {
    "d.trips": [("a", 5, 1), ("b", -3, 2), ("c", 0, 3), ("d", None, 4)],
}


def share(known, measure):
    compiled = compile_plan(known, QuerySpec(answerable=True, measures=[measure]))
    [[value]] = _ran(loaded(known, ROWS), compiled.sql)
    return value, [n.code for n in compiled.notes]


def test_a_share_of_a_compared_measure_counts_the_rows_it_holds_a_value_on():
    known = snapshot([TRIPS], metrics=[TRIPS_N, LATE_N, count("rate", LATE, over="trips")])
    # The spec's own ratio, and the metric's: 1 of the 3 trips with a delay, not of 4.
    for measure in (
        Measure(metric=LATE_N.id, label="지연 비율", divide_by=TRIPS_N.id),
        Measure(metric="d.trips.rate", label="지연 비율"),
        Measure(
            metric=TRIPS_N.id,
            label="지연 비율",
            filters=[Condition(table="d.trips", column="late", op=">", value="0")],
            divide_by=TRIPS_N.id,
        ),
    ):
        value, notes = share(known, measure)
        assert round(value, 4) == round(1 / 3, 4), measure
        assert "ratio.defined_rows" in notes


def total(column, over=None):
    return MetricKnowledge(
        id=f"d.trips.{column}_sum",
        name=f"{column}_sum",
        label=column,
        table="d.trips",
        aggregation="sum",
        target_column=column,
        filters=[],
        time_column=None,
        divide_by=f"d.trips.{over}_sum" if over else None,
    )


@pytest.mark.parametrize("inherited", [False, True])
def test_a_ratio_of_two_sums_is_of_the_rows_the_question_says(inherited):
    """What was left of what was carried, "leaving out the trips whose leftover nobody wrote":
    trip d carried 4 of the 10. Said so it was past the first path, as a ratio of no counts."""
    known = snapshot([TRIPS], metrics=[total("seats"), total("late", over="seats")])
    if not inherited:
        known = snapshot([TRIPS], metrics=[total("seats"), total("late")])
    over = {} if inherited else {"divide_by": "d.trips.seats_sum"}
    for scope, expected in ((None, 2 / 10), ("all_rows", 2 / 10), ("defined_rows", 2 / 6)):
        measure = Measure(
            metric="d.trips.late_sum", label="left over", denominator_scope=scope, **over
        )
        value, notes = share(known, measure)
        assert round(value, 6) == round(expected, 6), scope
        assert ("ratio.defined_rows" in notes) == (scope == "defined_rows")


def test_a_ratio_of_a_sum_compared_is_of_the_rows_it_compares():
    """The seats of the trips that were late, of the seats of those known to be late or not."""
    known = snapshot([TRIPS], metrics=[total("seats")])
    late = [Condition(table="d.trips", column="late", op=">", value="0")]
    for scope, expected in ((None, 1 / 10), ("defined_rows", 1 / 6)):
        measure = Measure(
            metric="d.trips.seats_sum",
            label="late",
            filters=late,
            divide_by="d.trips.seats_sum",
            denominator_scope=scope,
        )
        assert round(share(known, measure)[0], 6) == round(expected, 6), scope


@pytest.mark.parametrize("scope", ["all_rows", "defined_rows"])
def test_the_rows_of_the_highest_value_are_none_to_say(scope):
    highest = total("seats").model_copy(update={"aggregation": "max"})
    known = snapshot([TRIPS], metrics=[highest, total("late")])
    measure = Measure(
        metric="d.trips.late_sum",
        label="x",
        divide_by=highest.id,
        denominator_scope=scope,
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, QuerySpec(answerable=True, measures=[measure]))
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "measures[0].denominator_scope"}


def test_a_condition_on_no_measure_or_a_denominator_of_its_own_is_left_as_written():
    seats = Filter(column="seats", op=">", value="1")
    known = snapshot(
        [TRIPS],
        metrics=[
            TRIPS_N,
            count("big", seats),
            count("timed", Filter(column="late", op="is not null", value="")),
            LATE_N,
        ],
    )
    # An attribute compared: over every row (3 of 4).
    value, notes = share(known, Measure(metric="d.trips.big", label="x", divide_by=TRIPS_N.id))
    assert value == 0.75 and "ratio.defined_rows" not in notes
    # A denominator conditioning the measure itself: as written.
    value, notes = share(known, Measure(metric=LATE_N.id, label="x", divide_by="d.trips.timed"))
    assert round(value, 4) == round(1 / 3, 4) and "ratio.defined_rows" not in notes


def test_the_note_names_the_ratio_and_each_measure_its_denominator_counted_on():
    early = column("early", "bigint", "measure")
    late = column("late", "bigint", "measure", label="지연")
    trips = TRIPS.model_copy(update={"columns": [TRIPS.columns[0], late, early]})
    both = count("both", LATE, Filter(column="early", op="<", value="0"))
    known = snapshot([trips], metrics=[TRIPS_N, both])
    compiled = compile_plan(
        known,
        QuerySpec(
            answerable=True,
            measures=[Measure(metric=both.id, label="지연 비율", divide_by=TRIPS_N.id)],
        ),
    )
    [said] = [n for n in compiled.notes if n.code == "ratio.defined_rows"]
    # A column's label, else its name, each once, in the numerator's order.
    assert said.params == {"measure": "지연 비율", "columns": "지연, early"}


def test_the_reason_says_the_denominator_counted_not_every_row():
    """A reason saying "전체 운항 건수로 나눴습니다" beside SQL dividing by the flights with an
    arrival delay. A sentence naming the denominator (its label or a synonym, the
    numerator's names set aside) goes, the ratio.defined_rows note saying what it counted;
    others stay. 2026-12-03 (hardcoding audit B25): the sentence is found by the
    denominator's names, not by words for a whole count, and goes rather than being
    rewritten."""
    from core.query.defined_rows_said import defined_rows_unsaid

    trips = TRIPS_N.model_copy(update={"synonyms": ["운행"]})
    known = snapshot([TRIPS], metrics=[trips, LATE_N])
    spec = QuerySpec(
        answerable=True,
        reason=(
            "지연을 0분 초과로 읽어 late_trips를 전체 trips로 나눴습니다. "
            "모든 운행을 분모로 나눴습니다. 기간이 없어 전체 기간입니다."
        ),
        measures=[Measure(metric=LATE_N.id, label="지연 비율", divide_by=TRIPS_N.id)],
    )
    notes = list(compile_plan(known, spec).notes)
    assert "ratio.defined_rows" in [n.code for n in notes]
    said = defined_rows_unsaid(spec, known, notes).reason
    assert said == "기간이 없어 전체 기간입니다."
    # The numerator's own name holding the denominator's ("late_trips" holds "trips") names
    # the numerator alone.
    alone = spec.model_copy(update={"reason": "late_trips를 셌습니다."})
    assert defined_rows_unsaid(alone, known, notes).reason == "late_trips를 셌습니다."
    # No narrowed denominator: the model's words as they were.
    assert defined_rows_unsaid(spec, known, []).reason == spec.reason


def test_the_answer_shows_the_reason_as_counted():
    from datetime import date

    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    known = snapshot([TRIPS], metrics=[TRIPS_N, LATE_N])
    spec = QuerySpec(
        answerable=True,
        reason="late_trips를 전체 trips로 나눴습니다.",
        measures=[Measure(metric=LATE_N.id, label="지연 비율", divide_by=TRIPS_N.id)],
    )
    got = answer(
        "지연 비율은?", known, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["0.3"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    # The sentence saying what it divided by is the note's to say (defined_rows_said).
    assert "trips로 나눴습니다" not in (got.reason_shown or "")
    assert "ratio.defined_rows" in [n.code for n in got.notes]


def test_a_whole_count_selected_in_the_spec_or_its_definition_stays_whole():
    """The rows without a delay, included as the question and the total's definition
    say, stay in it (taken out, 33.3% for 25%)."""
    from test_query_semantics import _ran as ran

    # Its definition read as every row's by the analysis (2026-12-03, hardcoding audit A37:
    # its words are never matched for "전체" here).
    whole = TRIPS_N.model_copy(
        update={
            "description": "지연 값이 없어도 포함하는 전체 운행 건수",
            "denominator_scope": "all_rows",
        }
    )
    known = snapshot([TRIPS], metrics=[whole, LATE_N])
    measure = Measure(metric=LATE_N.id, label="지연 비율", divide_by=TRIPS_N.id)
    compiled = compile_plan(known, QuerySpec(answerable=True, measures=[measure]))
    assert ran(loaded(known, ROWS), compiled.sql) == [(0.25,)]
    assert "ratio.defined_rows" not in [n.code for n in compiled.notes]
    plain = snapshot([TRIPS], metrics=[TRIPS_N, LATE_N])
    compiled = compile_plan(
        plain,
        QuerySpec(
            answerable=True,
            measures=[measure.model_copy(update={"denominator_scope": "all_rows"})],
        ),
        question="전체 운행 중 지연된 운행 비율은?",
    )
    assert ran(loaded(plain, ROWS), compiled.sql) == [(0.25,)]


def test_a_whole_period_is_no_whole_count():
    """The words "전체 기간" say the period, not the rows counted."""
    from test_query_semantics import _ran as ran

    known = snapshot([TRIPS], metrics=[TRIPS_N, LATE_N])
    measure = Measure(metric=LATE_N.id, label="지연 비율", divide_by=TRIPS_N.id)
    for question in (
        "전체 기간의 지연 비율은?",
        "all time share of late trips?",
        "모든 기간 지연 비율",
    ):
        compiled = compile_plan(
            known, QuerySpec(answerable=True, measures=[measure]), question=question
        )
        assert ran(loaded(known, ROWS), compiled.sql) == [(1 / 3,)], question
    compiled = compile_plan(
        known,
        QuerySpec(
            answerable=True,
            measures=[measure.model_copy(update={"denominator_scope": "all_rows"})],
        ),
        question="전체 운행 중 지연 비율은?",
    )
    assert ran(loaded(known, ROWS), compiled.sql) == [(0.25,)]


@pytest.mark.parametrize(
    "question",
    [
        "지연 비율은?",
        "지연 비율은? 답변의 모든 숫자를 소수점 둘째 자리로 표시해줘.",
        "Show the share of delayed trips. Round all numbers to two decimals.",
        "遅延の割合は? すべての数値を小数点以下2桁で表示してください。",
        "전체 기간의 지연 비율은?",
        "전체 운행 중 지연 비율은?",
    ],
)
def test_question_prose_never_changes_the_population_of_the_same_spec(question):
    known = snapshot([TRIPS], metrics=[TRIPS_N, LATE_N])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=LATE_N.id, label="지연 비율", divide_by=TRIPS_N.id)],
    )
    plain = compile_plan(known, spec)
    asked = compile_plan(known, spec, question=question)
    assert asked.sql == plain.sql
    assert _ran(loaded(known, ROWS), asked.sql) == [(1 / 3,)]


@pytest.mark.parametrize(
    ("scope", "definition", "expected"),
    [
        ("all_rows", None, 1 / 4),
        ("defined_rows", None, 1 / 3),
        ("defined_rows", "all_rows", 1 / 3),
        (None, None, 1 / 3),
        (None, "all_rows", 1 / 4),
    ],
)
def test_explicit_denominator_population_is_checked_by_the_independent_oracle(
    scope, definition, expected
):
    from oracle.engine import differ

    denominator = TRIPS_N.model_copy(update={"denominator_scope": definition})
    known = snapshot([TRIPS], metrics=[denominator, LATE_N])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                metric=LATE_N.id,
                label="지연 비율",
                divide_by=TRIPS_N.id,
                denominator_scope=scope,
            )
        ],
    )
    result = differ(known, spec, ROWS)
    assert result.kind == "match", result
    # Hand-counted: one positive delay, three known delays, four trips in total.
    # Compiler/interpreter agreement alone could hide the same mistake in both.
    assert result.actual == [(expected,)]
    assert [row.values for row in result.expected.rows] == [(expected,)]


def test_an_explicit_defined_population_overrides_a_whole_registered_definition():
    whole = TRIPS_N.model_copy(update={"denominator_scope": "all_rows"})
    known = snapshot([TRIPS], metrics=[whole, LATE_N])
    measure = Measure(
        metric=LATE_N.id,
        label="지연 비율",
        divide_by=TRIPS_N.id,
        denominator_scope="defined_rows",
    )
    value, notes = share(known, measure)
    assert value == 1 / 3
    assert "ratio.defined_rows" in notes


@pytest.mark.parametrize("kind", ["sum_distinct", "equality", "membership", "attribute_equality"])
@pytest.mark.parametrize("scope", [None, "all_rows", "defined_rows"])
def test_explicit_population_is_not_lost_to_automatic_denominator_heuristics(kind, scope):
    from oracle.engine import differ

    trips = TRIPS.model_copy(
        update={"columns": [*TRIPS.columns, column("rider", "string", "identifier")]}
    )
    rows = {"d.trips": [(*row, f"rider-{i}") for i, row in enumerate(ROWS["d.trips"])]}
    if kind == "sum_distinct":
        denominator = MetricKnowledge(
            id="d.trips.riders", name="riders", label="이용자", table="d.trips",
            aggregation="count_distinct", target_column="rider", time_column=None,
        )  # fmt: skip
        numerator = MetricKnowledge(
            id="d.trips.total_delay", name="total_delay", label="지연 합", table="d.trips",
            aggregation="sum", target_column="late", time_column=None,
        )  # fmt: skip
        # Delay sum is 2. Four distinct riders, three with a known delay.
        expected = 2 / 3 if scope == "defined_rows" else 2 / 4
    else:
        if kind == "attribute_equality":
            trips = trips.model_copy(
                update={
                    "columns": [
                        c.model_copy(update={"role": "attribute"}) if c.name == "late" else c
                        for c in trips.columns
                    ]
                }
            )
        denominator = TRIPS_N
        condition = Filter(
            column="late",
            op="in" if kind == "membership" else "=",
            value=["0"] if kind == "membership" else "0",
        )
        numerator = count("on_time", condition)
        # Exactly one zero delay, three known delays, four trips.
        expected = 1 / 3 if scope == "defined_rows" else 1 / 4
    known = snapshot([trips], metrics=[denominator, numerator])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                metric=numerator.id,
                label="비율",
                divide_by=denominator.id,
                denominator_scope=scope,
            )
        ],
    )
    result = differ(known, spec, rows)
    assert result.kind == "match", result
    assert result.actual == [(expected,)]
    assert [row.values for row in result.expected.rows] == [(expected,)]
    if scope == "defined_rows":
        from datetime import date

        from test_query import FakeModel
        from test_query_semantics import on_duck

        from core.query.answer import answer

        answered = answer(
            "값이 있는 행을 기준으로 비율을 알려줘",
            known,
            client=FakeModel(spec.model_dump(mode="json")),
            model_id="scripted",
            run_sql=on_duck(known, rows),
            today=date(2026, 11, 5),
        )
        assert answered.status == "answered", answered.message
        assert float(answered.rows[0][0]) == pytest.approx(expected)
        assert answered.spec.measures[0].denominator_scope == "defined_rows"


@pytest.mark.parametrize("null_filter", [False, True])
def test_an_explicit_defined_population_without_a_value_to_define_is_refused(null_filter):
    from oracle.interpreter import Undefined, interpret

    from core.query.plan import PlanRefusal

    numerator = (
        count("unknown", Filter(column="late", op="is null", value="")) if null_filter else TRIPS_N
    )
    known = snapshot([TRIPS], metrics=[TRIPS_N, numerator] if null_filter else [TRIPS_N])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                metric=numerator.id,
                label="비율",
                divide_by=TRIPS_N.id,
                denominator_scope="defined_rows",
            )
        ],
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params["field"] == "denominator_scope"
    with pytest.raises(Undefined, match=r"denominator_scope\.unsupported"):
        interpret(known, spec, ROWS)


def test_normalization_preserves_an_unsupported_explicit_population():
    from oracle.interpreter import Undefined, interpret

    from core.query.plan import PlanRefusal
    from core.query.settle import settle

    known = snapshot([TRIPS], metrics=[TRIPS_N])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=TRIPS.id,
                aggregation="count",
                label="운행",
                denominator_scope="defined_rows",
            )
        ],
    )
    settled = settle(known, spec)
    assert settled.measures[0].denominator_scope == "defined_rows"
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, settled)
    assert refused.value.code == "plan.unplanned"
    with pytest.raises(Undefined, match=r"denominator_scope\.unsupported"):
        interpret(known, settled, ROWS)


def test_a_sum_of_a_measure_over_a_count_of_rows_is_their_average():
    """A figure "운항당 평균 출발 지연" is no sum of the delays over every flight, the cancelled
    ones (no delay) counted as none: 1 of 4 rows' empty value would be divided too."""
    total = MetricKnowledge(
        id="d.trips.per_trip", name="per_trip", label="운행당 지연", table="d.trips",
        aggregation="sum", target_column="late", filters=[], time_column=None,
        divide_by=TRIPS_N.id,
    )  # fmt: skip
    known = snapshot([TRIPS], metrics=[TRIPS_N, total])
    value, notes = share(known, Measure(metric=total.id, label="운행당 지연"))
    assert round(value, 4) == round(2 / 3, 4) and "ratio.defined_rows" in notes
    # A sum of an attribute is left as written: over every row.
    seats = total.model_copy(update={"id": "d.trips.seats", "target_column": "seats"})
    value, notes = share(
        snapshot([TRIPS], metrics=[TRIPS_N, seats]), Measure(metric=seats.id, label="x")
    )
    assert value == 2.5 and "ratio.defined_rows" not in notes


def test_a_sum_over_a_count_of_other_dated_rows_is_left_as_written():
    """The approved per-shipment amount: the orders' amount by order date over the
    shipments by shipment date, two populations, not an average of one."""
    trips = TRIPS.model_copy(update={"columns": [*TRIPS.columns, column("on", "string", "time")]})
    dated = TRIPS_N.model_copy(update={"time_column": "on"})
    total = MetricKnowledge(
        id="d.trips.per_trip", name="per_trip", label="운행당 지연", table="d.trips",
        aggregation="sum", target_column="late", filters=[], time_column=None,
        divide_by=TRIPS_N.id,
    )  # fmt: skip
    compiled = compile_plan(
        snapshot([trips], metrics=[dated, total]),
        QuerySpec(answerable=True, measures=[Measure(metric=total.id, label="x")]),
    )
    assert "ratio.defined_rows" not in [n.code for n in compiled.notes]


def test_a_sum_over_a_count_of_an_entity_keeps_every_one():
    """ARPU (revenue over the players active) must not divide by the paying players
    alone, a sum over a count read as an average. A count of an entity's values (not one
    a row) is no count of the rows the sum is read on."""
    from core.knowledge.namesakes import per_row

    trips = TRIPS.model_copy(
        update={"columns": [*TRIPS.columns, column("rider", "string", "identifier")]}
    )
    riders = MetricKnowledge(
        id="d.trips.riders", name="riders", label="이용자 수", table="d.trips",
        aggregation="count_distinct", target_column="rider", filters=[], time_column=None,
    )  # fmt: skip
    per_rider = MetricKnowledge(
        id="d.trips.per_rider", name="per_rider", label="이용자당 지연", table="d.trips",
        aggregation="sum", target_column="late", filters=[], time_column=None,
        divide_by=riders.id,
    )  # fmt: skip
    known = snapshot([trips], metrics=[riders, per_rider])
    compiled = compile_plan(
        known, QuerySpec(answerable=True, measures=[Measure(metric=per_rider.id, label="x")])
    )
    rows = {
        "d.trips": [("a", 5, 1, "u1"), ("b", -3, 2, "u2"), ("c", 0, 3, "u3"), ("d", None, 4, "u4")]
    }
    [[value]] = _ran(loaded(known, rows), compiled.sql)
    assert value == 0.5 and "ratio.defined_rows" not in [n.code for n in compiled.notes]
    assert not per_row(per_rider, {m.id: m for m in known.metrics}, {trips.id: trips})


def test_an_explicit_defined_population_reads_only_its_own_compared_values():
    """An existence check on another table is no compared value: it neither defines the
    population nor refuses it, and the conditions after it are still read."""
    from core.query.plan.resolve_fields import _defined_rows

    numerator = [
        Condition(table="d.other", column="id", op="is not null"),
        Condition(table="d.trips", column="late", op=">", value="0"),
    ]
    found = _defined_rows(TRIPS, numerator, TRIPS_N, "defined_rows")
    assert found == [Condition(table="d.trips", column="late", op="is not null")]


def test_an_explicit_defined_population_compared_on_another_table_is_refused_by_name():
    from core.query.plan.errors import Unsupported
    from core.query.plan.resolve_fields import _defined_rows

    numerator = [Condition(table="d.other", column="late", op=">", value="0")]
    with pytest.raises(Unsupported) as refused:
        _defined_rows(TRIPS, numerator, TRIPS_N, "defined_rows")
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "denominator_scope"}


def test_expression_average_uses_its_stated_population_in_each_measure():
    from oracle.interpreter import interpret

    from core.query.spec import Expression

    known = snapshot([TRIPS])
    expression = Expression(column={"table": TRIPS.id, "column": "late"})
    avg = Measure(table=TRIPS.id, label="Ordinary", aggregation="avg", expression=expression)
    all_rows = avg.model_copy(update={"label": "All trips", "denominator_scope": "all_rows"})
    defined = avg.model_copy(
        update={"label": "Measured trips", "denominator_scope": "defined_rows"}
    )
    selected = all_rows.model_copy(
        update={
            "label": "Selected trips",
            "filters": [Condition(table=TRIPS.id, column="seats", op=">=", value="2")],
        }
    )
    spec = QuerySpec(answerable=True, measures=[avg, all_rows, defined, selected])
    plan = compile_plan(known, spec)
    expected = (2 / 3, 0.5, 2 / 3, -1.0)
    assert _ran(loaded(known, ROWS), plan.sql)[0] == pytest.approx(expected)
    assert interpret(known, spec, ROWS).rows[0].values == pytest.approx(expected)
    notes = [n.params["measure"] for n in plan.notes if n.code == "ratio.expression_all_rows"]
    assert sorted(notes) == ["All trips", "Selected trips"]


@pytest.mark.parametrize("values", [[], [None], [2**62, 2**62, None]])
def test_all_row_average_handles_empty_unknown_and_large_inputs(values):
    from oracle.interpreter import interpret

    from core.query.spec import Expression

    known = snapshot([TRIPS])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=TRIPS.id,
                label="Delay",
                aggregation="avg",
                expression=Expression(column={"table": TRIPS.id, "column": "late"}),
                denominator_scope="all_rows",
            )
        ],
    )
    rows = {TRIPS.id: [(str(i), value, 1) for i, value in enumerate(values)]}
    expected = None if not any(v is not None for v in values) else 2**63 / 3
    plan = compile_plan(known, spec)
    assert _ran(loaded(known, rows), plan.sql)[0][0] == expected
    assert interpret(known, spec, rows).rows[0].values[0] == expected


def test_all_row_average_keeps_an_unmatched_record_and_checks_parent_cardinality():
    from oracle.interpreter import Undefined, interpret
    from test_query_semantics import join

    from core.query.plan import PlanRefusal
    from core.query.spec import Expression

    readings = table(
        "d.readings", [column("id", "string", "identifier"), column("value", "double", "measure")]
    )
    edge = join(TRIPS.id, readings.id, ("id", "id"))
    numbers = {TRIPS.id: ROWS[TRIPS.id], readings.id: [("a", 12.0)]}
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=TRIPS.id,
                label="Per trip",
                aggregation="avg",
                expression=Expression(column={"table": readings.id, "column": "value"}),
                denominator_scope="all_rows",
            )
        ],
    )
    unique = snapshot([TRIPS, readings], [edge.model_copy(update={"parent_unique": True})])
    assert _ran(loaded(unique, numbers), compile_plan(unique, spec).sql) == [(3.0,)]
    assert interpret(unique, spec, numbers).rows[0].values == (3.0,)

    repeated = snapshot(
        [TRIPS, readings], [edge.model_copy(update={"parent_unique": False, "parent_repeats": 1})]
    )
    numbers[readings.id].append(("a", 30.0))
    with pytest.raises(PlanRefusal, match=r"plan\.unplanned"):
        compile_plan(repeated, spec)
    with pytest.raises(Undefined, match=r"denominator_scope\.unsupported"):
        interpret(repeated, spec, numbers)
