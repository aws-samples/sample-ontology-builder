"""A condition on a part of a date that no row of its table meets by the date it names, while some
do by another date of the table (core.query.other_date): counted before the question's query runs,
its writer told once, and the date alone taken of what it writes again.

A pool's lessons: put on the programme on Mondays (`listed_on`), held on Thursdays and Saturdays
(`held_on`, `starts_at` in the morning or at night), some called off; and the places booked on them.
"""

import json
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryFailed, QueryResult
from core.documents.evidence import GivenRule
from core.knowledge.model import TermKnowledge, TermRef
from core.query import other_date
from core.query.answer import answer
from core.query.document_uncounted import Counted, RowsOut, Uncounted
from core.query.engines import Authored
from core.query.firewall import DataScope, visible
from core.query.intent import IntentError
from core.query.previous_answer import PreviousAnswer, following
from core.query.second_look import LookAgain
from core.query.spec import QuerySpec
from core.query.spec_edit import SpecEdit
from core.query.uncounted_rows import LeftOut
from core.query.value_probe import PROBE_BYTES
from core.stopping import Cancelled

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query_semantics import column, join, loaded, snapshot, table
from trino_duckdb import to_duckdb

T = date(2026, 6, 1)
ASKED = "How many lessons of the deep and the low lanes are there on Thursdays?"


def lessons(**more):
    return table(
        "pool.lessons",
        [
            column("lesson_id", "string", "identifier"),
            column("listed_on", "date", "time", label="Put on the programme"),
            column("held_on", "date", "time", label="Held"),
            column("starts_at", "timestamp", "time", label="Starts"),
            column("lane", "string", "code"),
            column("club", "string", "identifier"),
            column("called_off", "string", "code"),
        ],
        role="dimension",
        key_columns=["lesson_id"],
        key_verified=True,
        **({"partition_bytes": 5000} | more),
    )


PLACES = table(
    "pool.places",
    [
        column("place_id", "string", "identifier"),
        column("lesson_id", "string", "identifier"),
        column("booked_on", "date", "time", label="Booked"),
        column("paid", "double", "measure"),
    ],
    key_columns=["place_id"],
    key_verified=True,
    partition_bytes=5000,
)
OF_LESSON = join("pool.places", "pool.lessons", ("lesson_id", "lesson_id"))
KNOWN = snapshot([lessons(), PLACES], [OF_LESSON])

MONDAY = date(2026, 5, 4)  # and the lessons of its week, on Thursday the 7th and Saturday the 9th


def _lesson(i, lane, days, hour, club="ours", off="N"):
    held = MONDAY + timedelta(days)
    at = datetime(held.year, held.month, held.day, hour, 30)
    return (f"l{i}", MONDAY, held, at, lane, club, off)


LESSONS = [
    _lesson(1, "deep", 3, 9),
    _lesson(2, "deep", 3, 20),
    _lesson(3, "deep", 5, 9),
    _lesson(4, "low", 3, 9, club="theirs"),
    _lesson(5, "low", 5, 20, off="Y"),
]
ROWS = {
    "pool.lessons": LESSONS,
    # Booked on the Sunday before, or on the day; 10 a place, two of each lesson and three of l3.
    "pool.places": [
        (f"p{i}", f"l{n}", MONDAY - timedelta(1) if i % 2 else MONDAY + timedelta(3), 10.0)
        for i, n in enumerate((1, 1, 2, 2, 3, 3, 3, 4, 4, 5, 5))
    ],
}


def on(column_, value="4", op="=", table_="pool.lessons", **more):
    return {"table": table_, "column": column_, "op": op, "value": value} | more


def asks(*filters, measure=None, **more):
    counted = {"table": "pool.lessons", "aggregation": "count", "label": "lessons"}
    return {
        "answerable": True,
        "measures": [counted | (measure or {})],
        "filters": list(filters),
    } | more


LISTED, HELD = on("listed_on.day_of_week"), on("held_on.day_of_week")
PLACED = {"table": "pool.places", "aggregation": "sum", "column": "paid"}
REFUSES = {"answerable": False, "unsupported": "other", "reason": "it cannot be told"}
ASKS = {
    "answerable": False,
    "clarify": {
        "term": "Thursdays",
        "question": "Of the day they are held?",
        "options": [{"label": "Held"}, {"label": "Put on the programme"}],
    },
}


class Writes:
    """An engine writing the next of `specs` each time it is asked; an exception is raised."""

    name = "scripted"

    def __init__(self, *specs, **given):
        self.specs, self.asked, self.given = [*specs], [], given

    def author(self, request):
        self.asked.append(request)
        spec = self.specs.pop(0)
        if isinstance(spec, BaseException):
            raise spec
        read = QuerySpec.model_validate(spec() if callable(spec) else spec)
        return Authored(read, {"input": 10, "output": 1}, **self.given)


class NoModel:
    def converse(self, **_request):
        raise AssertionError("no model is asked")


def _ask(*specs, known=KNOWN, rows=ROWS, data=KNOWN, fails=(), after=None, **read):
    """The answer, the engine that wrote its spec (`read`: what it says of each), and the queries
    run for it; `after`, the spec of the answer it edits."""
    if after is not None:
        read["edit"] = SpecEdit(edits_previous=True)
    engine, db, ran = Writes(*specs, **read), loaded(data, rows), []

    def run_sql(_table, sql, *_checked, **_options):
        ran.append(sql)
        if len(ran) in fails:
            raise QueryFailed("the engine stopped", transient=False)
        read = db.execute(to_duckdb(sql))
        found = [[None if v is None else str(v) for v in r] for r in read.fetchall()]
        return QueryResult([c[0] for c in read.description], found, 0)

    given = {"client": NoModel(), "check": False, "later": (), "model_id": "m"}
    shown = PreviousAnswer("Of every club?", "queryspec", "SELECT 1", spec=after)
    with following(shown if after is not None else None):
        found = answer(ASKED, known, engine=engine, run_sql=run_sql, today=T, **given)
    assert not engine.specs, "a reading it was to give was never asked for"
    return found, engine, ran


def told_of(engine):
    """What the writer was told of its call, by the second request."""
    spec, told = engine.asked[1].failed
    return spec, told


def test_a_condition_no_row_meets_by_its_date_is_read_by_the_one_its_writer_moves_it_to():
    found, engine, ran = _ask(asks(LISTED), asks(HELD))
    assert found.status == "answered" and found.rows == [["3"]]
    assert found.spec.filters[0].column == "held_on.day_of_week"
    assert found.written.filters[0].column == "held_on.day_of_week"
    # One query to count, one to answer; two readings, both counted.
    assert len(ran) == 2 and "held_on" in ran[1] and "listed_on" not in ran[1]
    assert len(engine.asked) == 2 and found.tokens["input"] == 20
    first, told = told_of(engine)
    assert first.filters[0].column == "listed_on.day_of_week"
    # Facts alone, as the result of its call and no error of it.
    assert isinstance(told, LookAgain)
    by = "listed_on (Put on the programme) 기준 0행, held_on (Held) 기준 3행, starts_at (Starts)"
    said = f"- pool.lessons: day_of_week = 4: {by} 기준 3행 (날짜의 조건을 빼면 5행)"
    assert told.splitlines()[1] == said
    assert [n.code for n in found.notes] == ["filter.tree"]  # its conditions, as ever


@pytest.mark.parametrize(
    "second",
    [
        pytest.param(asks(LISTED), id="kept"),
        pytest.param(asks(), id="without it"),
        pytest.param(asks(on("held_on.day_of_week", "6")), id="another day"),
        pytest.param(asks(on("held_on.day_of_month", "4")), id="another part"),
        pytest.param(asks(on("held_on.day_of_week", op="!=")), id="its opposite"),
        pytest.param(asks(LISTED, HELD), id="both dates"),
        pytest.param(asks(HELD, on("starts_at.day_of_week")), id="two others"),
        pytest.param(asks({"none_of": [LISTED]}, HELD), id="the first left out"),
        pytest.param(asks(on("booked_on.day_of_week", table_="pool.places")), id="another table's"),
        pytest.param(asks(on("held_on", "2026-05-07")), id="a day"),
        pytest.param(REFUSES, id="refuses"),
        pytest.param(REFUSES | {"filters": [HELD]}, id="refuses beside it"),
        pytest.param(ASKS, id="asks"),
        pytest.param(IntentError("intent.shape", "not in shape"), id="not in shape"),
        pytest.param(RuntimeError("cut"), id="the call fails"),
    ],
)
def test_the_first_stands_where_its_writer_does_not_move_it(second):
    found, engine, ran = _ask(asks(LISTED), second)
    assert found.status == "answered" and found.rows == [["0"]]
    assert found.spec.filters[0].column == "listed_on.day_of_week"
    assert len(engine.asked) == 2 and len(ran) == 2
    assert found.tokens["input"] == (10 if isinstance(second, Exception) else 20)


def test_a_day_it_writes_as_a_list_of_one_is_that_day():
    found, *_ = _ask(asks(LISTED), asks(on("held_on.day_of_week", ["4"], "in")))
    assert found.rows == [["3"]] and found.spec.filters[0].value == "4"


def test_the_days_of_a_list_are_the_same_in_any_order_and_the_ends_of_a_range_are_not():
    days, others = on("listed_on.day_of_week", ["6", "7"], "in"), ["7", "6"]
    found, *_ = _ask(asks(days), asks(on("held_on.day_of_week", others, "in")))
    assert found.rows == [["2"]] and found.spec.filters[0].value == ["6", "7"]
    span = on("listed_on.day_of_week", ["4", "5"], "between")
    found, *_ = _ask(asks(span), asks(on("held_on.day_of_week", ["5", "4"], "between")))
    assert found.rows == [["0"]] and found.spec.filters[0].column == "listed_on.day_of_week"


def test_a_date_without_one_of_the_parts_is_no_other_date():
    # At nine on a Thursday, by the moment each was put on the programme at: no time of the day
    # it is held on is known, and only the moment it starts has both.
    listed = lessons()
    next(c for c in listed.columns if c.name == "listed_on").type = "timestamp"
    known = snapshot([listed, PLACES], [OF_LESSON])
    first = asks(LISTED, on("listed_on.hour_of_day", "9"))
    found, engine, _ = _ask(first, moved_in(first, to="starts_at"), known=known, data=known)
    _, told = told_of(engine)
    assert (
        "(hour_of_day = 9, day_of_week = 4): listed_on" in told or "(day_of_week = 4, hour" in told
    )
    assert "starts_at (Starts) 기준 2행 (날짜의 조건을 빼면 5행)" in told and "held_on" not in told
    assert found.rows == [["2"]]


def test_a_date_of_no_label_is_said_by_its_name():
    listed, held = column("listed_on", "date", "time", label=""), column("held_on", "date", "time")
    a_day = QuerySpec.model_validate(asks(LISTED)).filters[0]
    seen = other_date.Missed(lessons(), listed, (a_day,), ("a", "b"), 1200, ((held, 1100),))
    told = other_date.told([seen])
    assert "a 또는 b: listed_on 기준 0행, held_on 기준 1,100행 (날짜의 조건을 빼면 1,200행)" in told


def test_a_person_who_stops_the_question_stops_what_its_writer_is_asked():
    with pytest.raises(Cancelled):
        _ask(asks(LISTED), Cancelled())


def test_the_date_alone_is_taken_of_what_is_written_again_and_its_words_on_it():
    first = asks(
        LISTED, on("lane", "deep"), measure={"label": "how many"}, reason="By the day listed."
    )
    other = {"column": "club", "aggregation": "count_distinct", "label": "x"}
    second = asks(HELD, measure=other, reason="By the day held.")
    found, *_ = _ask(first, second)
    assert found.rows == [["2"]] and [m.label for m in found.spec.measures] == ["how many"]
    assert [c.column for c in found.spec.filters] == ["held_on.day_of_week", "lane"]
    assert found.spec.reason == found.written.reason == "By the day held."
    # Left as it was, it is as it was said.
    found, *_ = _ask(first, first | {"reason": "It is of the day listed."})
    assert found.rows == [["0"]] and found.spec.reason == "By the day listed."


BY_KIND = {
    "table": "pool.lessons",
    "label": "kind",
    "labels": {
        "branches": [
            {
                "when": {
                    "any_of": [
                        {"all_of": [on("lane", "deep"), LISTED]},
                        {"all_of": [on("lane", "low"), on("listed_on.day_of_week", "6")]},
                    ]
                },
                "label": "usual",
            }
        ],
        "otherwise": "other",
    },
}


def moved_in(spec, of="listed_on", to="held_on"):
    return json.loads(json.dumps(spec).replace(f"{of}.", f"{to}."))


@pytest.mark.parametrize(
    "first, rows",
    [
        # In the branches of a label; each of two conditions, of which some rows meet one.
        (asks(dimensions=[BY_KIND]), [["other", "2"], ["usual", "3"]]),
        # On one figure's rows alone, beside another; under an or, a range and a list of days.
        (asks(measure={"filters": [LISTED]}), [["3"]]),
        (asks({"any_of": [LISTED, on("lane", "low")]}), [["4"]]),
        (asks(on("listed_on.day_of_week", ["4", "5"], "between")), [["3"]]),
        (asks(on("listed_on.day_of_week", ["6", "7"], "in")), [["2"]]),
        (asks(on("listed_on.day_of_week", "3", ">")), [["5"]]),
        # A day kept and one left out: both are of the date moved to.
        (asks(LISTED, {"none_of": [on("listed_on.day_of_month", "31")]}), [["3"]]),
        # On the lessons of the places counted, and on the places a figure of theirs is made of.
        (
            asks(LISTED, measure=PLACED),
            [["60.0"]],
        ),
    ],
)
def test_it_is_found_wherever_a_condition_stands(first, rows):
    found, engine, _ = _ask(first, moved_in(first))
    assert sorted(found.rows) == rows
    assert len(engine.asked) == 2 and "listed_on" not in json.dumps(
        found.spec.model_dump(mode="json")
    )


def test_each_condition_of_a_date_is_told_of_once():
    first = asks(
        {"any_of": [LISTED, on("listed_on.day_of_week", ["6"], "in"), LISTED]},
        measure={"filters": [{"any_of": [LISTED, on("listed_on.day_of_week", "6")]}]},
    )
    _, engine, _ = _ask(first, first)
    _, told = told_of(engine)
    assert "- pool.lessons: day_of_week = 4 또는 day_of_week = 6: listed_on" in told


# A lesson in the sea, put on the programme on a Thursday and held on a Friday.
SEA = ("l6", date(2026, 5, 7), date(2026, 5, 8), datetime(2026, 5, 8, 9), "sea", "ours", "N")
WITH_SEA = ROWS | {"pool.lessons": [*LESSONS, SEA]}
DEEP, LOW, SATURDAY = on("lane", "deep"), on("lane", "low"), on("listed_on.day_of_week", "6")


def branch(when):
    labels = {"branches": [{"when": when, "label": "usual"}], "otherwise": "other"}
    return {"dimensions": [{"table": "pool.lessons", "label": "kind", "labels": labels}]}


def counted(asked, held, every):
    """The line that says so: none by the day listed, `held` by the day held, of `every` row."""
    by = "listed_on (Put on the programme) 기준 0행"
    others = f"held_on (Held) 기준 {held}행, starts_at (Starts) 기준 {held}행"
    return f"- pool.lessons: {asked}: {by}, {others} (날짜의 조건을 빼면 {every}행)"


@pytest.mark.parametrize(
    "first, said",
    [
        # By the day listed a lesson of the sea is on a Thursday, and none of the deep lane is.
        (asks(DEEP, LISTED), counted("(lane = deep, day_of_week = 4)", 2, 3)),
        (asks({"all_of": [DEEP, LISTED]}), counted("(lane = deep, day_of_week = 4)", 2, 3)),
        (asks(DEEP, {"any_of": [LISTED]}), counted("(lane = deep, day_of_week = 4)", 2, 3)),
        # What the whole question keeps holds for its labels and its figures, a figure's own for it.
        (asks(DEEP, **branch(LISTED)), counted("(lane = deep, day_of_week = 4)", 2, 3)),
        (
            asks(DEEP, measure={"filters": [LISTED]}),
            counted("(lane = deep, day_of_week = 4)", 2, 3),
        ),
        (
            asks(measure={"filters": [DEEP, LISTED]}),
            counted("(lane = deep, day_of_week = 4)", 2, 3),
        ),
        # Each of two with its own lane, and both of one's two days with the lane they share.
        (
            asks({"any_of": [{"all_of": [DEEP, LISTED]}, {"all_of": [LOW, LISTED]}]}),
            counted("(lane = deep, day_of_week = 4) 또는 (lane = low, day_of_week = 4)", 3, 5),
        ),
        (
            asks(DEEP, {"any_of": [LISTED, SATURDAY]}),
            counted("(lane = deep, day_of_week = 4) 또는 (lane = deep, day_of_week = 6)", 3, 3),
        ),
        # Two parts of the one date are of one day, whichever date it is.
        (
            asks(DEEP, on("listed_on.month_of_year", "5"), LISTED),
            counted("(lane = deep, day_of_week = 4, month_of_year = 5)", 2, 3),
        ),
        # A time is of the question's, not of the kind of row; nor is what another table holds.
        (
            asks(DEEP, on("held_on", "2026-05-09"), on("listed_on.year", "2026"), LISTED),
            counted("(lane = deep, day_of_week = 4)", 2, 3),
        ),
        (
            asks(DEEP, on("paid", "5", ">", "pool.places"), LISTED, measure=PLACED),
            counted("(lane = deep, day_of_week = 4)", 2, 3),
        ),
    ],
)
def test_a_condition_is_counted_with_what_stands_beside_it(first, said):
    found, engine, _ = _ask(first, first, rows=WITH_SEA)
    assert found.status == "answered" and told_of(engine)[1].splitlines()[1] == said


@pytest.mark.parametrize(
    "spec",
    [
        # One of two ways to be kept holds for no row of the other; nor does what is left out.
        asks({"any_of": [DEEP, LISTED]}),
        asks({"none_of": [DEEP]}, LISTED),
        asks({"none_of": [{"all_of": [DEEP, {"none_of": [LISTED]}]}]}),
        # What the question's own rows are kept by, for the rows of a thing they are looked up in,
        # and for those a figure of figures is made of.
        asks(DEEP, rows_in=[{"table": "pool.lessons", "filters": [LISTED]}]),
        asks(
            DEEP,
            over={
                "measures": [{"table": "pool.lessons", "aggregation": "count", "label": "n"}],
                "dimensions": [{"table": "pool.lessons", "column": "club", "label": "club"}],
                "filters": [LISTED],
            },
        ),
        # A set of codes, which is of a day.
        asks(on("lane", "", "in", code_set="lanes"), LISTED),
    ],
)
def test_what_does_not_hold_for_each_of_its_rows_does_not_stand_beside_it(spec):
    found = other_date.missed(
        KNOWN, QuerySpec.model_validate(spec), lambda _: [["5", "0", "3", "3"]]
    )
    assert [m.said for m in found] == [("day_of_week = 4",)]


def shown(column_):
    return {"dimensions": [{"table": "pool.lessons", "column": column_, "label": "by"}]}


HIGHEST = {"column": "listed_on.day_of_week", "aggregation": "max"}


@pytest.mark.parametrize(
    "spec, queries",
    [
        # None on a part of a date: not one query more.
        pytest.param(asks(), 1, id="none"),
        pytest.param(asks(on("lane", "low")), 1, id="on another column"),
        pytest.param(asks(on("listed_on", "2026-05-07")), 1, id="a day"),
        pytest.param(asks(on("listed_on.year", "2025")), 1, id="a year"),
        pytest.param(asks(on("listed_on.year_month", "2026-04")), 1, id="a month of a year"),
        pytest.param(asks(on("listed_on.date", "2026-05-07")), 1, id="its day"),
        pytest.param(asks(on("listed_on.day_of_week", "", "is not null")), 1, id="that it has one"),
        # Of a date the table has no other of as a part of; of what is left out alone.
        pytest.param(asks(on("starts_at.hour_of_day", "3")), 1, id="the one time it has"),
        pytest.param(asks({"none_of": [LISTED]}), 1, id="left out"),
        # Shown or computed too: of one date, whichever it is.
        pytest.param(asks(LISTED, **shown("listed_on.day_of_week")), 1, id="shown"),
        pytest.param(asks(LISTED, measure=HIGHEST), 2, id="its figure, read again as empty"),
        # Counted, and met by the date it names, by one of two at least, or by none.
        pytest.param(asks(on("listed_on.day_of_week", "1")), 2, id="met"),
        pytest.param(asks({"any_of": [LISTED, on("listed_on.day_of_week", "1")]}), 2, id="one met"),
        pytest.param(asks(on("listed_on.day_of_week", "2")), 2, id="by none"),
    ],
)
def test_its_writer_is_told_of_nothing_else(spec, queries):
    empty = spec["measures"][0].get("aggregation") == "max"
    _, engine, ran = _ask(*[spec] * (2 if empty else 1))
    assert len(ran) == queries
    assert all("기준 0행" not in str(r.failed) for r in engine.asked)


def test_the_part_shown_of_another_date_is_no_other_condition():
    first = asks(LISTED, **shown("held_on.day_of_week"))
    found, *_ = _ask(first, asks(HELD, **shown("held_on.day_of_week")))
    assert found.rows == [["4", "3"]]


def test_a_condition_a_definition_places_is_not_its_writer_s_to_move():
    placed = QuerySpec.model_validate(asks(LISTED | {"defined": "concept:usual"}))
    held = QuerySpec.model_validate(asks({"all_of": [LISTED], "held": "usual@1"}))
    counted = []
    for spec in (placed, held):
        assert other_date.missed(KNOWN, spec, counted.append) == []
        assert other_date.dated(KNOWN, spec, {("pool.lessons", "listed_on"): "held_on"}) is spec
    assert counted == []


def test_a_question_asked_again_as_it_was_read_is_not_counted():
    found, engine, ran = _ask(asks(LISTED), replayed=True)
    assert found.rows == [["0"]] and len(engine.asked) == len(ran) == 1


@pytest.mark.parametrize("by", ["pool.lessons.listed_on", "lessons.listed_on.day_of_week"])
def test_the_words_it_kept_by_the_date_are_kept_by_the_one_it_moves_to(by):
    first = asks(LISTED, restricting=[{"words": "on Thursdays", "by": ["lessons.lane", by]}])
    found, engine, _ = _ask(first, asks(HELD))
    # Nothing it recorded is left without a condition: it is asked of no word again.
    assert found.rows == [["3"]] and len(engine.asked) == 2
    now = "pool.lessons.held_on" + (".day_of_week" if by.endswith("week") else "")
    assert [r.by for r in found.spec.restricting] == [["lessons.lane", now]]


def test_the_reading_by_another_date_takes_no_other_s_turn():
    # Its query fails, and it is written again for that as the first would have been.
    found, engine, ran = _ask(asks(LISTED), asks(HELD), asks(HELD), fails=[2])
    assert found.rows == [["3"]] and len(ran) == 3 and len(engine.asked) == 3
    assert "the engine stopped" in str(engine.asked[2].failed[1])
    # Its figure is of no row, and it is looked at once for that.
    late = asks(LISTED, on("held_on", "2026-08-01", ">="), measure=HIGHEST | {"column": "club"})
    found, engine, _ = _ask(late, moved_in(late), moved_in(late))
    assert found.rows == [[None]] and len(engine.asked) == 3


def test_the_time_its_writer_takes_is_time_the_question_is_read_in():
    def slowly():
        time.sleep(0.06)
        return asks(LISTED)

    found, *_ = _ask(asks(LISTED), slowly)
    assert found.elapsed_ms["intent"] >= 60


def test_it_is_told_once_whatever_is_written_after():
    # The answer's query fails, and the question is read again for that as before.
    found, engine, ran = _ask(asks(LISTED), asks(LISTED), asks(LISTED), fails=[2])
    assert found.rows == [["0"]] and len(ran) == 3
    assert ["기준 0행" in str(r.failed) for r in engine.asked] == [False, True, False]


@pytest.mark.parametrize(
    "first",
    [
        asks(LISTED, on("listed_on.day_of_week", "6")),  # one day that is two
        asks(LISTED, measure={"aggregation": "sum", "column": "lane"}),  # a sum of texts
    ],
)
def test_nothing_is_counted_for_a_reading_that_does_not_compile(first):
    found, engine, ran = _ask(first, asks(on("listed_on.day_of_week", "1")))
    assert found.rows == [["5"]] and len(engine.asked) == 2
    assert len(ran) == 2 and "기준 0행" not in str(told_of(engine)[1])


def test_a_reading_that_mends_one_relation_alone_is_told_of_nothing_else():
    wrong, right = (
        asks(LISTED | {"via": [path]}, measure=PLACED) for path in ("nowhere", OF_LESSON.id)
    )
    found, engine, ran = _ask(wrong, right)
    assert found.status == "answered" and found.rows == [["0.0"]]
    assert len(engine.asked) == 2 and len(ran) == 1


# ------------------------------------------------------------------ whose rows, at what cost


def test_a_date_its_asker_may_not_read_is_neither_counted_nor_named():
    def seen(*denied):
        return visible(
            KNOWN, DataScope(denied_columns=frozenset(f"pool.lessons.{c}" for c in denied))
        )

    # One of two: the other alone is told of.
    _, engine, ran = _ask(asks(LISTED), asks(LISTED), known=seen("held_on"))
    _, told = told_of(engine)
    assert "held" not in told.lower() and "starts_at (Starts) 기준 3행" in told
    assert all("held_on" not in sql for sql in ran)
    # Both: nothing is counted, and nothing told.
    found, engine, ran = _ask(asks(LISTED), known=seen("held_on", "starts_at"))
    assert found.rows == [["0"]] and len(engine.asked) == len(ran) == 1


def test_a_row_the_table_s_rule_leaves_out_meets_none():
    ruled = lessons()
    off = next(c for c in ruled.columns if c.name == "called_off")
    off.excludes_rows_when = "Y"
    known = snapshot([ruled, PLACES], [OF_LESSON])
    # The one lesson at eight on a Saturday night is called off.
    night = {"all_of": [on("listed_on.day_of_week", "6"), on("lane", "low")]}
    saturdays = asks(on("listed_on.day_of_week", "6"))
    _, engine, _ = _ask(saturdays, saturdays, known=known)
    assert "held_on (Held) 기준 1행" in told_of(engine)[1] and "빼면 4행" in told_of(engine)[1]
    rows = ROWS | {"pool.lessons": [r for r in LESSONS if r[2].weekday() != 5 or r[6] == "Y"]}
    found, engine, _ = _ask(asks(night), known=known, rows=rows)
    assert found.rows == [["0"]] and len(engine.asked) == 1


def _except_cancelled():
    quote = "Do not count cancelled lessons in any total."
    given = GivenRule(dict(document="rules.md", kind="rule", says=quote))
    rule = Uncounted(
        statement="s1",
        quote=quote,
        out=on("called_off", "Y"),
        by=["Fees", "Places"],
        tables=[Counted(table="pool.lessons"), Counted(table="pool.places")],
        data=RowsOut(rows=2, out=1),
    )
    left = LeftOut(document_id="book", document="rules.md", rule=rule)
    given.uncounted = [left]
    known = KNOWN.model_copy()
    known._document_rules = [given]
    return known, left


@pytest.mark.parametrize(("measure", "total"), [(None, "1"), (PLACED, "20.0")])
def test_a_date_met_only_by_rows_the_document_leaves_out_still_gets_a_second_look(measure, total):
    known, left = _except_cancelled()
    off = _lesson(2, "low", 5, 9, off="Y")
    # Only the cancelled lesson was put on the programme on Thursday.
    listed = (off[0], MONDAY + timedelta(3), *off[2:])
    rows = ROWS | {"pool.lessons": [LESSONS[0], listed]}
    first = asks(LISTED, measure=measure)
    held = asks(HELD, measure=measure)
    found, engine, ran = _ask(first, first, held, known=known, rows=rows)
    assert found.rows == [[total]] and found.spec.counted_once == [left.id]
    assert len(ran) == 2 and all("called_off" in sql for sql in ran)
    assert len(engine.asked) == 3 and left.id in told_of(engine)[1]
    wrote, told = engine.asked[2].failed
    assert "held_on (Held) 기준 1행" in told and "빼면 1행" in told
    assert [f.column for f in wrote.filters] == ["listed_on.day_of_week"]


def test_a_date_met_by_no_rows_but_those_left_out_is_not_suggested():
    known, _ = _except_cancelled()
    rows = ROWS | {"pool.lessons": [LESSONS[2], _lesson(2, "low", 3, 9, off="Y")]}
    found, engine, ran = _ask(asks(LISTED), asks(LISTED), known=known, rows=rows)
    assert found.rows == [["0"]] and len(engine.asked) == 2
    assert len(ran) == 2 and all("called_off" in sql for sql in ran)


def test_a_question_of_the_rows_left_out_can_still_be_read_by_another_date():
    known, left = _except_cancelled()
    rows = ROWS | {"pool.lessons": [LESSONS[2], _lesson(2, "low", 3, 9, off="Y")]}
    # The exception is decided on the second reading, before any dates are counted.
    all_rows = asks(LISTED, excluded_terms=[left.id])
    found, engine, ran = _ask(asks(LISTED), all_rows, asks(HELD), known=known, rows=rows)
    assert found.rows == [["1"]] and left.id in found.spec.excluded_terms
    assert len(engine.asked) == 3 and "빼면 2행" in engine.asked[2].failed[1]
    assert len(ran) == 2 and not any("called_off" in sql for sql in ran)


def test_a_probe_that_cannot_place_the_answers_exclusion_is_skipped():
    known, left = _except_cancelled()
    # The rule applies to the payments, not to a count of lessons in isolation.
    left.rule.tables = [Counted(table="pool.places")]
    rows = ROWS | {"pool.lessons": [LESSONS[0], _lesson(2, "low", 3, 9, off="Y")]}
    held = asks(HELD, measure=PLACED)
    found, engine, ran = _ask(held, held, known=known, rows=rows)
    assert found.rows == [["20.0"]] and found.spec.counted_once == [left.id]
    assert len(engine.asked) == 2 and len(ran) == 1 and "called_off" in ran[0]


def test_only_the_rows_of_the_asker_s_default_are_counted():
    ours = TermKnowledge(
        term="our club",
        meaning="the club that asks",
        refers=[TermRef(table="pool.lessons", column="club", values=["ours"])],
        default_filter=True,
        source="test",
        added_by="test",
        added_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    known = KNOWN.model_copy(update={"terms": [ours]})
    found, engine, _ = _ask(asks(LISTED), asks(HELD), known=known)
    wrote, told = told_of(engine)
    # Of the club's own lessons, which is no condition of its writer's.
    assert "day_of_week = 4: listed_on" in told and "held_on (Held) 기준 2행" in told
    assert "빼면 4행" in told and "club" not in told
    assert found.rows == [["2"]] and found.spec.defaulted == ["our club"]
    # It is shown what it wrote, not what was put beside it.
    assert [c.column for c in wrote.filters] == ["listed_on.day_of_week"]
    # Of every club where the answer is: by club, or as the answer it edits was.
    every = QuerySpec.model_validate(asks())
    for first, more in (
        (asks(LISTED, **shown("club")), {}),
        (asks(LISTED), {"after": every}),
    ):
        _, engine, _ = _ask(first, first, known=known, **more)
        _, told = told_of(engine)
        assert "held_on (Held) 기준 3행" in told and "빼면 5행" in told


@pytest.mark.parametrize("size", [None, PROBE_BYTES + 1])
def test_a_table_that_may_be_more_than_a_probe_reads_is_not_counted(size):
    known = snapshot([lessons(partition_bytes=size), PLACES], [OF_LESSON])
    found, engine, ran = _ask(asks(LISTED), known=known)
    assert found.rows == [["0"]] and len(engine.asked) == len(ran) == 1


def test_a_count_that_fails_leaves_the_question_as_it_was():
    spec = QuerySpec.model_validate(asks(LISTED))
    for rows in (None, [], [["5", "0"]]):
        assert other_date.missed(KNOWN, spec, lambda _asked, rows=rows: rows) == []
