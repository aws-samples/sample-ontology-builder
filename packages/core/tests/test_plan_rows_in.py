"""Rows elsewhere (rows_in) through the plan compiler: a SemiJoin on the question, a
measure or a breakdown, the other rows read by their own rules (I10), and over a range
of days after the subject's date (compiler_semantics.ko.txt,
`rows_in.range`)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.nodes import Filter, JoinPeriods, SemiJoin, walk
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    During,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 9, 27)
SUBJECTS = table(
    "x.subjects",
    [
        column("subject_id", "string", "identifier"),
        column("joined_on", "date", "time"),
        column("test_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["subject_id"],
    key_verified=True,
)
VISITS = table(
    "x.visits",
    [
        column("subject_id", "string", "identifier"),
        column("visited_on", "date", "time"),
        column("kind", "string", "code"),
    ],
    newest_date="2026-07-31",
)

KNOWN = snapshot([SUBJECTS, VISITS], [join("x.visits", "x.subjects", ("subject_id", "subject_id"))])
ROWS = {
    "x.subjects": [
        ("s1", date(2026, 7, 1), "N"),  # a visit 2 days after: within
        ("s2", date(2026, 7, 1), "N"),  # 7 days after: the end is out
        ("s3", None, "N"),  # no date: neither
        ("s4", date(2026, 7, 1), "N"),  # no visit
        ("s5", date(2026, 7, 1), "Y"),  # a test subject: no one's
    ],
    "x.visits": [
        ("s1", date(2026, 7, 3), "a"),
        ("s2", date(2026, 7, 8), "a"),
        ("s3", date(2026, 7, 2), "a"),
        ("s1", date(2026, 6, 30), "a"),
        ("s5", date(2026, 7, 2), "a"),
    ],
}
SUBJECTS_COUNTED = Measure(table="x.subjects", aggregation="count", label="대상")


def week(present: bool = True, **extra) -> RowsIn:
    return RowsIn(
        table="x.visits",
        date="visited_on",
        of=ColumnRef(table="x.subjects", column="joined_on"),
        start_days=0,
        end_days=7,
        present=present,
        **extra,
    )


def answer(spec: QuerySpec):
    c = compile_plan(KNOWN, spec, today_is=T)
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(KNOWN, ROWS), c.sql)], c


def test_subjects_with_rows_within_a_week_of_their_date_are_counted_by_a_semi_join():
    rows, c = answer(QuerySpec(answerable=True, measures=[SUBJECTS_COUNTED], rows_in=[week()]))
    assert rows == [(1,)]
    [semi] = [n for n in walk(c.plan) if isinstance(n, SemiJoin)]
    assert semi.span is not None and (semi.span.start_days, semi.span.end_days) == (0, 7)
    said = {n.code: n for n in c.notes}
    assert "membership.has" in said and said["membership.has"].params["later"].code == "later.span"
    # The visits' newest day is known: a subject whose week runs past it is said to be
    # counted in part.
    assert "rows_in.range_partial" in said
    # Without one: s2 and s4. s3 has no date to count from; s5 is a test subject.
    rows, _ = answer(QuerySpec(answerable=True, measures=[SUBJECTS_COUNTED], rows_in=[week(False)]))
    assert rows == [(2,)]


def test_rows_read_on_each_subject_s_own_days_are_never_said_read_whatever_the_period():
    """A D1 retention: a window of each subject's own days (a range from its date, a period
    later) does not say rows_in.ever, "every row whatever the period", where the SQL reads
    that subject's days alone. The window says itself."""
    from core.query.spec import Period

    july = Period(start=date(2026, 7, 1), end=date(2026, 7, 2))
    later = RowsIn(
        table="x.visits",
        date="visited_on",
        of=ColumnRef(table="x.subjects", column="joined_on"),
        grain="day",
        after=1,
        within="question",
    )
    for rows_in in (week(), later):
        _, c = answer(
            QuerySpec(answerable=True, measures=[SUBJECTS_COUNTED], rows_in=[rows_in], period=july)
        )
        codes = [n.code for n in c.notes]
        assert "rows_in.ever" not in codes, rows_in
        assert "membership.has" in codes or "presence.has" in codes


@pytest.mark.parametrize("kept", ["whole", "by the day", "by the day, none known yet"])
def test_every_row_of_a_table_that_has_a_date_is_not_said_to_be_of_a_table_without(kept):
    """Whoever ever had a visit, among those of July: every visit is read since it was asked for,
    not since the visits have no date."""
    visits = VISITS
    if kept != "whole":
        visits = VISITS.model_copy(
            update={
                "temporal_partition_keys": ["visited_on"],
                "latest_partition": {"visited_on": "2026-07-31"} if kept == "by the day" else {},
            }
        )
    badges = table("x.badges", [c for c in VISITS.columns if c.name != "visited_on"])
    to = ("subject_id", "subject_id")
    known = snapshot(
        [SUBJECTS, visits, badges], [join(t.id, SUBJECTS.id, to) for t in (visits, badges)]
    )
    july = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    for asked, said in (
        (RowsIn(table="x.visits", within="ever"), "rows_in.ever"),
        (RowsIn(table="x.visits"), "rows_in.within"),
        (RowsIn(table="x.badges", within="ever"), "rows_in.undated"),
        (RowsIn(table="x.badges"), "rows_in.undated"),
    ):
        spec = QuerySpec(answerable=True, measures=[SUBJECTS_COUNTED], rows_in=[asked], period=july)
        notes = {n.code for n in compile_plan(known, spec, today_is=T).notes}
        assert notes & {"rows_in.ever", "rows_in.within", "rows_in.undated"} == {said}, asked


@pytest.mark.parametrize("place", ["question", "figure", "breakdown", "condition"])
def test_days_of_their_own_are_said_wherever_the_rows_are_asked_of(place):
    """Who joined in July, and had a visit in the first half of August: a condition of a row said
    neither those days nor that the data does not reach the end of them yet."""
    asked = RowsIn(table="x.visits", period=Period(start=date(2026, 8, 1), end=date(2026, 8, 15)))
    said: dict = {
        "question": {"rows_in": [asked]},
        "figure": {"measures": [SUBJECTS_COUNTED.model_copy(update={"rows_in": [asked]})]},
        "breakdown": {"dimensions": [Dimension(table="x.subjects", label="has", rows_in=asked)]},
        "condition": {"filters": [ConditionTree(thing_rows=asked)]},
    }[place]
    july = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    spec = QuerySpec(answerable=True, **{"measures": [SUBJECTS_COUNTED], "period": july} | said)
    to = [join("x.visits", "x.subjects", ("subject_id", "subject_id"))]
    for newest, partly in (("2026-08-05", True), ("2026-08-15", False)):
        known = snapshot([SUBJECTS, VISITS.model_copy(update={"newest_date": newest})], to)
        notes = {n.code: n.params for n in compile_plan(known, spec, today_is=T).notes}
        assert notes["rows_in.own_period"]["start"] == "2026-08-01"
        assert notes["rows_in.own_period"]["end"] == "2026-08-15"
        assert ("rows_in.period_partial" in notes) is partly


def test_a_measure_and_a_breakdown_read_the_range_alike():
    rows, _ = answer(
        QuerySpec(
            answerable=True,
            measures=[
                SUBJECTS_COUNTED,
                SUBJECTS_COUNTED.model_copy(update={"label": "그중", "rows_in": [week()]}),
            ],
        )
    )
    assert rows == [(4, 1)]
    by = Dimension(table="x.subjects", column="", label="방문", rows_in=week())
    rows, c = answer(QuerySpec(answerable=True, measures=[SUBJECTS_COUNTED], dimensions=[by]))
    # s3, of no date, is in neither group; s5 is no one's.
    assert sorted(rows) == [("없음", 2), ("있음", 1)]
    assert "groups.elsewhere" in [n.code for n in c.notes]


def test_rows_elsewhere_are_read_by_their_own_rules_and_conditions():
    # A visit of kind b is none: s1's visits are all of kind a.
    rows, c = answer(
        QuerySpec(
            answerable=True,
            measures=[SUBJECTS_COUNTED],
            rows_in=[week(filters=[Condition(table="x.visits", column="kind", op="=", value="b")])],
        )
    )
    assert rows == [(0,)]
    [semi] = [n for n in walk(c.plan) if isinstance(n, SemiJoin)]
    rules = [n for n in walk(semi.other) if isinstance(n, Filter) and n.scope == "rule"]
    assert rules and "EXISTS" in c.sql and "Filter" in c.explain


def test_a_calendar_is_of_the_counted_rows_period_not_of_the_rows_elsewhere():
    """The other table's period filter (a SemiJoin's `other`) does not decide whose date
    the question's period is on: the calendar is the period's months (§2.3)."""
    spec = QuerySpec(
        answerable=True,
        measures=[SUBJECTS_COUNTED],
        dimensions=[
            Dimension(
                table="x.subjects",
                column="joined_on",
                label="가입월",
                time_grain="month",
                fill=True,
            )
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 8, 31)),
        rows_in=[RowsIn(table="x.visits")],
    )
    rows, _ = answer(spec)
    # s1 and s2 visited in the period (s3 joined on no day, s5 is a test subject); no
    # subject joined in August, a month of 0.
    assert rows == [(date(2026, 7, 1), 2), (date(2026, 8, 1), 0)]


def test_the_subject_of_rows_elsewhere_is_the_one_the_counted_columns_name_on_both():
    """Plays and logins both point at a player and a game. Players with a login, counted
    by player: the counted column names the subject (query/subjects.py, phase 1's order:
    the subject stated, the one the counted columns name, the nearest, a tie refused); the
    plan read only a common parent and refused (10 csv pins, phase 1 = gold)."""
    import pytest
    from test_query_semantics import column, join, run, snapshot, table

    from core.query.plan import PlanRefusal
    from core.query.spec import Measure, QuerySpec, RowsIn

    players = table(
        "t.players",
        [column("player_id", "string", "identifier")],
        role="dimension",
        key_columns=["player_id"],
        key_verified=True,
    )
    games = table(
        "t.games",
        [column("game_id", "string", "identifier")],
        role="dimension",
        key_columns=["game_id"],
        key_verified=True,
    )
    plays = table(
        "t.plays",
        [column("player_id", "string", "identifier"), column("game_id", "string", "identifier")],
    )
    logins = table(
        "t.logins",
        [column("player_id", "string", "identifier"), column("game_id", "string", "identifier")],
    )
    known = snapshot(
        [players, games, plays, logins],
        [
            join("t.plays", "t.players", ("player_id", "player_id")),
            join("t.plays", "t.games", ("game_id", "game_id")),
            join("t.logins", "t.players", ("player_id", "player_id")),
            join("t.logins", "t.games", ("game_id", "game_id")),
        ],
    )
    rows = {
        "t.players": [("p1",), ("p2",), ("p3",)],
        "t.games": [("g1",), ("g2",)],
        "t.plays": [("p1", "g1"), ("p2", "g1"), ("p3", "g2")],
        # p2 logged in to g2 only: a login of the player, not of that play's game.
        "t.logins": [("p1", "g1"), ("p2", "g2")],
    }
    by_player = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="t.plays", aggregation="count_distinct", column="player_id", label="n")
        ],
        rows_in=[RowsIn(table="t.logins", within="ever")],
    )
    compiled = compile_plan(known, by_player, today_is=T)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(known, rows), compiled.sql)]
    assert got == run(known, by_player, rows) == [(2,)]
    # Rows counted, no column naming either: two subjects equally near, refused by both.
    any_row = by_player.model_copy(
        update={"measures": [Measure(table="t.plays", aggregation="count", label="n")]}
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, any_row, today_is=T)
    assert refused.value.code == "rows_in.subject"


def test_a_table_whose_label_is_its_description_is_named_by_its_name():
    """An analysis writing a table's whole description as its label would have every plan
    note name the table by it ("<two sentences>에 행이 없는 플레이어만
    셌습니다"). A label that is no name (labels.a_name) names nothing: the table's name."""
    from test_plan_resolve import SHOP, T

    from core.query.plan import compile_plan
    from core.query.spec import Measure, QuerySpec, RowsIn

    said = "로그인 기록을 한 건씩 담는 테이블이다. 플레이어가 언제 접속했는지 기록한다."
    described = SHOP.model_copy(
        update={
            "tables": [
                t.model_copy(update={"label": said}) if t.id == "dw.logs" else t
                for t in SHOP.tables
            ]
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.orders",
                aggregation="count",
                label="건수",
                rows_in=[RowsIn(table="dw.logs")],
            )
        ],
    )
    notes = [n.text for n in compile_plan(described, spec, today_is=T).notes]
    assert any("logs" in n for n in notes), notes
    assert not any(said[:10] in n for n in notes), notes


# ======================================================================================
# The rows inside another table's periods (definition table during): a purchase inside its player's
# event, from the event's first day to its last, both in. Counted once when the answer
# reads nothing of the events; once for each event it is in, by the event's columns,
# when it does.
# ======================================================================================

D_PLAYERS = table(
    "g.players",
    [column("player_id", "string", "identifier")],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
D_PAY = table(
    "g.pay",
    [
        column("paid_on", "date", "time"),
        column("player_id", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
)
D_EVENTS = table(
    "g.events",
    [
        column("player_id", "string", "identifier"),
        column("kind", "string", "code"),
        column("starts", "date", "time"),
        column("ends", "date", "time"),
    ],
)
D_KNOWN = snapshot(
    [D_PLAYERS, D_PAY, D_EVENTS],
    joins=[
        join("g.pay", "g.players", ("player_id", "player_id")),
        join("g.events", "g.players", ("player_id", "player_id")),
    ],
)
D_ROWS = {
    "g.players": [("p1",), ("p2",)],
    "g.pay": [
        (date(2026, 7, 1), "p1", 10.0),  # in p1's sale and its pass
        (date(2026, 7, 5), "p1", 20.0),  # in p1's sale only
        (date(2026, 7, 9), "p1", 40.0),  # in none (the sale ended 7/5)
        (date(2026, 7, 1), "p2", 80.0),  # in p2's event of no end: none
    ],
    "g.events": [
        ("p1", "sale", date(2026, 7, 1), date(2026, 7, 5)),
        ("p1", "pass", date(2026, 6, 20), date(2026, 7, 1)),
        ("p2", "sale", date(2026, 7, 1), None),
    ],
}
DURING = During(
    column=ColumnRef(table="g.pay", column="paid_on"), table="g.events", start="starts", end="ends"
)
TOTAL = Measure(table="g.pay", aggregation="sum", column="amt", label="합")


def _during_answer(spec: QuerySpec):
    c = compile_plan(D_KNOWN, spec, today_is=date(2026, 9, 27))
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(D_KNOWN, D_ROWS), c.sql)], c


def test_a_row_inside_any_period_of_its_subject_is_counted_once():
    rows, c = _during_answer(QuerySpec(answerable=True, measures=[TOTAL], during=DURING))
    assert rows == [(30.0,)]  # 10 + 20: once each, whatever periods hold them
    assert not [n for n in walk(c.plan) if isinstance(n, JoinPeriods)]
    assert [n.code for n in c.notes] == ["during.once"]


def test_broken_down_by_a_period_s_column_a_row_counts_once_for_each_period_it_is_in():
    by_kind = Dimension(table="g.events", column="kind", label="이벤트")
    rows, c = _during_answer(
        QuerySpec(answerable=True, measures=[TOTAL], dimensions=[by_kind], during=DURING)
    )
    assert sorted(rows) == [("pass", 10.0), ("sale", 30.0)]
    assert [n.code for n in c.notes] == ["during.each"]


def test_a_condition_on_the_periods_table_chooses_the_periods():
    sales = Condition(table="g.events", column="kind", op="=", value="pass")
    rows, _ = _during_answer(
        QuerySpec(answerable=True, measures=[TOTAL], filters=[sales], during=DURING)
    )
    assert rows == [(10.0,)]
    chosen = DURING.model_copy(update={"filters": [sales]})
    rows, _ = _during_answer(QuerySpec(answerable=True, measures=[TOTAL], during=chosen))
    assert rows == [(10.0,)]


def test_a_condition_on_the_rows_beside_one_on_their_periods_is_the_rows_own():
    sale = Condition(table="g.events", column="kind", op="=", value="sale")
    large = Condition(table="g.pay", column="amt", op=">", value="15")
    for both in ([sale, large], [large, sale]):
        rows, _ = _during_answer(
            QuerySpec(answerable=True, measures=[TOTAL], filters=both, during=DURING)
        )
        assert rows == [(20.0,)]  # of the 10 and the 20 inside p1's sale


D_DATED = D_KNOWN.model_copy(
    update={
        "tables": [
            D_PLAYERS,
            D_PAY,
            D_EVENTS.model_copy(
                update={
                    "columns": [
                        column("base_dt", "string", "time", partition_key=True),
                        *D_EVENTS.columns,
                    ],
                    "temporal_partition_keys": ["base_dt"],
                    "latest_partition": {"base_dt": "2026-07-29"},
                }
            ),
        ]
    }
)
BY_KIND = Dimension(table="g.events", column="kind", label="이벤트")


@pytest.mark.parametrize("by_period", [False, True])
def test_measured_repeated_keys_are_said_only_when_each_matching_period_is_counted(by_period):
    # The first payment belongs to two periods of the same player.
    direct = join("g.pay", "g.events", ("player_id", "player_id"))
    direct.parent_unique, direct.parent_repeats = False, 1
    known = snapshot([D_PAY, D_EVENTS], joins=[direct])
    spec = QuerySpec(
        answerable=True, measures=[TOTAL], dimensions=[BY_KIND] if by_period else [], during=DURING
    )
    c = compile_plan(known, spec, today_is=T)
    rows = sorted(_ran(loaded(known, D_ROWS), c.sql))
    warnings = [n.params for n in c.notes if n.code == "join.parent_repeats"]
    if by_period:
        assert rows == [("pass", 10.0), ("sale", 30.0)]
        assert warnings == [{"table": "events", "keys": 1}]
    else:
        assert rows == [(30.0,)]
        assert not warnings


def test_a_measurement_on_the_shared_subject_does_not_describe_the_periods():
    # Payments and events share a player key, but the query never joins player rows.
    known = D_KNOWN.model_copy(deep=True)
    for edge in known.joins:
        edge.parent_unique, edge.parent_repeats = False, 1
    spec = QuerySpec(answerable=True, measures=[TOTAL], dimensions=[BY_KIND], during=DURING)
    compiled = compile_plan(known, spec, today_is=T)
    assert [n.code for n in compiled.notes] == ["during.each"]


@pytest.mark.parametrize("dimensions,said", [([], "during.once"), ([BY_KIND], "during.each")])
def test_a_dated_periods_table_s_every_partition_is_said_by_the_during_note(dimensions, said):
    # The periods are read from every partition of their table, once or each: said by
    # the during note alone, not as a scan of the question's own (with no period to name).
    spec = QuerySpec(answerable=True, measures=[TOTAL], dimensions=dimensions, during=DURING)
    c = compile_plan(D_DATED, spec, today_is=T)
    read = [n for n in walk(c.plan) if isinstance(n, Filter) and n.scope == "partition"]
    assert [f.predicate.table.id for f in read] == ["g.events"]
    assert [n.code for n in c.notes] == [said]


def test_a_figure_of_the_periods_themselves_is_not_planned():
    events = Measure(table="g.events", aggregation="count", label="이벤트 수")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(D_KNOWN, QuerySpec(answerable=True, measures=[events], during=DURING))
    assert refused.value.code == "plan.unplanned"


def test_figures_each_on_a_partition_key_read_only_their_partitions_by_a_breakdown():
    """§2.3 rule 1's exception: when every
    figure's own condition is on a partition key, that is its period. The question reads
    the rows inside any of them, and its groups are those rows' (a group of none of them is
    no row), said; a figure without one reads the whole period again."""
    from test_query_semantics import FEB_TO_APR, MONTHLY, PAY, PAY_BY_PLATFORM, PAY_METRICS

    from core.query.plan.nodes import InRanges

    partitioned = PAY.model_copy(
        update={
            "temporal_partition_keys": ["paid_on"],
            "latest_partition": {"paid_on": "2026-04-30"},
        }
    )
    knowing = snapshot([partitioned], metrics=PAY_METRICS)
    on_day = Measure(
        metric="dw.pay.revenue",
        label="4월 10일",
        filters=[Condition(table="dw.pay", column="paid_on", op="=", value="2026-04-10")],
    )
    spec = QuerySpec(
        answerable=True, measures=[on_day], dimensions=[PAY_BY_PLATFORM], period=FEB_TO_APR
    )
    c = compile_plan(knowing, spec, today_is=date(2026, 9, 27))
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(knowing, MONTHLY), c.sql)]
    assert got == [("aos", 300.0)]
    assert [n for n in walk(c.plan) if isinstance(n, Filter) and isinstance(n.predicate, InRanges)]
    assert "measure.partition_range" in [n.code for n in c.notes]
    every = spec.model_copy(
        update={"measures": [on_day, Measure(table="dw.pay", aggregation="count", label="건")]}
    )
    c = compile_plan(knowing, every, today_is=date(2026, 9, 27))
    got = sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(knowing, MONTHLY), c.sql))
    assert got == [("aos", 300.0, 2), ("ios", 0.0, 1)]
    assert "measure.partition_range" not in [n.code for n in c.notes]


def kept_by_day(*dates: str, role: str = "event"):
    """The visits, a partition for each day they arrived, and each of these dates of their own; and
    the rows: on the newest day s2 came twice, once of kind a, and s1's of kind a is a day old."""
    visits = table(
        "x.visits",
        [
            column("dt", "string", "time", partition_key=True),
            column("subject_id", "string", "identifier"),
            column("kind", "string", "code"),
            *(column(name, "date", "time") for name in dates),
        ],
        role=role,
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "2026-07-31"},
        earliest_partition={"dt": "2026-07-30"},
    )
    known = snapshot(
        [SUBJECTS, visits], [join("x.visits", "x.subjects", ("subject_id", "subject_id"))]
    )
    came = [
        ("2026-07-30", "s1", "a"),
        ("2026-07-30", "s3", "b"),
        ("2026-07-31", "s1", "b"),
        ("2026-07-31", "s2", "a"),
        ("2026-07-31", "s2", "b"),
        ("2026-07-31", "s3", "b"),
    ]
    held = {**ROWS, "x.visits": [(*r, *(date.fromisoformat(r[0]) for _ in dates)) for r in came]}
    return known, held


VISITS_COUNTED = Measure(table="x.visits", aggregation="count", label="visits")
OF_KIND_A = [Condition(table="x.visits", column="kind", op="=", value="a")]
ASKED_OF_WHOSE = {
    "of kind a": (dict(filters=OF_KIND_A), 2),
    "of kind a on any day": (dict(filters=OF_KIND_A, within="ever"), 3),
    "never of kind a": (dict(filters=OF_KIND_A, present=False), 2),
    "twice": (dict(having=RowsHaving(aggregation="count", op=">=", value=2)), 2),
}


def asked_at(place: str, **said) -> QuerySpec:
    """The visits of the subjects whose own visits are so: asked of the question, of a figure, as a
    condition of a row, or as what the visits are broken down by."""
    there = RowsIn(table="x.visits", subject="x.subjects", **said)
    if place == "figure":
        of_it = VISITS_COUNTED.model_copy(update={"rows_in": [there]})
        return QuerySpec(answerable=True, measures=[of_it])
    if place == "condition":
        whose = ConditionTree(thing_rows=there)
        return QuerySpec(answerable=True, measures=[VISITS_COUNTED], filters=[whose])
    if place == "breakdown":
        has = Dimension(table="x.visits", label="has", rows_in=there)
        return QuerySpec(answerable=True, measures=[VISITS_COUNTED], dimensions=[has])
    return QuerySpec(answerable=True, measures=[VISITS_COUNTED], rows_in=[there])


def read_from(known, rows, spec):
    c = compile_plan(known, spec, today_is=T)
    return sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(known, rows), c.sql)), c


@pytest.mark.parametrize(
    ("place", "asks"),
    [
        (place, asks)
        for place in ("question", "figure", "condition", "breakdown")
        for asks, (said, _) in ASKED_OF_WHOSE.items()
        if place != "breakdown" or "present" not in said  # a breakdown shows both
    ],
)
def test_which_of_two_dates_is_not_asked_where_the_question_says_no_period(place, asks):
    """No period: the visits are those of the newest partition, and so are the others of whoever
    each is of. No date of theirs is read, so a second one leaves nothing to be told apart; such a
    question was refused (time.ambiguous)."""
    said, expected = ASKED_OF_WHOSE[asks]
    one, two = (
        read_from(*kept_by_day(*dates), asked_at(place, **said))
        for dates in (("visited_on",), ("visited_on", "booked_on"))
    )
    if place == "breakdown":
        assert dict(two[0])["있음"] == expected and sum(n for _, n in two[0]) == 4
    else:
        assert two[0] == [(expected,)]
    assert two[0] == one[0]
    assert [n.code for n in two[1].notes] == [n.code for n in one[1].notes]


def test_of_two_dates_a_question_that_reads_one_still_asks_which():
    """A period on neither, or the visits beside another table's figure along its date."""
    known, _ = kept_by_day("visited_on", "booked_on")
    july = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    asked = asked_at("question", filters=OF_KIND_A)
    along = Dimension(table="x.subjects", column="joined_on", time_grain="month", label="month")
    beside = asked.model_copy(
        update={"measures": [VISITS_COUNTED, SUBJECTS_COUNTED], "dimensions": [along]}
    )
    for spec in (asked.model_copy(update={"period": july}), beside):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, spec, today_is=T)
        assert refused.value.code == "time.ambiguous"


@pytest.mark.parametrize("grain", ["day", "month"])
@pytest.mark.parametrize("on", ["visited_on", "booked_on", "dt"])
def test_along_a_date_of_theirs_every_day_is_read_of_both(on, grain):
    """Day by day or by the month: the subjects' own visits of every partition, as those counted."""
    known, rows = kept_by_day("visited_on", "booked_on")
    by = Dimension(table="x.visits", column=on, time_grain=grain, label="when")
    asked = asked_at("question", filters=OF_KIND_A).model_copy(update={"dimensions": [by]})
    found, _ = read_from(known, rows, asked)
    # s1's two visits and s2's two: s1 had one of kind a the day before.
    days = [(date(2026, 7, 30), 1), (date(2026, 7, 31), 3)]
    assert found == (days if grain == "day" else [(date(2026, 7, 1), 4)])


@pytest.mark.parametrize(("counted", "expected"), [(SUBJECTS_COUNTED, 1), (VISITS_COUNTED, 2)])
def test_along_a_date_that_is_not_theirs_the_visits_are_of_the_newest_partition(counted, expected):
    """The subjects by the month they joined, those with a visit of kind a; and the visits by that
    month: neither is a series of the visits. s1's of kind a is not on the newest day."""
    known, rows = kept_by_day("visited_on", "booked_on")
    by = Dimension(table="x.subjects", column="joined_on", time_grain="month", label="joined")
    asked = asked_at("question", filters=OF_KIND_A)
    spec = asked.model_copy(update={"measures": [counted], "dimensions": [by]})
    found, _ = read_from(known, rows, spec)
    assert found == [(date(2026, 7, 1), expected)]


@pytest.mark.parametrize("dates", [("visited_on",), ("visited_on", "booked_on")])
def test_a_state_taken_each_day_is_read_on_its_newest_whichever_dates_it_holds(dates):
    known, rows = kept_by_day(*dates, role="snapshot")
    found, _ = read_from(known, rows, asked_at("question", filters=OF_KIND_A))
    assert found == [(2,)]
    # By another of its dates it is still its newest day, by its day each day's own.
    by = Dimension(table="x.visits", column="visited_on", time_grain="day", label="when")
    asked = asked_at("question", filters=OF_KIND_A)
    found, _ = read_from(known, rows, asked.model_copy(update={"dimensions": [by]}))
    assert found == [(date(2026, 7, 31), 2)]
    by = by.model_copy(update={"column": "dt"})
    found, _ = read_from(known, rows, asked.model_copy(update={"dimensions": [by]}))
    assert [r[:2] for r in found] == [(date(2026, 7, 30), 1), (date(2026, 7, 31), 3)]
