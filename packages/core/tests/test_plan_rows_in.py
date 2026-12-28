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
    Dimension,
    During,
    Measure,
    Period,
    QuerySpec,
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
