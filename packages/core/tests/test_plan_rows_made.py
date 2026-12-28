"""What a subject's rows in another table come to, where one aggregate of a column does not say it
(definition table rows_in.made): a number made of figures of those rows, each over the rows its own
conditions keep, and whose they are said by the row each belongs to. Code writes it for a definition
it holds a question to; the writer of a question is shown none of it. Synthetic tables."""

import json
from dataclasses import replace
from datetime import date

import pytest
from oracle.engine import differ
from pydantic import TypeAdapter, ValidationError
from sqlglot import exp, parse_one
from test_query_semantics import (
    TODAY,
    _plain,
    _ran,
    column,
    compiled,
    join,
    loaded,
    snapshot,
    table,
)

from core.knowledge.model import MODEL
from core.query import intent
from core.query.definition_choice import _query_reads
from core.query.plan import PlanRefusal
from core.query.plan.bound import BoundComing
from core.query.plan.check import check_i1, check_i6
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import Filter, SemiJoin, walk
from core.query.plan.resolve import resolve
from core.query.plan.single import plan_single
from core.query.spec import (
    SPREADS,
    Condition,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
)
from core.query.untold_values import spec_conditions

GUIDES = table(
    "tour.guides",
    [column("guide_id", "string", "identifier"), column("town", "string", "code")],
    role="dimension",
    key_columns=["guide_id"],
    key_verified=True,
)
TRIPS = table(
    "tour.trips",
    [
        column("trip_id", "string", "identifier"),
        column("guide_id", "string", "identifier"),
        column("state", "string", "code"),
        column("fare", "decimal(12,2)", "measure"),
        column("held_on", "date", "time"),
    ],
    key_columns=["trip_id"],
    key_verified=True,
)
STOPS = table(
    "tour.stops",
    [
        column("stop_id", "string", "identifier"),
        column("trip_id", "string", "identifier"),
        column("minutes", "bigint", "measure"),
        column("steps", "bigint", "measure"),
        column("kind", "string", "code"),
    ],
    key_columns=["stop_id"],
    key_verified=True,
)
OF_GUIDE = join("tour.trips", "tour.guides", ("guide_id", "guide_id"))
OF_TRIP = join("tour.stops", "tour.trips", ("trip_id", "trip_id"))
KNOWN = snapshot([GUIDES, TRIPS, STOPS], [OF_GUIDE, OF_TRIP])
JUNE, JULY = date(2026, 6, 3), date(2026, 7, 3)
ROWS: dict[str, list[tuple]] = {
    "tour.guides": [("g1", "Bern"), ("g2", "Bern"), ("g3", "Oslo"), ("g4", "Oslo"), ("g5", None)],
    "tour.trips": [
        # g1: two of three were cut short; g2: none was; g3: its one was; g4: no trip.
        ("t1", "g1", "cut", 10, JUNE),
        ("t2", "g1", "cut", 20, JULY),
        ("t3", "g1", "done", 70, JULY),
        ("t4", "g2", "done", 40, JUNE),
        ("t5", "g3", "cut", None, JULY),
        ("t6", None, "cut", 900, JUNE),  # no one's
        ("t7", "g5", "done", 50, JULY),
    ],
    "tour.stops": [
        ("s1", "t1", 10, 100, "view"),
        ("s2", "t2", 20, 300, "food"),
        ("s3", "t4", 5, 0, "view"),
        ("s4", "t5", None, 400, "view"),
        ("s5", "t6", 999, 999, "view"),
        ("s6", "gone", 999, 999, "view"),  # of a trip that is not there
        ("s7", "t7", 30, 30, "food"),
    ],
}
GUIDE_COUNT = Measure(table="tour.guides", aggregation="count", label="guides")


def cond(col: str, op: str, value: object = "", of: str = "tour.trips") -> dict:
    return {"table": of, "column": col, "op": op, "value": value}


def at(i: int) -> dict:
    return {"measure": i}


def num(value: float) -> dict:
    return {"number": value}


def ref(name: str, of: str = "tour.stops") -> dict:
    return {"column": {"table": of, "column": name}}


def two(op: str, left: dict, right: dict) -> dict:
    return {"op": op, "left": left, "right": right}


def made(op: str, value: float, *figures: dict, of: str = "tour.trips", **more) -> RowsIn:
    """The guides whose rows of `of` come to so much, over every day."""
    limit = {k: more.pop(k) for k in ("formula", "by") if k in more}
    having = {"aggregation": "made", "figures": list(figures), "op": op, "value": value, **limit}
    said = {"table": of, "subject": "tour.guides", "within": "ever", "having": having}
    return RowsIn.model_validate(said | more)


def kept(rows: RowsIn, known=KNOWN, held=None) -> str:
    """The guides `rows` keeps, by their numbers."""
    asked = QuerySpec(
        answerable=True,
        measures=[GUIDE_COUNT],
        dimensions=[Dimension(table="tour.guides", column="guide_id", label="guide")],
        rows_in=[rows],
    )
    found = _ran(loaded(known, held or ROWS), compiled(known, asked).sql)
    return "".join(sorted(str(guide)[1:] for guide, _ in found))


def refused(rows: RowsIn, known=KNOWN) -> str:
    with pytest.raises(PlanRefusal) as found:
        compiled(known, QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows]))
    return found.value.code


CUT = {"aggregation": "count", "filters": [cond("state", "=", "cut")]}
TRIP_COUNT = {"aggregation": "count"}
PERCENT = two("*", two("/", at(0), at(1)), num(100))
CUT_FARES = {"aggregation": "sum", "column": "fare", "filters": [cond("state", "=", "cut")]}


# ---- what it comes to ----------------------------------------------------------------


def test_a_share_of_a_subjects_rows_is_held_to_a_limit():
    assert kept(made(">", 50, CUT, TRIP_COUNT, formula=PERCENT)) == "13"
    assert kept(made("<=", 50, CUT, TRIP_COUNT, formula=PERCENT)) == "25"
    # Those left out by it are every other, one of no trip among them.
    assert kept(made(">", 50, CUT, TRIP_COUNT, formula=PERCENT, present=False)) == "245"


def test_it_is_compared_at_the_digits_it_is_shown_with():
    """7 of 100, times 100, is 7.000000000000001 as a double."""
    assert 7 / 100 * 100 > 7
    trips = [(f"t{i}", "g1", "cut" if i < 7 else "done", 1, JUNE) for i in range(100)]
    held = {**ROWS, "tour.trips": trips}
    found = {
        op: kept(made(op, 7, CUT, TRIP_COUNT, formula=PERCENT), held=held)
        for op in ("=", "!=", ">", ">=", "<", "<=")
    }
    assert found == {"=": "1", "!=": "", ">": "", ">=": "1", "<": "", "<=": "1"}
    # A limit written with more digits than that is another number.
    assert kept(made(">", 6.9999999999999, CUT, TRIP_COUNT, formula=PERCENT), held=held) == "1"


def test_a_sum_or_a_count_of_no_kept_row_is_0_and_a_subject_of_no_row_is_none_of_them():
    assert kept(made("<", 30, CUT_FARES)) == "25"  # g1's come to 30, g3's is not known
    assert kept(made("=", 0, CUT)) == "25"
    assert kept(made("=", 0, CUT, present=False)) == "134"
    # What it is made of besides may have no value, and then it has none.
    whole = {"aggregation": "sum", "column": "fare"}
    assert kept(made(">=", 0, CUT_FARES, whole, formula=PERCENT)) == "125"


@pytest.mark.parametrize("op", ["=", "!=", ">", "<="])
def test_what_no_kept_row_has_a_value_for_compares_so_with_nothing(op):
    average = {"aggregation": "avg", "column": "fare", "filters": [cond("state", "=", "done")]}
    assert set(kept(made(op, 55, average))) <= set("125")
    found = {name: kept(made(name, 55, average)) for name in ("=", "!=", ">", "<=")}
    assert found == {"=": "", "!=": "125", ">": "1", "<=": "25"}
    by_none = two("/", at(1), at(0))  # over how many were cut: 0 of g2's and g5's
    assert set(kept(made(op, 1.5, CUT, TRIP_COUNT, formula=by_none))) <= set("13")


@pytest.mark.parametrize(
    ("figure", "values"),
    [
        ({"aggregation": "sum", "column": "fare"}, {"1": 100, "2": 40, "5": 50}),
        ({"aggregation": "median", "column": "fare"}, {"1": 20, "2": 40, "5": 50}),
        ({"aggregation": "p90", "column": "fare"}, {"1": 70, "2": 40, "5": 50}),
        ({"aggregation": "max", "column": "fare"}, {"1": 70, "2": 40, "5": 50}),
        ({"aggregation": "count", "column": "fare"}, {"1": 3, "2": 1, "3": 0, "5": 1}),
        ({"aggregation": "count_distinct", "column": "state"}, {"1": 2, "2": 1, "3": 1, "5": 1}),
        ({"aggregation": "var_pop", "column": "fare"}, {"1": 688.888888888889, "2": 0, "5": 0}),
        ({"aggregation": "stddev_samp", "column": "fare"}, {"1": 32.1455025366432}),
    ],
)
def test_each_aggregate_is_the_one_a_figure_of_a_question_is(figure, values):
    """The values are those of each guide's trips; a guide not among them has none, or no trip."""
    for guide, value in values.items():
        assert guide in kept(made("=", value, figure))
    known = sorted(values)
    assert kept(made(">=", -1, figure)) == "".join(known)


def test_the_middle_of_a_subjects_rows_is_halfway_between_two_and_stands_beside_other_figures():
    """definition table agg.median: g1's fares 10, 20, 70 and 90, g2's 40, g3's none known, g5's
    50; a trip of no guide is no one's."""
    middle = {"aggregation": "median", "column": "fare"}
    held = {**ROWS, "tour.trips": [*ROWS["tour.trips"], ("t8", "g1", "cut", 90, JULY)]}
    assert kept(made("=", 45, middle), held=held) == "1"
    assert kept(made("<=", 45, middle), held=held) == "12"
    assert kept(made("<=", 45, middle, present=False), held=held) == "345"
    # Of the rows its own condition keeps (g1: 10, 20, 90; g3: none known; no other has one), and
    # beside a figure of other rows: twice the middle against the whole.
    of_cut = {**middle, "filters": [cond("state", "=", "cut")]}
    assert kept(made(">", 0, of_cut), held=held) == "1"
    whole = {"aggregation": "sum", "column": "fare"}
    twice = two("-", two("*", at(0), num(2)), at(1))
    assert kept(made("=", 20 * 2 - 190, of_cut, whole, formula=twice), held=held) == "1"
    # Two middles, and how many rows there are: none is asked of what the other keeps.
    between = two("-", at(0), at(1))
    assert kept(made("=", 25, middle, of_cut, formula=between), held=held) == "1"
    many = two("*", at(2), two("/", at(0), at(1)))
    assert kept(made("=", 4 * 45 / 20, middle, of_cut, TRIP_COUNT, formula=many), held=held) == "1"
    # Of rows whose guide the trip each belongs to says: g1's stops 10 and 20, g2's 5, g5's 30.
    by = {"table": "tour.trips", "column": "guide_id"}
    minutes = {"aggregation": "median", "column": "minutes"}
    assert kept(made("=", 15, minutes, of="tour.stops", by=by)) == "1"
    assert kept(made(">=", 15, minutes, of="tour.stops", by=by)) == "15"


def test_a_number_computed_on_each_row_a_parents_column_and_a_tree_are_read_as_a_figures_are():
    pace = two("/", ref("steps"), ref("minutes"))
    by = {"table": "tour.trips", "column": "guide_id"}
    fastest = {"aggregation": "max", "expression": pace}
    # g1: 100/10 and 300/20; g2: 0/5; g3: of no minutes; g5: 30/30.
    assert kept(made(">", 1, fastest, of="tour.stops", by=by)) == "1"
    assert kept(made("<=", 1, fastest, of="tour.stops", by=by)) == "25"
    either = {"any_of": [cond("kind", "=", "food", "tour.stops"), cond("state", "=", "cut")]}
    steps = {"aggregation": "sum", "column": "steps", "filters": [either]}
    assert kept(made(">", 100, steps, of="tour.stops", by=by)) == "13"
    assert kept(made("=", 0, steps, of="tour.stops", by=by)) == "2"
    # Of a row they belong to that nothing else reads: whose the trips are is their own column.
    there = {**TRIP_COUNT, "filters": [cond("town", "=", "Bern", "tour.guides")]}
    assert kept(made(">", 0, there)) == "12"
    assert kept(made("=", 0, there)) == "35"


@pytest.mark.parametrize(
    "by",
    [
        {"table": "tour.trips", "column": "guide_id"},
        {"table": "tour.guides", "column": "guide_id"},
        {"table": "tour.trips", "column": "guide_id", "via": [OF_TRIP.id]},
    ],
)
def test_whose_the_rows_are_may_be_said_by_the_row_each_belongs_to(by):
    """A stop of no trip, and one of a trip of no guide, are no one's."""
    average = {"aggregation": "avg", "column": "minutes"}
    assert kept(made(">=", 15, average, of="tour.stops", by=by)) == "15"
    assert kept(made(">=", 15, average, of="tour.stops", by=by, present=False)) == "234"
    # Of the stops counted themselves, those of such a guide: s1, s2 and s7.
    stops = Measure(table="tour.stops", aggregation="count", label="stops")
    rows = made(">=", 15, average, of="tour.stops", by=by)
    spec = QuerySpec(answerable=True, measures=[stops], rows_in=[rows])
    assert _ran(loaded(KNOWN, ROWS), compiled(KNOWN, spec).sql) == [(3,)]
    trips = stops.model_copy(update={"table": "tour.trips"})
    spec = QuerySpec(answerable=True, measures=[trips], rows_in=[rows])
    assert _ran(loaded(KNOWN, ROWS), compiled(KNOWN, spec).sql) == [(4,)]


def test_of_two_ways_to_the_row_each_belongs_to_the_one_written_is_followed():
    """A stop lies between two trips: whose it is by the one before it, and by the one after."""
    stops = STOPS.model_copy(
        update={"columns": [*STOPS.columns, column("next_trip", "string", "identifier")]}
    )
    after = join("tour.stops", "tour.trips", ("next_trip", "trip_id")).model_copy(
        update={"id": "the trip after"}
    )
    known = snapshot([GUIDES, TRIPS, stops], [OF_GUIDE, OF_TRIP, after])
    held = {**ROWS, "tour.stops": [(*s, "t4") for s in ROWS["tour.stops"]]}  # t4 is of g2
    whose = {"table": "tour.trips", "column": "guide_id"}
    average = {"aggregation": "avg", "column": "minutes"}

    def by(way: str) -> RowsIn:
        return made(">=", 15, average, of="tour.stops", by=whose | {"via": [way]})

    assert kept(by(OF_TRIP.id), known, held) == "15"
    assert kept(by(after.id), known, held) == "2"
    unsaid = made(">=", 15, average, of="tour.stops", by=whose)
    assert refused(unsaid, known) == "path.ambiguous"


def test_of_two_relations_to_the_subject_the_rows_are_of_it_by_the_one_named():
    """Who led a trip, and who went second; a question of the trips themselves says neither."""
    trips = TRIPS.model_copy(
        update={"columns": [*TRIPS.columns, column("second_id", "string", "identifier")]}
    )
    second = join("tour.trips", "tour.guides", ("second_id", "guide_id")).model_copy(
        update={"id": "the second guide"}
    )
    known = snapshot([GUIDES, trips, STOPS], [OF_GUIDE, second, OF_TRIP])
    went = ["g4", "g4", None, "g1", "g2", "g4", "gone"]
    held = {
        **ROWS,
        "tour.trips": [(*t, g) for t, g in zip(ROWS["tour.trips"], went, strict=True)],
    }

    def by(name: str, **more) -> RowsIn:
        of = {"table": "tour.trips", "column": name}
        return made(">=", 2, TRIP_COUNT, by=of, **more)

    assert (kept(by("guide_id"), known, held), kept(by("second_id"), known, held)) == ("1", "4")
    assert kept(by("second_id", present=False), known, held) == "1235"
    assert refused(made(">=", 2, TRIP_COUNT), known) == "rows_in.tie"
    for of in ("tour.trips", "tour.stops"):
        rows = Measure(table=of, aggregation="count", label="rows")
        spec = QuerySpec(answerable=True, measures=[rows], rows_in=[by("second_id")])
        assert differ(known, spec, held).refusal.startswith("rows_in.tie:")
    asked = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[by("second_id")])
    assert differ(known, asked, held).kind == "match"


def test_of_the_questions_days_or_of_days_of_their_own():
    asked = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="tour.trips", aggregation="count_distinct", column="guide_id", label="n")
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
        rows_in=[made(">", 0, CUT, TRIP_COUNT, formula=PERCENT, within="question")],
    )
    [(guides,)] = _ran(loaded(KNOWN, ROWS), compiled(KNOWN, asked).sql)
    assert guides == 2  # in July g1's t2 and g3's t5 were cut short
    june = {"start": "2026-06-01", "end": "2026-06-30"}
    rows = made("=", 0, CUT, TRIP_COUNT, formula=PERCENT, within="question", period=june)
    assert kept(rows) == "2"


# ---- what it cannot be ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("rows", "code"),
    [
        # Whose they are said by a column that names no guide, or by a table no way leads to.
        (made(">", 1, TRIP_COUNT, by={"table": "tour.guides", "column": "town"}), "rows_in.tie"),
        (made(">", 1, TRIP_COUNT, by={"table": "tour.trips", "column": "trip_id"}), "rows_in.tie"),
        (
            made(">", 1, TRIP_COUNT, by={"table": "tour.stops", "column": "trip_id"}),
            "rows_in.tie",
        ),
        (made(">", 1, {"aggregation": "sum"}), "rows_in.having_column"),
        (made(">", 1, {"aggregation": "sum", "column": "state"}), "rows_in.having_number"),
        (made(">", 1, {"aggregation": "var_pop", "column": "state"}), "measure.not_number"),
        (
            made(">", 1, CUT | {"filters": [cond("kind", "=", "food", "tour.stops")]}),
            "path.none",
        ),
        (made(">", 1, CUT | {"filters": [cond("kind", "=", "food")]}), "column.unknown"),
    ],
)
def test_each_refusal_is_its_own_code(rows, code):
    assert refused(rows) == code


def _by_day(role: str, *more, **extra):
    columns = [*TRIPS.columns, column("base_dt", "string", "time", partition_key=True), *more]
    return TRIPS.model_copy(
        update={
            "columns": columns,
            "role": role,
            "temporal_partition_keys": ["base_dt"],
            "latest_partition": {"base_dt": "2026-07-31"},
            "key_columns": ["base_dt", "trip_id"],
            **extra,
        }
    )


def test_a_state_written_each_day_is_added_up_over_one_of_them_alone():
    """I8, as an aggregate of a column (rows_in.having_days); the most and how many different
    ones are the same however many of the days are read."""
    known = snapshot([GUIDES, _by_day("snapshot"), STOPS], [OF_GUIDE])
    several = {"within": "question", "period": {"start": "2026-07-30", "end": "2026-07-31"}}
    one = {"within": "question", "period": {"start": "2026-07-31", "end": "2026-07-31"}}
    most = {"aggregation": "max", "column": "fare"}
    states = {"aggregation": "count_distinct", "column": "state"}
    for figure in (
        CUT,
        {"aggregation": "stddev_pop", "column": "fare"},
        {"aggregation": "median", "column": "fare"},
    ):
        rows = made(">", 1, most, figure, formula=two("+", at(0), at(1)), **several)
        assert refused(rows, known) == "rows_in.having_days"
    trips = [
        ("t1", "g1", "cut", 10, JUNE, "2026-07-30"),
        ("t1", "g1", "done", 30, JUNE, "2026-07-31"),
        ("t2", "g2", "done", 30, JUNE, "2026-07-31"),
    ]
    held = {**ROWS, "tour.trips": trips}
    both = made("=", 32, most, states, formula=two("+", at(0), at(1)), **several)
    assert kept(both, known, held) == "1"
    assert kept(made("=", 0, CUT, **one), known, held) == "12"


def test_a_parents_state_of_the_newest_day_is_not_that_of_rows_of_days_of_their_own():
    """join.snapshot_day, for whose the rows are and for what they come to."""
    stops = STOPS.model_copy(
        update={"columns": [*STOPS.columns, column("seen_on", "date", "time")]}
    )
    known = snapshot([GUIDES, _by_day("snapshot"), stops], [OF_GUIDE, OF_TRIP])
    by = {"table": "tour.trips", "column": "guide_id"}
    average = {"aggregation": "avg", "column": "minutes"}
    days = {"within": "question", "period": {"start": "2026-07-01", "end": "2026-07-31"}}
    rows = made(">=", 15, average, of="tour.stops", by=by, **days)
    assert refused(rows, known) == "join.day_unmatched"
    trips = [(*t, "2026-07-31") for t in ROWS["tour.trips"]]
    held = {**ROWS, "tour.trips": trips, "tour.stops": [(*s, JULY) for s in ROWS["tour.stops"]]}
    whole = made(">=", 15, average, of="tour.stops", by=by)
    assert kept(whole, known, held) == "15"  # of every day: as the trips are now, and said so
    asked = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[whole])
    assert "join.newest_day" in [n.code for n in compiled(known, asked).notes]


def test_two_that_keep_and_leave_out_the_same_subjects_contradict_each_other():
    either = {"any_of": [cond("state", "=", "cut"), cond("fare", ">", "50")]}
    rows = made(">", 1, CUT | {"filters": [either]})
    other = rows.model_copy(update={"present": False})
    with pytest.raises(PlanRefusal) as found:
        compiled(KNOWN, QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows, other]))
    assert found.value.code == "rows_in.opposite"


# ---- what the writer is shown, and what a spec may hold --------------------------------


@pytest.mark.parametrize(
    "tool", [lambda: intent.tool_spec(), lambda: intent.tool_spec(membership=True)]
)
def test_the_writer_is_shown_one_aggregate_of_a_column_alone(tool):
    schema = json.dumps(tool()["toolSpec"]["inputSchema"]["json"])
    assert "RowsHaving" in schema
    assert "RowsFigure" not in schema
    shown = TypeAdapter(RowsHaving).json_schema()
    assert set(shown["properties"]) == {"aggregation", "column", "op", "value"}
    assert shown["properties"]["aggregation"]["enum"] == [
        *("sum", "count", "count_distinct", "avg", "min", "max")
    ]
    assert not any(name in json.dumps(shown) for name in ("made", *SPREADS))


def _told(**how) -> list[tuple]:
    limit = {"op": ">", "value": 1, "column": "fare"} | how
    with pytest.raises(ValidationError) as found:
        RowsHaving.model_validate(limit, context=MODEL)
    return [(e["type"], e["msg"]) for e in found.value.errors()]


def test_what_the_writer_writes_of_it_is_told_as_any_word_that_is_no_aggregation():
    assert _told(aggregation="made") == _told(aggregation="total")
    figures = {"figures": [TRIP_COUNT]}
    assert [code for code, _ in _told(aggregation="sum", **figures)] == ["having_server_only"]
    assert [code for code, _ in _told(aggregation="sum", formula=num(1))] == ["having_server_only"]
    by = {"table": "tour.trips", "column": "guide_id"}
    assert [code for code, _ in _told(aggregation="sum", by=by)] == ["having_server_only"]


@pytest.mark.parametrize(
    ("limit", "code"),
    [
        ({"aggregation": "made"}, "having_form"),
        ({"aggregation": "made", "figures": [TRIP_COUNT], "column": "fare"}, "having_form"),
        ({"aggregation": "sum", "column": "fare", "figures": [TRIP_COUNT]}, "having_form"),
        ({"aggregation": "count", "formula": at(0)}, "having_form"),
        ({"aggregation": "made", "figures": [CUT, TRIP_COUNT]}, "having_formula"),
        (
            {"aggregation": "made", "figures": [CUT, TRIP_COUNT], "formula": at(1)},
            "having_formula",
        ),
        ({"aggregation": "made", "figures": [CUT], "formula": at(1)}, "having_formula"),
        ({"aggregation": "made", "figures": [CUT] * 17, "formula": at(0)}, "too_long"),
    ],
)
def test_it_is_of_figures_that_a_formula_reads_every_one_of(limit, code):
    with pytest.raises(ValidationError) as found:
        RowsHaving.model_validate({"op": ">", "value": 1} | limit)
    assert [e["type"] for e in found.value.errors()] == [code]


def test_a_spec_that_holds_one_is_read_again_as_it_is():
    by = {"table": "tour.guides", "column": "guide_id"}
    rows = made(">", 50, CUT, TRIP_COUNT, formula=PERCENT, by=by)
    spec = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows])
    assert QuerySpec.model_validate_json(spec.model_dump_json()) == spec
    # One of a column alone is written as it was before there were any of figures.
    plain = RowsHaving(aggregation="sum", column="fare", op=">=", value=5)
    assert set(json.loads(plain.model_dump_json())) == {"aggregation", "column", "op", "value"}


# ---- what the answer says, and what the checks read --------------------------------------


def _notes(rows: RowsIn) -> list[str]:
    spec = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows])
    return [n.text for n in compiled(KNOWN, spec).notes]


def test_the_answer_says_what_the_rows_come_to():
    [has, comes] = _notes(made(">", 50, CUT, TRIP_COUNT, formula=PERCENT))
    assert has == "trips에 행이 있는 guides만 셌습니다."
    assert comes == (
        "trips의 그 행을 대상마다 모은 (trips.state = cut인 행의 행 수 / 행 수) * 100이(가) > 50인 "
        "대상만 셌습니다."
    )
    apart = {"aggregation": "stddev_samp", "column": "fare"}
    assert "trips.fare 표준편차(개수보다 하나 적은 수로 나눔)이(가) <= 2.5인" in " ".join(
        _notes(made("<=", 2.5, apart))
    )
    minutes = {"aggregation": "avg", "expression": two("+", ref("minutes"), ref("steps"))}
    by = {"table": "tour.trips", "column": "guide_id"}
    said = " ".join(_notes(made(">", 5, minutes, of="tour.stops", by=by)))
    assert "(stops.minutes + stops.steps) 평균이(가) > 5인" in said


def test_a_choice_a_figure_makes_of_each_row_is_said_after_it():
    each = {
        "case": {
            "branches": [
                {"when": cond("state", "=", "cut"), "then": num(0.5)},
                {"when": cond("fare", ">", "50"), "then": num(2)},
            ],
            "otherwise": num(1),
        }
    }
    _, comes, chosen = _notes(made(">", 3, {"aggregation": "sum", "expression": each}))
    assert comes == "trips의 그 행을 대상마다 모은 [1] 합계이(가) > 3인 대상만 셌습니다."
    assert chosen == (
        "[1]은(는) 행마다 처음 맞는 조건의 값입니다: trips.state = cut이면 0.5, "
        "trips.fare > 50이면 2, 그 밖에는 1."
    )


def test_the_plan_explains_what_each_subject_comes_to():
    rows = made(">", 50, CUT, TRIP_COUNT, formula=PERCENT)
    spec = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows])
    explain = compiled(KNOWN, spec).explain
    share = "(count(* where (tour.trips.state = cut)) / count(*)) * 100 > 50 per subject"
    assert f"rows of the same tour.guides; {share}" in explain


def _planned(rows: RowsIn):
    spec = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows])
    bound = resolve(KNOWN, spec, today=TODAY)
    return bound, plan_single(bound)


def _with_limit(plan, change):
    """The plan with what its rows elsewhere come to changed."""

    def f(node):
        if isinstance(node, Filter) and isinstance(node.predicate, SemiJoin):
            semi = node.predicate
            assert isinstance(semi.having, BoundComing)
            return replace(node, predicate=replace(semi, having=change(semi.having)))
        if hasattr(node, "input"):
            return replace(node, input=f(node.input))
        return node

    return f(plan)


def test_a_condition_of_a_figure_left_out_of_the_plan_is_found():
    either = {"any_of": [cond("state", "=", "cut"), cond("fare", ">", "50")]}
    case = {
        "case": {
            "branches": [{"when": cond("state", "=", "cut"), "then": num(1)}],
            "otherwise": num(2),
        }
    }
    figures = [CUT | {"filters": [either]}, {"aggregation": "sum", "expression": case}]
    bound, plan = _planned(made(">", 1, *figures, formula=two("+", at(0), at(1))))
    check_i1(plan, bound)

    def without_an_arm(having: BoundComing) -> BoundComing:
        first, *rest = having.figures
        [tree] = first.filters
        cut = replace(first, filters=(replace(tree, items=tree.items[:1]),))
        return replace(having, figures=(cut, *rest))

    def without_otherwise(having: BoundComing) -> BoundComing:
        first, last = having.figures
        cut = replace(last, expression=replace(last.expression, otherwise=None))
        return replace(having, figures=(first, cut))

    for change, lost in (
        (without_an_arm, "rows_in[0].having.figures[0].filters[0].any_of[1]"),
        (without_otherwise, "rows_in[0].having.figures[1].expression.case.otherwise"),
    ):
        with pytest.raises(PlanBug) as found:
            check_i1(_with_limit(plan, change), bound)
        assert found.value.code == "bug.unconsumed"
        assert all(p.startswith(lost) for p in found.value.params["fields"].split(", "))


def test_the_way_to_whom_a_counted_row_is_of_is_checked_as_any_other_is():
    """I6: a stop is a guide's by its trip, by one way in the whole question."""
    average = {"aggregation": "avg", "column": "minutes"}
    by = {"table": "tour.guides", "column": "guide_id"}
    stops = Measure(table="tour.stops", aggregation="count", label="stops")
    town = Dimension(table="tour.guides", column="town", label="town")
    rows = made(">=", 15, average, of="tour.stops", by=by)
    spec = QuerySpec(answerable=True, measures=[stops], dimensions=[town], rows_in=[rows])
    bound = resolve(KNOWN, spec, today=TODAY)
    plan = plan_single(bound)
    check_i6(plan)

    def another_way(node):
        if isinstance(node, Filter) and isinstance(node.predicate, SemiJoin):
            [mine] = node.predicate.mine
            trip, guide = mine.via
            other = replace(mine, via=(trip, replace(guide, id="another")))
            return replace(node, predicate=replace(node.predicate, mine=(other,)))
        return replace(node, input=another_way(node.input)) if hasattr(node, "input") else node

    with pytest.raises(PlanBug) as found:
        check_i6(another_way(plan))
    assert found.value.code == "bug.path"


def test_the_columns_it_reads_are_those_of_a_question_that_computes_them():
    by = {"table": "tour.trips", "column": "guide_id"}
    minutes = {"aggregation": "avg", "column": "minutes"}
    steps = {"aggregation": "max", "expression": two("*", ref("steps"), num(2))}
    rows = made(">", 5, minutes, steps, of="tour.stops", by=by, formula=two("+", at(0), at(1)))
    spec = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows])
    read = _query_reads(KNOWN, spec)
    assert {("tour.stops", "minutes"), ("tour.stops", "steps")} <= read
    # And the words a question holds its rows by are looked for on them (untold_values).
    [limit] = [k for k in spec_conditions(KNOWN, spec) if k.op == ">"]
    assert {c.name for _, c in limit.columns} == {"minutes", "steps"}
    assert limit.numbers == ("5",)


def test_its_rows_and_those_of_a_condition_are_planned_once_each():
    """Beside a condition of the trips and a date of theirs, the stops are read with one join."""
    by = {"table": "tour.trips", "column": "guide_id"}
    figure = {"aggregation": "sum", "column": "minutes", "filters": [cond("state", "=", "cut")]}
    rows = made(">", 5, figure, of="tour.stops", by=by)
    spec = QuerySpec(answerable=True, measures=[GUIDE_COUNT], rows_in=[rows])
    sql = compiled(KNOWN, spec).sql
    assert sql.count("JOIN") == 1
    assert [tuple(_plain(v) for v in r) for r in _ran(loaded(KNOWN, ROWS), sql)] == [(1,)]
    semis = [n for n in walk(_planned(rows)[1]) if isinstance(n, SemiJoin)]
    assert [s.having.figures[0].agg for s in semis if isinstance(s.having, BoundComing)] == ["sum"]


def test_the_figures_compared_are_said_to_be_those_of_the_subjects_rows():
    """Not by name alone: the question's own figures are m0 and m1 too."""
    spec = QuerySpec(
        answerable=True,
        measures=[GUIDE_COUNT],
        rows_in=[made(">", 50, CUT, TRIP_COUNT, formula=PERCENT)],
    )
    [within] = parse_one(compiled(KNOWN, spec).sql, read="athena").find_all(exp.Exists)
    limit = within.this.args["where"]
    [rows] = {c.table for c in limit.find_all(exp.Column) if c.name.startswith("k")}
    figures = [(c.table, c.name) for c in limit.find_all(exp.Column) if c.name[0] == "m"]
    assert sorted(figures) == [(rows, "m0"), (rows, "m1")]


def test_a_condition_its_rows_keep_stands_beside_it():
    seen = Condition(table="tour.trips", column="state", op="=", value="done")
    rows = made(">", 60, {"aggregation": "sum", "column": "fare"}, filters=[seen])
    assert kept(rows) == "1"
