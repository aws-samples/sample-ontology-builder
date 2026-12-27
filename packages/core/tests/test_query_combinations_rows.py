"""The rows each figure counts where features meet, run on rows: whether a subject has
rows elsewhere (the other table's inherited rule, a row of no subject, a snapshot read on
every day, a table of no date), a condition and its opposite over rows without a value,
the time since the row before and a date picked among a subject's rows (each over the
rows the rules keep), and funnels whose steps repeat or are written as days.
"""

import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, compiled, join, run, snapshot, table

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

# u2 is a test player: its purchase is not a purchase, and a login of its own is not one.
PLAYERS = table(
    "g.players",
    [
        column("player_id", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
ACCOUNTS = table(
    "g.accounts",
    [column("player_id", "string", "identifier")],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
LOGINS = table(
    "g.logins",
    [column("login_on", "date", "time"), column("player_id", "string", "identifier")],
)
PURCHASES = table(
    "g.purchases",
    [
        column("paid_on", "date", "time"),
        column("player_id", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
)
# Logins tie to accounts only; purchases tie to accounts and to the players who mark tests.
BOUGHT = snapshot(
    [PLAYERS, ACCOUNTS, LOGINS, PURCHASES],
    [
        join("g.logins", "g.accounts", ("player_id", "player_id")),
        join("g.purchases", "g.accounts", ("player_id", "player_id")),
        join("g.purchases", "g.players", ("player_id", "player_id")),
    ],
)
BOUGHT_ROWS = {
    "g.players": [("u1", "N"), ("u2", "Y"), ("u3", "N")],
    "g.accounts": [("u1",), ("u2",), ("u3",)],
    "g.logins": [(date(2026, 7, 5), "u1"), (date(2026, 7, 5), "u2"), (date(2026, 7, 5), "u3")],
    "g.purchases": [(date(2026, 7, 6), "u1", 10.0), (date(2026, 7, 6), "u2", 10.0)],
}


@pytest.mark.parametrize("present, players", [(True, 1), (False, 2)])
def test_rows_elsewhere_lose_only_the_rows_their_parent_excludes(present, players):
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.logins", column="player_id", aggregation="count_distinct", label="접속자"
            )
        ],
        rows_in=[RowsIn(table="g.purchases", present=present)],
        period=JULY,
    )
    # u1 bought; u2's purchase is a test player's; u3 bought nothing.
    assert run(BOUGHT, spec, BOUGHT_ROWS) == [(players,)]


RETURNS_ROWS = {
    "g.players": [("u1", "N"), ("u2", "N"), ("u3", "Y")],
    "g.logins": [
        (date(2026, 7, 5), "u1"),
        (date(2026, 7, 5), "u2"),
        (date(2026, 7, 5), "u3"),
        (date(2026, 8, 5), "u1"),
        (date(2026, 8, 5), "u3"),
    ],
}


@pytest.mark.parametrize("newest", ["2026-08-31", "2026-08-15"])
def test_players_back_a_month_later_leave_out_only_the_test_players(newest):
    logins = LOGINS.model_copy(update={"newest_date": newest})
    returns = snapshot(
        [PLAYERS, logins], [join("g.logins", "g.players", ("player_id", "player_id"))]
    )
    back = RowsIn(
        table="g.logins",
        date="login_on",
        of=ColumnRef(table="g.logins", column="login_on"),
        grain="month",
        after=1,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.logins", column="player_id", aggregation="count_distinct", label="7월"
            ),
            Measure(
                table="g.logins",
                column="player_id",
                aggregation="count_distinct",
                label="8월 복귀",
                rows_in=[back],
            ),
        ],
        period=JULY,
    )
    # u3 is a test player, out of both: u1 and u2 in July, u1 back in August.
    assert run(returns, spec, RETURNS_ROWS) == [(2, 1)]
    partial = any("2026-08-15까지만" in n.text for n in compiled(returns, spec).notes)
    assert partial == (newest == "2026-08-15")


# A subject's rows whose key is empty belong to no subject: neither with rows elsewhere
# nor without them.
KEYED = snapshot(
    [PLAYERS, LOGINS, PURCHASES],
    [
        join("g.logins", "g.players", ("player_id", "player_id")),
        join("g.purchases", "g.players", ("player_id", "player_id")),
    ],
)
KEYED_ROWS = {
    "g.players": [("u1", "N"), ("u2", "N")],
    "g.logins": [
        (date(2026, 7, 5), "u1"),
        (date(2026, 7, 5), "u2"),
        (date(2026, 7, 5), None),
        (date(2026, 7, 6), None),
    ],
    "g.purchases": [(date(2026, 7, 6), "u1", 10.0), (date(2026, 7, 7), None, 5.0)],
}
LOGIN_ROWS = Measure(table="g.logins", aggregation="count", label="접속 건수")


@pytest.mark.parametrize("present", [True, False])
def test_a_row_without_a_subject_is_neither_with_nor_without_rows_elsewhere(present):
    spec = QuerySpec(
        answerable=True,
        measures=[LOGIN_ROWS],
        rows_in=[RowsIn(table="g.purchases", present=present)],
        period=JULY,
    )
    # u1's login with a purchase, u2's without; the two logins of no one are neither.
    assert run(KEYED, spec, KEYED_ROWS) == [(1,)]
    said = any("player_id" in n.text and "뺐" in n.text for n in compiled(KEYED, spec).notes)
    assert said == (not present)


def test_a_breakdown_by_rows_elsewhere_leaves_out_the_rows_of_no_subject_and_says_so():
    spec = QuerySpec(
        answerable=True,
        measures=[LOGIN_ROWS],
        dimensions=[
            Dimension(
                table="g.logins",
                column="player_id",
                label="구매",
                rows_in=RowsIn(table="g.purchases"),
            )
        ],
        period=JULY,
    )
    assert sorted(run(KEYED, spec, KEYED_ROWS)) == [("없음", 1), ("있음", 1)]
    assert any("player_id" in n.text and "뺐" in n.text for n in compiled(KEYED, spec).notes)


# A daily list of VIPs: u3 was one in June, u1 on 07-10, u2 on the newest day.
VIP = table(
    "g.vip",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("player_id", "string", "identifier"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
BLOCKED = table(
    "g.blocked",
    [column("player_id", "string", "identifier"), column("reason", "string", "code")],
)
LISTED = snapshot(
    [PLAYERS, LOGINS, VIP, BLOCKED],
    [
        join("g.logins", "g.players", ("player_id", "player_id")),
        join("g.vip", "g.players", ("player_id", "player_id")),
        join("g.blocked", "g.players", ("player_id", "player_id")),
    ],
)
LISTED_ROWS = {
    "g.players": [("u1", "N"), ("u2", "N"), ("u3", "N")],
    "g.logins": [(date(2026, 7, 5), "u1"), (date(2026, 7, 5), "u2"), (date(2026, 7, 5), "u3")],
    "g.vip": [("2026-06-10", "u3"), ("2026-07-10", "u1"), ("2026-07-29", "u2")],
    "g.blocked": [("u1", "spam")],
}
PLAYERS_SEEN = Measure(
    table="g.logins", column="player_id", aggregation="count_distinct", label="접속자"
)


@pytest.mark.parametrize(
    "within, period, players, read",
    [
        ("ever", JULY, 3, "기간과 상관없이"),
        ("ever", None, 3, "기간과 상관없이"),
        ("question", JULY, 2, "질문 기간"),
        ("question", None, 1, None),
    ],
)
def test_a_snapshot_elsewhere_is_read_on_every_day_when_ever_is_asked(
    within, period, players, read
):
    spec = QuerySpec(
        answerable=True,
        measures=[PLAYERS_SEEN],
        rows_in=[RowsIn(table="g.vip", within=within)],
        period=period,
    )
    assert run(LISTED, spec, LISTED_ROWS) == [(players,)]
    notes = [n.text for n in compiled(LISTED, spec).notes if n.text.startswith("vip의 행")]
    assert [read in n for n in notes] == ([True] if read else [])


def test_rows_elsewhere_without_a_date_are_not_said_to_be_the_question_s_period():
    spec = QuerySpec(
        answerable=True,
        measures=[PLAYERS_SEEN],
        rows_in=[RowsIn(table="g.blocked")],
        period=JULY,
    )
    assert run(LISTED, spec, LISTED_ROWS) == [(1,)]
    notes = [n.text for n in compiled(LISTED, spec).notes]
    assert not any("질문 기간" in n for n in notes)
    assert any("blocked" in n and "날짜가 없어" in n for n in notes)


# A condition that a value is not something keeps the rows without a value: with the rows
# where it is, they are every row.
SOLD = table(
    "dw.sold",
    [
        column("paid_on", "date", "time"),
        column("country_cd", "string", "code"),
        column("status", "string", "code", excludes_rows_when="TEST"),
        column("amt", "double", "measure"),
    ],
)
SOLD_ROWS = {
    "dw.sold": [
        (date(2026, 7, 1), "KR", "PAID", 10.0),
        (date(2026, 7, 1), "JP", "PAID", 20.0),
        (date(2026, 7, 1), None, "PAID", 40.0),
        (date(2026, 7, 2), "KR", None, 100.0),
        (date(2026, 7, 2), "US", "REFUND", 200.0),
        (date(2026, 7, 2), "KR", "TEST", 1000.0),
    ]
}


def _sold(*filters):
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sold", column="amt", aggregation="sum", label="매출")],
        filters=list(filters),
        period=JULY,
    )


def _on(column, op, value):
    return Condition(table="dw.sold", column=column, op=op, value=value)


@pytest.mark.parametrize(
    "op, value, total",
    [
        ("=", "KR", 110.0),
        ("!=", "KR", 260.0),
        ("in", ["KR", "JP"], 130.0),
        ("not in", ["KR", "JP"], 240.0),
        ("!=", ["KR", "JP"], 240.0),
        ("like", "K%", 110.0),
        ("not like", "K%", 260.0),
    ],
)
def test_a_condition_and_its_opposite_together_count_every_row(op, value, total):
    sold = snapshot([SOLD])
    spec = _sold(_on("country_cd", op, value))
    # Of the 370 the rule keeps (the TEST row out), the rows of no country are not KR:
    # they are in the opposite, and the two add up to it.
    assert run(sold, spec, SOLD_ROWS) == [(total,)]
    assert run(sold, _sold(), SOLD_ROWS) == [(370.0,)]
    kept = any(
        "country_cd" in n.text and "값이 없는 행" in n.text for n in compiled(sold, spec).notes
    )
    assert kept == op.startswith(("!", "not"))


def test_rows_without_a_value_are_said_to_be_kept_or_left_out_only_if_there_are_any():
    # How many rows have no value is not measured yet: the notes say what happens to any.
    kept = compiled(snapshot([SOLD]), _sold(_on("country_cd", "!=", "KR"))).notes
    assert [n.text for n in kept if n.code == "filter.null_kept"] == [
        "sold.country_cd != KR: sold.country_cd 값이 없는 행이 있다면 그 값이 아니므로 "
        "남겼습니다. 빼려면 sold.country_cd 값이 있는 행만 보라고 해 주세요."
    ]
    spec = QuerySpec(
        answerable=True,
        measures=[LOGIN_ROWS],
        dimensions=[
            Dimension(
                table="g.logins",
                column="player_id",
                label="구매",
                rows_in=RowsIn(table="g.purchases"),
            )
        ],
        period=JULY,
    )
    left = [n.text for n in compiled(KEYED, spec).notes if n.code == "rows_in.no_subject"]
    assert left and all("비어 있는 행이 있다면" in n for n in left)


def test_not_a_value_of_a_rule_column_keeps_the_rows_without_one_as_the_rule_does():
    sold = snapshot([SOLD])
    # PAID 70, and not PAID: the row of no status 100 and the refund 200, the TEST row out.
    assert run(sold, _sold(_on("status", "=", "PAID")), SOLD_ROWS) == [(70.0,)]
    assert run(sold, _sold(_on("status", "!=", "PAID")), SOLD_ROWS) == [(300.0,)]


@pytest.mark.parametrize(
    "op, code",
    [
        ("=", "filter.empty_list"),
        ("!=", "filter.empty_list"),
        ("in", "filter.empty_list"),
        ("not in", "filter.empty_list"),
        # A pattern is one value: told so, which says how to ask it.
        ("like", "filter.one_value"),
        ("not like", "filter.one_value"),
    ],
)
def test_a_condition_on_no_values_is_refused_not_run(op, code):
    with pytest.raises(PlanRefusal) as refused:
        compiled(snapshot([SOLD]), _sold(_on("country_cd", op, [])))
    assert refused.value.code == code


# The time since a player's purchase before, counted over the rows the table's rule and
# the question keep: a QA row is no purchase before.
PAID = table(
    "g.paid",
    [
        column("paid_on", "date", "time"),
        column("player_id", "string", "identifier"),
        column("status", "string", "code", excludes_rows_when="TEST"),
        column("platform", "string", "code"),
        column("amt", "double", "measure"),
    ],
)
PAID_ROWS = {
    "g.paid": [
        (date(2026, 7, 1), "u1", "PAID", "ios", 10.0),
        (date(2026, 7, 5), "u1", "TEST", "ios", 0.0),
        (date(2026, 7, 8), "u1", "PAID", "aos", 10.0),
        (date(2026, 7, 11), "u1", "PAID", "ios", 10.0),
    ]
}


def _gap(filters=(), own=()):
    from core.query.spec import Gap

    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.paid",
                aggregation="max",
                label="결제 간격(일)",
                gap=Gap(by="paid_on", per="player_id"),
                filters=list(own),
            )
        ],
        filters=list(filters),
        period=JULY,
    )


IOS = Condition(table="g.paid", column="platform", op="=", value="ios")


@pytest.mark.parametrize(
    "spec, days",
    [
        (_gap(), 7),  # 7/1 -> 7/8 -> 7/11, the TEST row on 7/5 not one of them
        (_gap(filters=[IOS]), 10),  # the iOS purchases: 7/1 -> 7/11
        (_gap(own=[IOS]), 10),  # the measure's own condition, the same rows
    ],
)
def test_the_time_since_the_row_before_is_over_the_rows_the_rules_and_conditions_keep(spec, days):
    assert run(snapshot([PAID]), spec, PAID_ROWS) == [(days,)]


# A window from each player's earliest signup: a QA signup the rule excludes is no signup.
SIGNUPS = table(
    "g.signups",
    [
        column("signed_on", "date", "time"),
        column("player_id", "string", "identifier"),
        column("channel", "string", "code", excludes_rows_when="QA"),
    ],
)


def test_a_date_picked_among_a_subject_s_rows_is_picked_among_the_rows_its_rules_keep():
    from core.query.spec import Window

    rows = {
        "g.accounts": [("u1",)],
        "g.signups": [(date(2026, 6, 1), "u1", "QA"), (date(2026, 7, 1), "u1", "ads")],
        "g.purchases": [(date(2026, 7, 3), "u1", 10.0), (date(2026, 7, 20), "u1", 5.0)],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="g.purchases", column="amt", aggregation="sum", label="매출")],
        windows=[
            Window(
                column=ColumnRef(table="g.purchases", column="paid_on"),
                anchor=ColumnRef(table="g.signups", column="signed_on"),
                anchor_pick="earliest",
                end_days=7,
            )
        ],
        period=JULY,
    )
    signed = snapshot(
        [ACCOUNTS, SIGNUPS, PURCHASES],
        [
            join("g.signups", "g.accounts", ("player_id", "player_id")),
            join("g.purchases", "g.accounts", ("player_id", "player_id")),
        ],
    )
    # Within 7 days of the 7/1 signup: the 7/3 purchase; the QA signup on 6/1 is none.
    assert run(signed, spec, rows) == [(10.0,)]


# Funnels whose steps repeat, and steps written as days after steps written as times.
EVENTS = table(
    "f.events",
    [
        column("at", "timestamp", "time"),
        column("user_id", "string", "identifier"),
        column("name", "string", "code"),
    ],
)


def _steps(*names):
    from core.query.spec import Funnel, Step

    return QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="f.events",
            subject="user_id",
            time="at",
            steps=[
                Step(label=n, filters=[Condition(table="f.events", column="name", op="=", value=n)])
                for n in names
            ],
        ),
    )


def _at(hour, user, name):
    return (datetime(2026, 7, 1, hour), user, name)


@pytest.mark.parametrize(
    "rows, reached",
    [
        # u4's one view is at the moment of its signup: it cannot be its first view and
        # its view after the signup too.
        (
            [
                _at(9, "u1", "view"),
                _at(10, "u1", "signup"),
                _at(11, "u1", "view"),
                _at(9, "u2", "view"),
                _at(10, "u2", "signup"),
                _at(10, "u3", "signup"),
                _at(11, "u3", "view"),
                _at(10, "u4", "view"),
                _at(10, "u4", "signup"),
            ],
            [4, 3, 1],
        ),
        # Another view at the signup's moment is another row: reached.
        ([_at(9, "u1", "view"), _at(10, "u1", "view"), _at(10, "u1", "signup")], [1, 1, 1]),
    ],
)
def test_a_funnel_step_repeating_an_earlier_one_is_never_the_row_that_step_was(rows, reached):
    got = run(snapshot([EVENTS]), _steps("view", "signup", "view"), {"f.events": rows})
    assert [row[2] for row in got] == reached


def test_a_row_of_no_time_takes_no_step_whether_or_not_a_period_is_asked():
    rows = [
        (None, "u1", "view"),
        (None, "u2", "view"),
        _at(9, "u2", "view"),
        _at(10, "u2", "signup"),
        _at(9, "u3", "view"),
        (None, "u3", "signup"),
    ]
    asked = _steps("view", "signup")
    for spec in (asked, asked.model_copy(update={"period": JULY})):
        got = run(snapshot([EVENTS]), spec, {"f.events": rows})
        assert [row[2:] for row in got] == [(2, 1.0), (1, 0.5)]


# Steps whose conditions differ yet may hold for one row: a row one step took is no
# other step's, however the conditions are written.
SEEN = table(
    "f.seen",
    [
        column("at", "timestamp", "time"),
        column("user_id", "string", "identifier"),
        column("name", "string", "code"),
        column("platform", "string", "code"),
    ],
)


def _seen(hour, user, name, platform=None):
    return (datetime(2026, 7, 1, hour), user, name, platform)


SEEN_ROWS = {
    "f.seen": [
        _seen(9, "u1", "view"),
        _seen(10, "u1", "signup"),
        _seen(11, "u1", "view", "ios"),
        _seen(9, "u2", "view"),
        _seen(10, "u2", "signup"),
        _seen(11, "u2", "view", "web"),
        # u3's one view is at its signup's moment.
        _seen(10, "u3", "view"),
        _seen(10, "u3", "signup"),
        _seen(9, "u4", "view"),
        _seen(10, "u4", "signup"),
        _seen(10, "u4", "view"),
        _seen(10, "u5", "signup"),
        _seen(9, "u6", "view", "web"),
        _seen(10, "u6", "signup"),
        _seen(11, "u6", "view"),
    ]
}


def _funnel(table_id, *steps):
    from core.query.spec import Funnel, Step

    return QuerySpec(
        answerable=True,
        funnel=Funnel(
            table=table_id,
            subject="user_id",
            time="at",
            steps=[Step(label=f"s{i}", filters=list(c)) for i, c in enumerate(steps)],
        ),
    )


def _is(column_, op, value):
    return Condition(table="f.seen", column=column_, op=op, value=value)


VIEW = _is("name", "=", "view")
SIGNUP = _is("name", "=", "signup")
NOT_WEB = _is("platform", "!=", "web")


@pytest.mark.parametrize(
    "steps, reached",
    [
        # Any view after a first view not on the web: u3's one view was its first.
        (([VIEW, NOT_WEB], [SIGNUP], [VIEW]), [5, 4, 3]),
        # A view not on the web after any first view: u3's again, and u2's is on the web.
        (([VIEW], [SIGNUP], [VIEW, NOT_WEB]), [5, 5, 3]),
        # The same views written as a list, and as what they are not.
        (([VIEW], [SIGNUP], [_is("name", "in", ["view"])]), [5, 5, 4]),
        (([VIEW], [SIGNUP], [_is("name", "!=", "signup")]), [5, 5, 4]),
        (([VIEW], [SIGNUP], [VIEW]), [5, 5, 4]),
    ],
)
def test_a_row_one_step_took_is_no_later_step_s_however_its_conditions_are_written(steps, reached):
    got = run(snapshot([SEEN]), _funnel("f.seen", *steps), SEEN_ROWS)
    assert [row[2] for row in got] == reached


def test_a_step_of_any_row_and_a_later_one_of_some_rows_take_two_rows():
    rows = {
        "f.seen": [
            # u1's first row is its purchase: no purchase after a first row.
            _seen(9, "u1", "buy"),
            _seen(9, "u2", "view"),
            _seen(10, "u2", "buy"),
            _seen(9, "u3", "buy"),
            _seen(11, "u3", "buy"),
        ]
    }
    got = run(snapshot([SEEN]), _funnel("f.seen", [], [_is("name", "=", "buy")]), rows)
    assert [row[2] for row in got] == [3, 2]


@pytest.mark.parametrize("keyed", [False, True])
def test_two_rows_of_one_moment_are_two_rows_whether_or_not_a_key_tells_them_apart(keyed):
    seen = SEEN.model_copy(
        update={
            "columns": [*SEEN.columns, column("event_id", "string", "identifier")],
            "key_columns": ["event_id"] if keyed else [],
            "key_verified": keyed,
        }
    )
    rows = {"f.seen": [(*_seen(9, "u1", "view"), "e1"), (*_seen(9, "u1", "view"), "e2")]}
    # Three steps both rows hold for, none the same as another: the third finds no row
    # the first two did not take.
    steps = ([VIEW], [NOT_WEB], [_is("name", "!=", "signup")])
    got = run(snapshot([seen]), _funnel("f.seen", *steps), rows)
    assert [row[2] for row in got] == [1, 1, 0]


# A step whose conditions are an earlier step's, however written, is that step again: a
# row after it, not another row of its moment (an order's items are rows of one moment,
# and one order is one purchase).
BUY = _is("name", "=", "buy")


@pytest.mark.parametrize(
    "steps",
    [
        ([BUY], [BUY]),
        ([BUY], [_is("name", "in", ["buy"])]),
        ([_is("name", "in", ["buy"])], [_is("name", "=", ["buy"])]),
        ([BUY, NOT_WEB], [NOT_WEB, BUY, BUY]),
        ([_is("name", "in", ["gift", "buy"])], [_is("name", "=", ["buy", "gift", "buy"])]),
        (
            [BUY, _is("platform", "!=", ["web", "ios"])],
            [BUY, _is("platform", "not in", ["ios", "web"])],
        ),
    ],
)
def test_a_step_again_is_a_row_strictly_after_it_not_another_row_of_its_moment(steps):
    rows = {
        "f.seen": [
            # u1's one order is three item rows at one moment: one purchase, no repeat.
            _seen(10, "u1", "buy"),
            _seen(10, "u1", "buy"),
            _seen(10, "u1", "buy"),
            # u2's first order is three rows too, and it buys again later.
            _seen(10, "u2", "buy"),
            _seen(10, "u2", "buy"),
            _seen(10, "u2", "buy"),
            _seen(12, "u2", "buy"),
        ]
    }
    got = run(snapshot([SEEN]), _funnel("f.seen", *steps), rows)
    assert [(row[2], row[3]) for row in got] == [(2, 1.0), (1, 0.5)]


def test_two_purchases_of_one_moment_are_not_a_purchase_and_one_again():
    rows = [
        _at(10, "u1", "purchase"),
        _at(10, "u1", "purchase"),
        _at(10, "u2", "purchase"),
        _at(11, "u2", "purchase"),
    ]
    got = run(snapshot([EVENTS]), _steps("purchase", "purchase"), {"f.events": rows})
    assert [row[2] for row in got] == [2, 1]


def test_a_step_again_after_another_step_is_after_the_first_time_too():
    rows = {
        "f.seen": [
            # u1 views twice at 9 and signs up at 9: its second view is not a view again.
            _seen(9, "u1", "view"),
            _seen(9, "u1", "view"),
            _seen(9, "u1", "signup"),
            _seen(9, "u2", "view"),
            _seen(9, "u2", "signup"),
            _seen(10, "u2", "view"),
        ]
    }
    again = _funnel("f.seen", [VIEW], [SIGNUP], [_is("name", "in", ["view"])])
    assert [row[2] for row in run(snapshot([SEEN]), again, rows)] == [2, 2, 1]
    # A different step at the moment is still reached: any row but the signup.
    other = _funnel("f.seen", [VIEW], [SIGNUP], [_is("name", "!=", "signup")])
    assert [row[2] for row in run(snapshot([SEEN]), other, rows)] == [2, 2, 2]


def test_a_step_written_as_a_day_is_reached_on_the_day_of_the_step_before_and_says_so():
    from core.query.spec import Funnel, Step

    accounts = table(
        "f.accounts",
        [column("signed_at", "timestamp", "time"), column("user_id", "string", "identifier")],
    )
    bought = table(
        "f.bought",
        [column("paid_on", "date", "time"), column("user_id", "string", "identifier")],
    )
    visits = table(
        "f.visits",
        [column("at", "timestamp", "time"), column("user_id", "string", "identifier")],
    )
    spec = QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="f.accounts",
            subject="user_id",
            time="signed_at",
            steps=[
                Step(label="가입"),
                Step(label="구매", table="f.bought", time="paid_on"),
                Step(label="방문", table="f.visits", time="at"),
            ],
        ),
    )
    rows = {
        "f.accounts": [(datetime(2026, 7, 1, 10), "u1"), (datetime(2026, 7, 1, 10), "u2")],
        "f.bought": [(date(2026, 7, 1), "u1"), (date(2026, 7, 1), "u2")],
        # u1 visits after its signup; u2 only earlier that day, before it signed up.
        "f.visits": [(datetime(2026, 7, 1, 12), "u1"), (datetime(2026, 7, 1, 8), "u2")],
    }
    shop = snapshot([accounts, bought, visits])
    assert [row[2] for row in run(shop, spec, rows)] == [2, 2, 1]
    assert any("구매" in n.text and "같은 날" in n.text for n in compiled(shop, spec).notes)


# A sign-up at a time, then purchases and logins of a day only.
SIGNED = table(
    "f.signed",
    [column("signed_at", "timestamp", "time"), column("user_id", "string", "identifier")],
)
PAID_ON = table(
    "f.paid_on",
    [column("paid_on", "date", "time"), column("user_id", "string", "identifier")],
)
LOGGED_ON = table(
    "f.logged_on",
    [column("login_on", "date", "time"), column("user_id", "string", "identifier")],
)
DAYS = snapshot([SIGNED, PAID_ON, LOGGED_ON])


def _days(*steps):
    from core.query.spec import Funnel, Step

    return QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="f.signed",
            subject="user_id",
            time="signed_at",
            steps=[
                Step(label="가입"),
                *(Step(label=f"s{i}", table=t, time=c) for i, (t, c) in enumerate(steps)),
            ],
        ),
    )


def test_a_day_step_after_a_day_step_is_reached_on_the_day_of_the_one_before():
    rows = {
        "f.signed": [
            (datetime(2026, 7, 1, 10), "u1"),
            (datetime(2026, 7, 1, 10), "u2"),
            (datetime(2026, 7, 1, 10), "u3"),
        ],
        # u3 bought the day before it signed up: not after it.
        "f.paid_on": [
            (date(2026, 7, 1), "u1"),
            (date(2026, 7, 1), "u2"),
            (date(2026, 6, 30), "u3"),
        ],
        # u1 logs in on the day it bought; u2 only the day before.
        "f.logged_on": [
            (date(2026, 7, 1), "u1"),
            (date(2026, 6, 30), "u2"),
            (date(2026, 7, 1), "u3"),
        ],
    }
    spec = _days(("f.paid_on", "paid_on"), ("f.logged_on", "login_on"))
    assert [row[2] for row in run(DAYS, spec, rows)] == [3, 2, 1]
    said = [n.params["step"] for n in compiled(DAYS, spec).notes if n.code == "funnel.same_day"]
    assert said == ["s0", "s1"]


def test_a_day_step_again_is_a_later_day():
    rows = {
        "f.signed": [(datetime(2026, 7, 1, 10), "u1"), (datetime(2026, 7, 1, 10), "u2")],
        # u1's two purchases are of one day: one purchase. u2 buys again the next day.
        "f.paid_on": [
            (date(2026, 7, 1), "u1"),
            (date(2026, 7, 1), "u1"),
            (date(2026, 7, 1), "u2"),
            (date(2026, 7, 2), "u2"),
        ],
        "f.logged_on": [],
    }
    again = _days(("f.paid_on", "paid_on"), ("f.paid_on", "paid_on"))
    assert [row[2] for row in run(DAYS, again, rows)] == [2, 2, 1]
