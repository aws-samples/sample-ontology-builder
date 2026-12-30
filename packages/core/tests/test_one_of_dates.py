"""A period on one of the dates a figure is worked out by the choice among (query/one_of_dates.py):
parcels delivered on time are told by the day each was due, the one it was put off to where it was,
and the parcels of May are those due in May. Its writer is told of the choice once, and by which
name a period is on it; what it writes then is what is computed. Made-up tables only."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from core.query.one_of_dates import OneOf, offered, on_one_of, repair
from core.query.path import Path, PathAnswer
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import QuerySpec

sys.path.insert(0, str(FilePath(__file__).parent))
from test_left_empty_told import Writes, by_spec, codes
from test_query_semantics import column, join, on_duck, snapshot, table

PARCELS = table(
    "d.parcels",
    [
        column("id", "string", "identifier", label="Parcel"),
        column("size", "string", "attribute", label="Size", values=["s", "l"]),
        column("promised", "timestamp", "time", label="Promised for"),
        column("put_off", "timestamp", "time", label="Put off to"),
        column("came", "timestamp", "time", label="Arrived at"),
    ],
    key_columns=["id"], key_verified=True, label="Parcels",
)  # fmt: skip
SCANS = table(
    "d.scans",
    [
        column("scan", "string", "identifier", label="Scan"),
        column("parcel_id", "string", "identifier", label="Scanned parcel"),
        column("seen", "date", "time", label="Seen on"),
    ],
    key_columns=["scan"], key_verified=True, label="Scans",
)  # fmt: skip
KNOWN = snapshot([PARCELS, SCANS], [join("d.scans", "d.parcels", ("parcel_id", "id"))])
ROWS = {
    PARCELS.id: [
        # Due in May: 1, 2 and 3, of which 1 and 2 came by then. Promised for May: 2, 3 and 4,
        # of which 2 did.
        ("1", "s", "2026-04-28", "2026-05-02", "2026-05-01"),
        ("2", "s", "2026-05-10", None, "2026-05-10"),
        ("3", "l", "2026-05-20", None, "2026-05-21"),
        ("4", "l", "2026-05-30", "2026-06-05", "2026-06-06"),
    ],
    SCANS.id: [("a", "1", "2026-05-01")],
}
ASKED = "How many parcels of May 2026 came on time?"
DUE = "first_of(put_off,promised)"
CALLED = "the first of Put off to, Promised for that has a value"


def of(name: str, table_id: str = "d.parcels") -> dict:
    return {"table": table_id, "column": name}


def moment(*names: str, kind: str = "first_of") -> dict:
    return {kind: [{"column": of(name)} for name in names]}


def after(end: dict, start: str = "came") -> dict:
    """The seconds from a time of the row to a moment of it, none below zero: it came by then."""
    elapsed = {"start": {"column": of(start)}, "end": end, "unit": "second"}
    return {"compared": {"expression": {"elapsed": elapsed}, "op": ">=", "value": 0}}


ON_TIME = {
    "table": PARCELS.id,
    "aggregation": "count",
    "label": "On time",
    "filters": [after(moment("put_off", "promised"))],
}
PARCEL = {"table": PARCELS.id, "aggregation": "count", "label": "Parcels"}
PROMISED = {"column": of("promised")}


def may(on: str | None) -> dict:
    period = {"start": "2026-05-01", "end": "2026-05-31", "quote": "May 2026"}
    return period if on is None else period | {"column": of(on)}


def counted(on: str | None = "promised", **fields) -> dict:
    return {"answerable": True, "measures": [ON_TIME], "period": may(on)} | fields


def asked(engine, **options):
    return by_spec(engine, known=KNOWN, run=on_duck(KNOWN, ROWS), asked=ASKED, **options)


def says(found) -> list[str]:
    return [n.text for n in found.notes if n.code == "period.on"]


def test_the_writer_is_told_of_the_choice_and_what_it_says_then_is_computed():
    engine = Writes(counted(), counted(DUE))
    found = asked(engine)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["2"]])
    [told] = engine.told
    assert "period.column에 d.parcels.promised(Promised for)을(를) 적었는데" in told
    assert f"이 날짜 하나가 아니라 {CALLED}을(를) 읽습니다" in told
    assert f'{{"table": "d.parcels", "column": "{DUE}"}}' in told
    assert says(found) == [f"기간은 {CALLED} 기준으로 셌습니다."]
    assert codes(found) == ["answer.retried_sent_back"]


SCANNED = {"table": SCANS.id, "aggregation": "count", "label": "Scans"}
EACH = {"label": "Scans a parcel", "derive": {"op": "ratio", "of": 0, "other": 1}}


def test_a_number_of_two_dates_its_writer_was_never_told_of_is_answered_as_it_says():
    """Told of the choice, it writes another reading, of rows that have a date of their own beside
    the one named: it is told of a date once, and what it was not told of holds nothing back."""
    engine = Writes(counted(), counted(measures=[SCANNED, PARCEL, EACH]))
    found = asked(engine)
    assert (found.status, len(engine.asked)) == ("answered", 2)
    assert found.rows == [["1", "3", "0.333333"]]


def test_it_is_told_once_and_left_as_it_was_the_answer_says_the_date():
    engine = Writes(counted(), counted())
    found = asked(engine)
    assert len(engine.asked) == 2 and found.rows == [["1"]]
    assert says(found) == ["기간은 Promised for 기준으로 셌습니다."]


def test_the_choice_said_at_once_is_asked_about_no_more():
    engine = Writes(counted(DUE))
    assert asked(engine).rows == [["2"]] and len(engine.asked) == 1


def test_it_takes_no_other_check_s_turn():
    unread = counted(measures=[PARCEL | {"aggregation": "sum", "column": "tolls"}])
    engine = Writes(unread, counted(), counted(DUE))
    found = asked(engine)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", [["2"]], 3)
    # Nor is a writer told of the choice for something else that was wrong.
    unread = counted(DUE, measures=[ON_TIME, PARCEL | {"aggregation": "sum", "column": "tolls"}])
    engine = Writes(unread, counted(DUE))
    assert asked(engine).rows == [["2"]] and "읽는 날짜" not in engine.told[0]


def test_a_period_on_no_date_is_told_of_the_choice_beside_those_the_table_holds():
    engine = Writes(counted(None), counted(DUE))
    assert asked(engine).rows == [["2"]]
    [told] = engine.told
    assert "(promised, put_off, came)" in told  # those it holds, and then the choice
    choice = f'"column": "{DUE}"}}: {CALLED}'
    assert told.index("이 수치의 계산이 읽는 날짜는 다음과 같고") < told.index(choice)


MONTH = {"label": "Month", "time_grain": "month"}


def test_a_trend_and_a_condition_of_the_choice_are_answered_as_those_of_any_date():
    by_month = counted(
        None,
        measures=[PARCEL],
        dimensions=[of(DUE) | MONTH],
        filters=[of(DUE) | {"op": "<", "value": "2026-06-05"}],
        period=None,
        time_sense="unstated",
    )
    found = asked(Writes(by_month))
    assert (found.engine, found.rows) == ("queryspec", [["2026-05-01", "3"]])


def test_a_question_after_it_keeps_the_choice_it_was_counted_by():
    """The answer before names the choice in its spec: one that changes it is read against that."""
    before = PreviousAnswer(
        question=ASKED,
        engine="queryspec",
        sql="SELECT 1",
        spec=QuerySpec.model_validate(counted(DUE)),
    )
    small = {"table": PARCELS.id, "column": "size", "op": "=", "value": "s"}
    with following(before):
        found = asked(Writes(counted(DUE, filters=[small], edits_previous=True)))
    assert (found.engine, found.rows) == ("queryspec", [["2"]])
    # Moved to a date of the table alone, the change is said in the reader's words.
    alone = counted("came", filters=[small], edits_previous=True)
    with following(before):
        found = asked(Writes(alone, alone))
    assert (found.engine, found.rows) == ("queryspec", [["2"]])


def found_in(**fields) -> list[OneOf]:
    return on_one_of(KNOWN, QuerySpec.model_validate(counted(**fields)))


ONE = OneOf("period.column", "d.parcels", "promised", DUE)


def test_a_trend_and_an_inner_question_are_asked_about_too():
    assert found_in() == [ONE]
    assert found_in(on=None, dimensions=[of("put_off") | MONTH]) == [
        OneOf("dimensions[0].column", "d.parcels", "put_off", DUE)
    ]
    both = found_in(dimensions=[of("size") | {"label": "Size"}, of("promised") | MONTH])
    assert [x.at for x in both] == ["period.column", "dimensions[1].column"]
    assert "period.column, dimensions[1].column에" in repair(KNOWN, both)
    outer = {"table": "over", "column": "m0", "aggregation": "max", "label": "Most"}
    inner = {"measures": [ON_TIME], "dimensions": [of("size") | {"label": "Size"}]}
    assert found_in(measures=[outer], over=inner) == [ONE]
    inner = inner | {"period": may("promised")}
    within = found_in(period=None, measures=[outer], over=inner)
    assert [x.at for x in within] == ["over.period.column"]


def test_a_period_counted_from_today_is_named_where_it_is_written():
    relative = {"relative": "last_month", "quote": "last month", "column": of("promised")}
    assert [x.at for x in found_in(period=None, period_relative=relative)] == [
        "period_relative.column"
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"on": DUE},
        {"on": None},
        {"on": "came"},  # none of those it is chosen among
        {"measures": [PARCEL]},
        # On one of them, and on the choice too: both were known of.
        {"dimensions": [of(DUE) | MONTH]},
        # Listed as it is, and nothing counted by it.
        {"on": None, "dimensions": [of("promised") | {"label": "Promised for"}]},
        # Two choices it is one of: which of them it would be of, nothing says.
        {"measures": [ON_TIME, ON_TIME | {"filters": [after(moment("promised", "came"))]}]},
        # The figure reads that date by itself as well: either may be the day it is of.
        {"measures": [ON_TIME | {"filters": [*ON_TIME["filters"], after(PROMISED)]}]},
        {"measures": [PARCEL | {"filters": [after(PROMISED)]}]},
    ],
)  # fmt: skip
def test_a_reading_that_counts_by_the_choice_or_by_another_date_is_not_asked(fields):
    assert found_in(**fields) == []


def test_a_date_of_that_name_of_another_table_is_no_date_of_these():
    """The scans hold the day promised of their own: a period on that is the scans', and what
    counts the scans by it reads none of the parcels'."""
    copied = SCANS.model_copy(
        update={"columns": [*SCANS.columns, column("promised", "date", "time", label="Copied")]}
    )
    known = snapshot([PARCELS, copied])
    theirs = of("promised", "d.scans")
    late = {"elapsed": {"start": {"column": of("seen", "d.scans")}, "end": {"column": theirs}}}
    late["elapsed"]["unit"] = "day"
    scans = {"table": "d.scans", "aggregation": "count", "label": "Scans"}
    scans["filters"] = [{"compared": {"expression": late, "op": "<", "value": 0}}]
    for measures, on, found in (
        ([ON_TIME], theirs, []),
        ([ON_TIME, scans], of("promised"), [ONE]),
        ([scans, ON_TIME], of("promised"), [ONE]),
    ):
        given = counted(None, measures=measures, period=may(None) | {"column": on})
        assert on_one_of(known, QuerySpec.model_validate(given)) == found


def test_a_condition_of_the_question_on_the_date_alone_is_no_figure_s():
    """The parcels promised within a day of being booked are asked of; what they are counted by is
    the figure's to say still."""
    rush = after(PROMISED)
    assert found_in(filters=[rush]) == [ONE]


@pytest.mark.parametrize(
    ("end", "name"),
    [
        (moment("put_off", "promised", kind="latest_of"), "latest_of(promised,put_off)"),
        (moment("put_off", "promised", kind="earliest_of"), "earliest_of(promised,put_off)"),
        # A day among them, or a choice within one: no name says it.
        ({"first_of": [{"column": of("promised")}, {"day": "2026-05-01"}]}, None),
        ({"first_of": [moment("put_off", "promised"), {"column": of("came")}]}, DUE),
        # Dates of two tables are no choice of one.
        ({"first_of": [{"column": of("seen", "d.scans")}, {"column": of("promised")}]}, None),
        (moment("put_off", "size"), None),
    ],
)
def test_the_choice_told_is_one_its_table_can_name(end, name):
    measures = [ON_TIME | {"filters": [after(end)]}]
    assert [x.chosen for x in found_in(measures=measures)] == ([name] if name else [])


def test_those_offered_are_of_the_table_asked_about():
    spec = QuerySpec.model_validate(counted(None))
    said = offered(KNOWN, spec, "d.parcels")
    assert DUE in said and said == offered(KNOWN, spec)
    assert offered(KNOWN, spec, "d.scans") == ""
    assert offered(KNOWN, QuerySpec.model_validate(counted(None, measures=[PARCEL]))) == ""


# ======================================================================================
# A later path
# ======================================================================================


@pytest.mark.parametrize(
    ("where", "said"),
    [
        ("COALESCE(put_off, promised) >= DATE '2026-05-01'", None),
        (
            "(put_off IS NULL AND promised >= DATE '2026-05-01') OR put_off >= DATE '2026-05-01'",
            None,
        ),
        ("promised >= DATE '2026-05-01'", "대신 Parcels.Promised for에 걸었습니다."),
        ("came >= DATE '2026-05-01'", "대신 Parcels.Arrived at에 걸었습니다."),
    ],
)
def test_a_later_path_is_told_the_choice_and_held_to_all_of_it(where, said):
    from core.query.answer import Answer, _period_column_read, _periods_on

    spec = QuerySpec.model_validate(counted(DUE))
    first = Answer(question=ASKED, knowledge_version=1, status="not_answerable", spec=spec)
    told, stated = _periods_on(KNOWN, first)
    assert [p.column for p in told] == ["COALESCE(d.parcels.put_off, d.parcels.promised)"]
    got = PathAnswer(
        status="answered",
        sql=f"SELECT count(*) AS n FROM d.parcels WHERE {where}",
        columns=["n"],
        rows=[["2"]],
    )
    _, differs = _period_column_read(KNOWN, got, spec.period, stated)
    assert (differs is None) if said is None else (differs is not None and differs.endswith(said))


def test_a_reading_of_the_choice_left_to_a_later_path_names_it_there():
    """What this path cannot answer of it another is told by the same date."""
    seen = []

    def later(_question, _known, periods):
        seen.extend(periods)
        return PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])

    cannot = counted(DUE, measures=[ON_TIME | {"aggregation": "sum", "column": "tolls"}])
    asked(Writes(cannot, cannot, cannot, cannot), later=[Path("direct", later)])
    assert [(p.start, p.column) for p in seen] == [
        (date(2026, 5, 1), "COALESCE(d.parcels.put_off, d.parcels.promised)")
    ]
