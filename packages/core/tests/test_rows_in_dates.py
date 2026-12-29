"""The date the rows elsewhere are read in a period by (definition table rows_in.time). A table of
several dates has none that is its own, so a question that keeps "those who also have ..." to its
period was refused (time.ambiguous), though it had said which date it reads that very table by.

Synthetic: the stays of a mountain hut, each booked on one day and begun on another."""

from datetime import date

import pytest
from oracle.engine import differ
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

from core.knowledge.model import PartitionLag
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.nodes import SemiJoin, walk
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
    Window,
)

TODAY = date(2026, 9, 27)
GUESTS = table(
    "hut.guests",
    [column("guest_id", "string", "identifier"), column("joined_on", "date", "time")],
    role="dimension",
    key_columns=["guest_id"],
    key_verified=True,
)
CALLS = table(
    "hut.calls",
    [column("guest_id", "string", "identifier"), column("called_on", "date", "time")],
)


def stays(**more):
    held = {
        "columns": [
            column("stay_id", "string", "identifier"),
            column("guest_id", "string", "identifier"),
            column("room", "string", "code"),
            column("came_on", "date", "time"),
            column("booked_on", "date", "time"),
        ],
        "key_columns": ["stay_id"],
        "key_verified": True,
    } | more
    return table("hut.stays", held.pop("columns"), **held)


def known(of=None):
    of = of or stays()
    to = ("guest_id", "guest_id")
    return snapshot(
        [GUESTS, CALLS, of], [join(t, GUESTS.id, to) for t in ("hut.stays", "hut.calls")]
    )


def d(month: int, day: int) -> date:
    return date(2026, month, day)


CAME = [
    ("t1", "ann", "loft", d(7, 10), d(6, 20)),
    ("t2", "ann", "hall", d(8, 2), d(7, 15)),
    ("t3", "bo", "hall", d(7, 5), d(6, 1)),
    ("t4", "bo", "loft", d(6, 28), d(5, 2)),
    ("t5", "cy", "loft", d(8, 9), d(7, 30)),
    ("t6", "cy", "hall", d(7, 12), d(7, 1)),
    ("t7", "cy", "hall", d(6, 30), d(6, 25)),
]
ROWS = {
    GUESTS.id: [("ann", d(7, 1)), ("bo", d(6, 1)), ("cy", d(7, 9))],
    CALLS.id: [("ann", d(7, 2)), ("bo", d(7, 3)), ("cy", d(8, 1))],
    "hut.stays": CAME,
}
STAYS = Measure(table="hut.stays", aggregation="count", label="stays")
LOFT = Condition(table="hut.stays", column="room", op="=", value="loft")
JULY = (d(7, 1), d(7, 31))
JUNE = (d(6, 1), d(6, 30))


def on(name: str, table_id: str = "hut.stays") -> ColumnRef:
    return ColumnRef(table=table_id, column=name)


def days(within: tuple[date, date], named: ColumnRef | None = None) -> Period:
    return Period(start=within[0], end=within[1], column=named)


def asked(place: str, there: RowsIn, period: Period, **more) -> QuerySpec:
    """The stays of the guests who have such stays, asked of the question, of a figure, as a
    condition of a row, or as what they are broken down by."""
    said: dict = {"measures": [STAYS], "period": period} | more
    if place == "figure":
        said["measures"] = [STAYS.model_copy(update={"rows_in": [there]})]
    elif place == "condition":
        said["filters"] = [ConditionTree(thing_rows=there)]
    elif place == "breakdown":
        said["dimensions"] = [Dimension(table="hut.stays", label="has", rows_in=there)]
    else:
        said["rows_in"] = [there]
    return QuerySpec(answerable=True, **said)


def found(spec: QuerySpec, of=None, rows=None):
    held = known(of)
    made = compile_plan(held, spec, today_is=TODAY)
    ran = _ran(loaded(held, {**ROWS, **(rows or {})}), made.sql)
    return sorted(tuple(_plain(v) for v in r) for r in ran), [n.code for n in made.notes]


def refusal(spec: QuerySpec, of=None) -> PlanRefusal:
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known(of), spec, today_is=TODAY)
    return refused.value


def whose(*filters: Condition, **more) -> RowsIn:
    return RowsIn(table="hut.stays", subject=GUESTS.id, filters=list(filters), **more)


# Of the stays of July by each date, those of the guests who had the loft in July by it: Ann came
# to it on the 10th, and Cy booked it on the 30th.
OF_JULY = {"came_on": (1, 2), "booked_on": (2, 1)}


@pytest.mark.parametrize("place", ["question", "figure", "condition", "breakdown"])
@pytest.mark.parametrize("named", OF_JULY)
def test_a_period_named_on_one_of_two_dates_is_that_of_the_rows_asked_of(named, place):
    with_it, without = OF_JULY[named]
    got, notes = found(asked(place, whose(LOFT), days(JULY, on(named))))
    if place == "breakdown":
        assert sorted(n for _, n in got) == sorted([with_it, without])
        assert dict(got)["있음"] == with_it
    else:
        assert got == [(with_it,)]
    assert "rows_in.within" in notes and "period.on" in notes


@pytest.mark.parametrize("named", OF_JULY)
def test_a_time_bucket_of_one_of_two_dates_names_it_too(named):
    """By the month they came, or were booked, with no date named: the stays are read by that one,
    and so are those asked of."""
    by = Dimension(table="hut.stays", column=named, time_grain="month", label="month")
    got, _ = found(asked("question", whose(LOFT), days(JULY), dimensions=[by]))
    assert got == [(d(7, 1), OF_JULY[named][0])]


def test_a_date_that_only_keeps_the_record_is_none_of_two():
    """The day a row was written down is no date the stays are read by, nor those asked of."""
    columns = [
        c.model_copy(update={"time_sense": "record_keeping"}) if c.name == "booked_on" else c
        for c in stays().columns
    ]
    kept = stays(columns=columns)
    got, _ = found(asked("question", whose(LOFT), days(JULY)), kept)
    assert got == [(OF_JULY["came_on"][0],)]


def between(name: str, first: date, last: date) -> Condition:
    return Condition(table="hut.stays", column=name, op="between", value=[str(first), str(last)])


OWN_WORD = {
    # Every guest booked in June, two of them for July; the third came in June.
    "days of the other date": ([between("booked_on", *JUNE)], 3, "rows_in.own_days"),
    "days of the other date and a room": (
        [between("booked_on", *JUNE), LOFT],
        1,
        "rows_in.own_days",
    ),
    "a day of the other date": (
        [Condition(table="hut.stays", column="booked_on", op=">=", value="2026-07-30")],
        1,
        "rows_in.own_days",
    ),
    # Days of the date named, or of both: of July too.
    "days of the date named": ([between("came_on", d(7, 8), d(8, 31))], 2, "rows_in.within"),
    "days of both": (
        [between("booked_on", *JUNE), between("came_on", d(6, 28), d(8, 31))],
        2,
        "rows_in.within",
    ),
    # Whether there is a date says no day.
    "that it was booked": (
        [Condition(table="hut.stays", column="booked_on", op="is not null", value="")],
        3,
        "rows_in.within",
    ),
}


@pytest.mark.parametrize(("filters", "expected", "said"), OWN_WORD.values(), ids=OWN_WORD)
def test_days_their_own_conditions_say_of_the_other_date_are_theirs_alone(filters, expected, said):
    """Of the stays that began in July, those of the guests who booked in June: whenever they came
    of it. The days say which rows are meant, not the question's period."""
    got, notes = found(asked("question", whose(*filters), days(JULY, on("came_on"))))
    assert got == [(expected,)]
    assert said in notes and ("rows_in.ever" in notes) == (said == "rows_in.ever")


def test_a_tree_of_conditions_says_the_days_of_the_other_date_as_well():
    """Who booked in May (Bo), or on 30 July (Cy); neither booked a stay of July then."""
    may = between("booked_on", d(5, 1), d(5, 31))
    either = ConditionTree(any_of=[may, between("booked_on", d(7, 30), d(7, 30))])
    for present, expected in ((True, 2), (False, 1)):
        there = whose(kept=[either], present=present)
        got, notes = found(asked("question", there, days(JULY, on("came_on"))))
        assert got == [(expected,)] and "rows_in.own_days" in notes


def test_of_a_table_of_one_date_its_own_conditions_are_asked_within_the_period_still():
    """Its rows are read by the one date they have: what it says of it is of July."""
    one = stays(columns=[c for c in stays().columns if c.name != "booked_on"])
    rows = {"hut.stays": [r[:-1] for r in CAME]}
    late = whose(between("came_on", d(7, 8), d(8, 31)))
    got, notes = found(asked("question", late, days(JULY)), one, rows)
    assert got == [(2,)] and "rows_in.within" in notes


OWN_PERIOD = {
    "of the date the question's is": (None, "came_on", 2),
    "of the other date, the question's": (None, "booked_on", 2),
    "of the date it names": ("booked_on", "came_on", 3),
    "of the date it names, the question's too": ("came_on", "came_on", 2),
}


@pytest.mark.parametrize(("own", "named", "expected"), OWN_PERIOD.values(), ids=OWN_PERIOD)
def test_a_period_of_their_own_is_of_the_date_it_names_else_of_the_question_s(own, named, expected):
    """Of the stays of July, those of the guests of June: who came in it (Bo, Cy), or booked."""
    there = whose(period=days(JUNE, on(own) if own else None))
    if named == "booked_on":  # who booked in June: all three; in July: Ann and Cy, once and twice
        expected = 3
    for place in ("question", "condition"):
        got, notes = found(asked(place, there, days(JULY, on(named))))
        assert got == [(expected,)]
        assert "rows_in.own_period" in notes
        # Which date June is of is said where the answer says July is of the other.
        assert ("measure.period_on" in notes) is (own not in (None, named))


def test_a_period_of_their_own_names_a_date_where_the_question_names_none():
    """The calls of July of the guests who booked in June, and of those who came in it."""
    calls = Measure(table=CALLS.id, aggregation="count", label="calls")
    for name, expected in (("booked_on", 2), ("came_on", 1)):
        there = whose(period=days(JUNE, on(name)))
        spec = QuerySpec(answerable=True, measures=[calls], rows_in=[there], period=days(JULY))
        got, notes = found(spec)
        assert got == [(expected,)] and "measure.period_on" in notes


def test_by_which_date_days_of_their_own_are_is_said_of_a_table_of_several():
    """The calls are of days booked too: the question's July is of those, June of the stays'."""
    columns = [
        c.model_copy(update={"name": "booked_on"}) if c.name == "called_on" else c
        for c in CALLS.columns
    ]
    calls = CALLS.model_copy(update={"columns": columns})
    to = ("guest_id", "guest_id")
    counted = Measure(table=CALLS.id, aggregation="count", label="calls")
    for of, own, said in (
        (stays(), on("booked_on"), True),
        (stays(columns=[c for c in stays().columns if c.name != "booked_on"]), None, False),
    ):
        known = snapshot([GUESTS, calls, of], [join(t, GUESTS.id, to) for t in (of.id, calls.id)])
        spec = QuerySpec(
            answerable=True,
            measures=[counted],
            rows_in=[whose(period=days(JUNE, own))],
            period=days(JULY, on("booked_on", CALLS.id)),
        )
        codes = [n.code for n in compile_plan(known, spec, today_is=TODAY).notes]
        assert "rows_in.own_period" in codes and ("measure.period_on" in codes) is said


@pytest.mark.parametrize(
    ("own", "code"),
    [
        (on("called_on", CALLS.id), "rows_in.filter_table"),
        (on("room"), "period.column_not_time"),
        (on("left_on"), "column.unknown"),
    ],
)
def test_what_a_period_of_their_own_names_is_a_date_of_theirs(own, code):
    there = whose(period=days(JUNE, own))
    assert refusal(asked("question", there, days(JULY, on("came_on")))).code == code


def test_a_period_of_their_own_by_the_date_of_the_row_each_is_of_is_another_path_s():
    """The stays of guests who joined in June, asked of by the day the guest did: the plan reads
    them by a date of their own, and would have counted those who came or booked in it."""
    there = whose(period=days(JUNE, on("joined_on", GUESTS.id)))
    spec = asked("question", there, days(JULY, on("came_on")))
    refused = refusal(spec)
    assert (refused.code, refused.params["field"]) == (
        "plan.unplanned",
        "rows_in.period.column.via",
    )
    out = differ(known(), spec, ROWS)
    assert (out.kind, out.undefined) == ("unplanned", "rows_in.time")


NOTED = [  # the stays held each day, with the room each was given that day
    ("t1", "ann", "loft", d(6, 30), d(6, 20)),
    ("t8", "cy", "hall", d(6, 30), d(6, 10)),
    ("t1", "ann", "hall", d(7, 30), d(6, 20)),
    ("t3", "bo", "loft", d(7, 30), d(7, 1)),
    ("t5", "cy", "hall", d(7, 30), d(7, 30)),
    ("t8", "cy", "loft", d(7, 30), d(6, 10)),
    ("t1", "ann", "hall", d(7, 31), d(6, 20)),
    ("t3", "bo", "hall", d(7, 31), d(7, 1)),
    ("t5", "cy", "hall", d(7, 31), d(7, 30)),
    ("t8", "cy", "hall", d(7, 31), d(6, 10)),
]
# Of the stays held at the end of July, or those of them booked in it: whose guest was given the
# loft on a day of July (Bo and Cy), or of June (Ann).
OF_A_STATE = {"came_on": (3, 1), "booked_on": (2, 0)}


@pytest.mark.parametrize("named", OF_A_STATE)
def test_a_state_taken_each_day_is_of_its_day_whichever_date_is_named(named):
    keys = {"came_on": "2026-07-31"}
    state = stays(role="snapshot", temporal_partition_keys=["came_on"], latest_partition=keys)
    period, (of_july, of_june) = days(JULY, on(named)), OF_A_STATE[named]
    for there, expected in (
        (whose(LOFT), of_july),
        (whose(LOFT, period=days(JUNE)), of_june),
        (whose(LOFT, period=days(JUNE, on("came_on"))), of_june),
    ):
        got, _ = found(asked("question", there, period), state, {"hut.stays": NOTED})
        assert got == [(expected,)]
    other = whose(LOFT, period=days(JUNE, on("booked_on")))
    refused = refusal(asked("question", other, period), state)
    assert (refused.code, refused.params["field"]) == ("plan.unplanned", "rows_in.period.column")


def test_days_a_state_was_booked_on_keep_it_to_the_question_s_period():
    """Of the stays held at the end of July, those of the guests who held one in July that was
    booked by 15 June (Cy). A state is of its day: the condition is of what it was that day."""
    columns = [*stays().columns, column("paid_on", "date", "time")]
    keys = {"came_on": "2026-07-31"}
    of_its_day = {"temporal_partition_keys": ["came_on"], "latest_partition": keys}
    state = stays(columns=columns, role="snapshot", **of_its_day)
    early = whose(between("booked_on", d(6, 1), d(6, 15)))
    held = [(*r, None) for r in (*NOTED, ("t9", "bo", "hall", d(6, 30), d(6, 2)))]
    got, notes = found(
        asked("question", early, days(JULY, on("came_on"))), state, {"hut.stays": held}
    )
    assert got == [(2,)] and "rows_in.within" in notes


WRITTEN = [  # kept in the partition of the day each was written down
    ("t1", "ann", "loft", d(7, 10), "2026-07-10"),
    ("t3", "bo", "hall", d(7, 5), "2026-07-05"),
    ("t4", "bo", "loft", d(6, 28), "2026-07-01"),
    ("t6", "cy", "hall", d(7, 12), "2026-07-12"),
    ("t7", "cy", "hall", d(6, 30), "2026-06-30"),
    ("t5", "cy", "loft", d(8, 9), "2026-08-09"),
]


def written(**came):
    """The stays with the day each began, and that of the partition it is kept in."""
    columns = [c for c in stays().columns if c.name not in ("came_on", "booked_on")]
    came_on = column("came_on", "date", "time").model_copy(update=came)
    return stays(
        columns=[*columns, came_on, column("dt", "string", "time", partition_key=True)],
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "2026-08-09"},
    )


def test_a_period_named_on_the_partition_is_that_of_the_rows_asked_of():
    """Of the stays written down in July, those of the guests of a loft written down in it: Bo's
    began in June. By the day they began it is Ann's alone."""
    by = Dimension(table="hut.stays", column="dt", time_grain="month", label="month")
    rows = {"hut.stays": WRITTEN}
    of_it = asked("question", whose(LOFT), days(JULY, on("dt")))
    assert found(of_it, written(), rows)[0] == [(3,)]
    of_months = asked("question", whose(LOFT), days(JULY), dimensions=[by])
    assert [n for _, n in found(of_months, written(), rows)[0]] == [3]
    for named in (on("came_on"), None):
        assert found(asked("question", whose(LOFT), days(JULY, named)), written(), rows)[0] == [
            (1,)
        ]


def test_the_partition_is_another_date_only_where_the_question_reads_by_it():
    rows = {"hut.stays": WRITTEN}
    # Read by the partition: who came in June, whenever it was written down (Bo and Cy).
    of_june = whose(between("came_on", *JUNE))
    assert found(asked("question", of_june, days(JULY, on("dt"))), written(), rows)[0] == [(3,)]
    # Read by the day they began: a partition alone says no other day of them. None of July was
    # written down in August.
    of_august = whose(
        Condition(table="hut.stays", column="dt", op=">=", value="2026-08-01"),
    )
    got, notes = found(asked("question", of_august, days(JULY, on("came_on"))), written(), rows)
    assert got == [(0,)] and "rows_in.within" in notes


BY_THE_DAY = {  # each kept in the partition of the day it began, booked up to 60 days before
    "columns": [*stays().columns, column("dt", "string", "time", partition_key=True)],
    "temporal_partition_keys": ["dt"],
    "earliest_partition": {"dt": "2026-06-28"},
    "latest_partition": {"dt": "2026-08-09"},
    "partition_lag": {
        "booked_on": PartitionLag(
            min_days=-60, max_days=0, first="2026-06-01", last="2026-08-09", rows=7
        )
    },
}
ROWS_BY_THE_DAY = {"hut.stays": [(*r, r[3].isoformat()) for r in CAME]}


def test_days_they_say_are_read_as_in_a_question_of_no_period():
    """Kept in a partition for each day: of the days said, those its measured distance from the
    partition widens them to, and not every one. What is kept whole in each stays on its newest."""
    july, rows = days(JULY, on("came_on")), ROWS_BY_THE_DAY
    got, notes = found(
        asked("question", whose(between("booked_on", *JUNE)), july), stays(**BY_THE_DAY), rows
    )
    assert got == [(3,)] and "rows_in.own_days" in notes
    of_a_day = asked("question", whose(between("booked_on", d(6, 1), d(6, 1))), july)
    assert found(of_a_day, stays(**BY_THE_DAY), rows)[0] == [(1,)]
    made = compile_plan(known(stays(**BY_THE_DAY)), of_a_day, today_is=TODAY)
    [semi] = [n for n in walk(made.plan) if isinstance(n, SemiJoin)]
    [read] = [n.predicate for n in walk(semi.other) if getattr(n, "scope", "") == "partition"]
    assert (read.start, read.end) == (d(6, 1), d(7, 31))
    # A register of the stays: no guest booked two in June, in however many partitions they are.
    twice = RowsHaving(aggregation="count", op=">=", value=2)
    register = stays(**BY_THE_DAY, role="dimension")
    whole = {"hut.stays": [(*r, day) for r in CAME for day in ("2026-08-08", "2026-08-09")]}
    of_two = asked("question", whose(between("booked_on", *JUNE), having=twice), july)
    got, notes = found(of_two, register, whole)
    assert got == [(0,)] and "rows_in.latest" in notes and "rows_in.ever" not in notes


def test_days_they_say_that_the_data_has_none_of_are_another_path_s():
    """Of the stays that began in July, those of the guests who booked in October, which it does
    not reach yet: of nobody, and nothing would say why (definition table days.said)."""
    october = whose(between("booked_on", d(10, 1), d(10, 31)))
    asking, kept = asked("question", october, days(JULY, on("came_on"))), stays(**BY_THE_DAY)
    assert refusal(asking, kept).code == "plan.unplanned"
    out = differ(known(kept), asking, ROWS | ROWS_BY_THE_DAY)
    assert (out.kind, out.undefined) == ("uncovered", "days.said_past")


def test_a_date_that_only_keeps_the_record_is_not_read_for_the_partition():
    """The stays are read by the day of their partition, and so are those asked of."""
    kept = written(time_sense="record_keeping")
    got, _ = found(asked("question", whose(LOFT), days(JULY)), kept, {"hut.stays": WRITTEN})
    assert got == [(3,)]


def test_of_no_date_said_which_is_still_asked():
    """The question's period is of another table's date: a guest's calls of July, who had the loft
    in it. When did they have it?"""
    calls = Measure(table=CALLS.id, aggregation="count", label="calls")
    spec = QuerySpec(answerable=True, measures=[calls], rows_in=[whose(LOFT)], period=days(JULY))
    assert refusal(spec).code == "time.ambiguous"
    named = spec.model_copy(update={"period": days(JULY, on("called_on", CALLS.id))})
    assert refusal(named).code == "time.ambiguous"
    ever = spec.model_copy(update={"rows_in": [whose(LOFT, within="ever")]})
    assert found(ever)[0] == [(2,)]
    # Of two buckets, each of one of the dates, neither is the one.
    months = [
        Dimension(table="hut.stays", column=c, time_grain="month", label=c)
        for c in ("came_on", "booked_on")
    ]
    both = QuerySpec(
        answerable=True,
        measures=[STAYS],
        dimensions=months,
        rows_in=[whose(LOFT)],
        period=days(JULY),
    )
    assert refusal(both).code == "time.ambiguous"


def test_of_two_tables_counted_the_rows_asked_of_are_read_by_the_question_s_date():
    """The stays and the calls of July, of the guests who had the loft in it: of Ann, who came to
    it in July and called then, or of Cy, who booked it in July and called in August. And of those
    who had it in June, by the same date: Bo, who came to it then, or Ann, who booked it."""
    calls = Measure(table=CALLS.id, aggregation="count", label="calls")
    june = whose(LOFT, period=days(JUNE))
    for name, there, expected in (
        ("came_on", whose(LOFT), (1, 1)),
        ("booked_on", whose(LOFT), (2, 0)),
        ("came_on", june, (1, 1)),
        ("booked_on", june, (1, 1)),
    ):
        spec = QuerySpec(
            answerable=True, measures=[STAYS, calls], rows_in=[there], period=days(JULY, on(name))
        )
        assert found(spec)[0] == [expected], name


def test_what_the_rows_come_to_is_of_the_date_named():
    twice = RowsHaving(aggregation="count", op=">=", value=2)
    got, _ = found(asked("question", whose(having=twice), days(JULY, on("booked_on"))))
    assert got == [(2,)]  # Cy booked twice in July
    got, _ = found(asked("question", whose(having=twice), days(JULY, on("came_on"))))
    assert got == [(0,)]  # and came once, as each of them


def test_a_window_reads_the_date_it_names_of_every_row():
    """The stays that began in July within so many days of the guest's last booking, or first."""

    def within(pick: str, end_days: int) -> QuerySpec:
        near = Window(
            column=on("came_on"),
            anchor=on("booked_on"),
            anchor_pick=pick,
            start_days=0,
            end_days=end_days,
        )
        counted = STAYS.model_copy(update={"window": near})
        return QuerySpec(answerable=True, measures=[counted], period=days(JULY, on("came_on")))

    # The last bookings of Ann and Cy are after their stays of July, Bo's a month before his.
    assert found(within("latest", 12))[0] == [(0,)]
    assert found(within("earliest", 21))[0] == [(2,)]  # 20 days after Ann's first, 17 after Cy's
