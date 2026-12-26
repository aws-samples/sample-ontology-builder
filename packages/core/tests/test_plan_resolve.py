"""resolve: a spec's names, dates and joins bound to the knowledge, or a coded refusal
(query-compiler.md)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import JoinKnowledge, MetricKnowledge
from core.query.plan.bound import OwnRule, ParentRule, TimedMeasure, TimelessMeasure
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.resolve import resolve
from core.query.plan.resolve_fields import set_fields
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    During,
    Measure,
    Period,
    PlanSpec,
    QuerySpec,
    RelativePeriod,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

T = date(2026, 9, 27)
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

ORDERS = table(
    "dw.orders",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("ordered_on", "date", "time"),
        column("shipped_on", "date", "time"),
        column("user_id", "string", "identifier"),
        column("status", "string", "code", excludes_rows_when="CANCEL"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "20260729"},
)
USERS = table(
    "dw.users",
    [
        column("user_id", "string", "identifier"),
        column("guild_id", "string", "identifier"),
        column("signup_on", "date", "time"),
    ],
    role="dimension",
    key_columns=["user_id"],
    key_verified=True,
)
GUILDS = table(
    "dw.guilds",
    [
        column("guild_id", "string", "identifier"),
        column("banned_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["guild_id"],
    key_verified=True,
)
LOGS = table(
    "dw.logs",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("event_dt", "string", "time"),
        column("user_id", "string", "identifier"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
DAILY = table(
    "dw.daily",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("user_id", "string", "identifier"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    key_columns=["base_dt", "user_id"],
    key_verified=True,
)
ORDERED = MetricKnowledge(
    id="dw.orders.ordered",
    name="ordered",
    label="주문액",
    table="dw.orders",
    aggregation="sum",
    target_column="amt",
    time_column="ordered_on",
)
SHOP = snapshot(
    [ORDERS, USERS, GUILDS, LOGS, DAILY],
    [
        join("dw.orders", "dw.users", ("user_id", "user_id")),
        join("dw.users", "dw.guilds", ("guild_id", "guild_id")),
        join("dw.logs", "dw.users", ("user_id", "user_id")),
        join("dw.daily", "dw.users", ("user_id", "user_id")),
    ],
    [ORDERED],
)


def bound(spec, knowledge=SHOP, **options):
    return resolve(knowledge, spec, today=T, **options)


def amount(**extra):
    return Measure(table="dw.orders", aggregation="sum", column="amt", label="금액", **extra)


def refused(code, spec, knowledge=SHOP, kind=ResolveError, **options):
    with pytest.raises(kind) as error:
        bound(spec, knowledge, **options)
    assert error.value.code == code, error.value
    return error.value


def test_a_metric_is_counted_by_its_own_date_whatever_else_the_spec_names():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.orders.ordered", label="주문액")],
        dimensions=[
            Dimension(table="dw.orders", column="shipped_on", label="월", time_grain="month")
        ],
        period=JULY,
    )
    [m] = bound(spec).measures
    assert isinstance(m, TimedMeasure) and m.time.name == "ordered_on"
    assert m.own_date is not None and m.own_date.name == "ordered_on"


def test_an_ad_hoc_figure_takes_the_named_date_then_its_trend_s_then_asks_which():
    named = QuerySpec(
        answerable=True,
        measures=[amount()],
        period=JULY.model_copy(
            update={"column": ColumnRef(table="dw.orders", column="shipped_on")}
        ),
    )
    assert bound(named).measures[0].time.name == "shipped_on"
    trend = QuerySpec(
        answerable=True,
        measures=[amount()],
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="월", time_grain="month")
        ],
        period=JULY,
    )
    assert bound(trend).measures[0].time.name == "ordered_on"
    asked = refused("time.ambiguous", QuerySpec(answerable=True, measures=[amount()], period=JULY))
    assert "ordered_on" in asked.text and "shipped_on" in asked.text
    # Bucketed by both dates, a figure of no date of its own is asked which, both named.
    both = trend.model_copy(
        update={
            "dimensions": [
                *trend.dimensions,
                Dimension(
                    table="dw.orders", column="shipped_on", label="출고월", time_grain="month"
                ),
            ]
        }
    )
    asked = refused("time.ambiguous", both)
    assert "ordered_on" in asked.text and "shipped_on" in asked.text


def test_the_rows_of_two_dates_are_asked_which_the_days_are_of():
    """No figure: the users who ordered in July."""
    who = Dimension(table="dw.orders", column="user_id", label="유저")
    asked = refused("time.ambiguous", QuerySpec(answerable=True, dimensions=[who], period=JULY))
    assert asked.params["table"] == asked.params["table_label"] == "dw.orders"
    assert "ordered_on" in asked.text and "shipped_on" in asked.text


def test_every_bucket_of_a_trend_reads_a_metric_by_its_own_date_beside_another_table_s():
    """The year and the month of one day: of the metric's own, not a year of the one and a month
    of the other."""
    trend = [
        Dimension(table="dw.orders", column="shipped_on", label=grain, time_grain=grain)
        for grain in ("year", "month")
    ]
    logs = Measure(table="dw.logs", aggregation="count", label="접속")
    for figure, day in (
        (Measure(metric="dw.orders.ordered", label="주문액"), "ordered_on"),
        (amount(), "shipped_on"),
    ):
        spec = QuerySpec(answerable=True, measures=[figure, logs], dimensions=trend)
        read = [[d.column.name for d in part.dimensions] for part in bound(spec).parts]
        assert read == [[day] * 2, ["event_dt"] * 2]


def test_without_a_period_a_figure_of_two_dates_takes_none():
    [m] = bound(QuerySpec(answerable=True, measures=[amount()])).measures
    assert isinstance(m, TimelessMeasure)


def test_audit_clock_is_not_an_implicit_performance_date_but_can_be_named():
    modified = table(
        "dw.entries",
        [
            column("id", "bigint", "identifier"),
            column("last_update", "timestamp", "time", time_sense="record_keeping"),
        ],
        role="dimension",
    )
    metric = MetricKnowledge(
        id="dw.entries.count",
        name="count",
        label="entries",
        table=modified.id,
        aggregation="count",
        target_column=None,
        time_column="last_update",
    )
    known = snapshot([modified], metrics=[metric])
    spec = QuerySpec(
        answerable=True, measures=[Measure(metric=metric.id, label="entries")], period=JULY
    )
    refused("period.no_time", spec, known)
    no_period = spec.model_copy(update={"period": None})
    [untimed] = bound(no_period, known).measures
    assert isinstance(untimed, TimelessMeasure) and untimed.own_date is None
    named = spec.model_copy(
        update={
            "period": JULY.model_copy(
                update={"column": ColumnRef(table=modified.id, column="last_update")}
            )
        }
    )
    assert bound(named, known).measures[0].time.name == "last_update"
    grouped = spec.model_copy(
        update={
            "dimensions": [
                Dimension(
                    table=modified.id, column="last_update", label="modified day", time_grain="day"
                )
            ]
        }
    )
    assert bound(grouped, known).measures[0].time.name == "last_update"


def test_creation_dates_remain_available_when_audit_dates_are_also_present():
    created = table(
        "dw.entries",
        [
            column("id", "bigint", "identifier"),
            column("last_update", "timestamp", "time", time_sense="record_keeping"),
            column("create_date", "date", "time"),
        ],
        role="dimension",
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=created.id, aggregation="count", label="new entries")],
        period=JULY,
    )
    assert bound(spec, snapshot([created])).measures[0].time.name == "create_date"


def test_a_dated_partition_is_the_period_s_date_only_when_the_table_has_no_other():
    logs = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.logs", aggregation="count", label="로그")],
        period=JULY,
    )
    assert bound(logs).measures[0].time.name == "event_dt"
    daily = logs.model_copy(
        update={"measures": [Measure(table="dw.daily", aggregation="count", label="유저")]}
    )
    assert bound(daily).measures[0].time.name == "base_dt"
    no_date = snapshot([USERS.model_copy(update={"columns": USERS.columns[:2]})])
    users = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.users", aggregation="count", label="유저")],
        period=JULY,
    )
    refused("period.no_time", users, no_date)


def test_a_column_is_bound_with_its_form_and_whether_it_may_hold_no_value():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.logs", aggregation="count_distinct", column="user_id", label="유저")
        ],
        dimensions=[
            Dimension(table="dw.logs", column="base_dt", label="일", time_grain="day"),
            Dimension(table="dw.logs", column="event_dt", label="이벤트일", time_grain="day"),
            Dimension(table="dw.users", column="user_id", label="유저"),
        ],
    )
    key, event, user = (d.column for d in bound(spec).dimensions)
    assert (key.form, key.nullable, key.partition_key) == ("iso_date", False, True)
    assert (event.form, event.nullable) == ("iso_or_compact", True)
    assert (user.form, user.nullable) == (None, False)  # a verified key
    assert [j.parent.id for j in user.via] == ["dw.users"]
    orders = QuerySpec(
        answerable=True,
        measures=[amount()],
        dimensions=[Dimension(table="dw.orders", column="base_dt", label="일", time_grain="day")],
    )
    assert bound(orders).dimensions[0].column.form == "compact_date"


def _two_ways(first: float | None, second: float | None):
    """Orders reach the guilds through users, and through a guild column of their own
    kept in a copy of the users table: two chains of two joins each."""
    copy = USERS.model_copy(update={"id": "dw.users2", "name": "users2"})
    orders = ORDERS.model_copy(
        update={"columns": [*ORDERS.columns, column("buyer_id", "string", "identifier")]}
    )

    def measured(child, parent, pairs, coverage):
        return JoinKnowledge(
            id=f"{child}->{parent}",
            child_table=child,
            parent_table=parent,
            pairs=pairs,
            cardinality="N:1",
            inner_safe=True,
            coverage=coverage,
        )

    return snapshot(
        [orders, USERS, copy, GUILDS],
        [
            measured("dw.orders", "dw.users", [("user_id", "user_id")], first),
            measured("dw.orders", "dw.users2", [("buyer_id", "user_id")], second),
            measured("dw.users", "dw.guilds", [("guild_id", "guild_id")], 1.0),
            measured("dw.users2", "dw.guilds", [("guild_id", "guild_id")], 1.0),
        ],
    )


def test_different_join_paths_are_ambiguous_even_when_their_coverage_differs():
    spec = QuerySpec(
        answerable=True,
        measures=[amount()],
        dimensions=[Dimension(table="dw.guilds", column="guild_id", label="길드")],
    )
    for first, second in ((0.99, 0.6), (0.9, 0.9)):
        alike = refused("path.ambiguous", spec, _two_ways(first, second))
        assert "dw.users(" in alike.text and "dw.users2(" in alike.text


def test_rules_are_inherited_through_every_parent_even_beside_the_table_s_own():
    spec = QuerySpec(answerable=True, measures=[amount()])
    rules = dict(bound(spec).rules)["dw.orders"]
    own = [r for r in rules if isinstance(r, OwnRule)]
    [through_users] = [r for r in rules if isinstance(r, ParentRule)]
    assert [(r.column.name, r.value) for r in own] == [("status", "CANCEL")]
    # Users mark nothing themselves: their guild's rule, one join further, reaches orders.
    [through_guilds] = through_users.rules
    assert isinstance(through_guilds, ParentRule)
    assert [(r.column.name, r.value) for r in through_guilds.rules] == [("banned_yn", "Y")]


def test_a_relative_period_is_found_on_the_calendar_and_its_coverage_measured():
    spec = PlanSpec(
        answerable=True,
        measures=[Measure(metric="dw.orders.ordered", label="주문액")],
        period=RelativePeriod(relative="last_month"),
    )
    # August, whatever day the data reaches: it holds up to 07-29.
    period = bound(spec).period
    assert (period.start, period.end, period.asked) == (
        date(2026, 8, 1),
        date(2026, 8, 31),
        "last_month",
    )
    assert (period.clock, period.covered_until) == (T, date(2026, 7, 29))


def test_a_period_named_on_a_date_is_one_the_counted_rows_have_or_refer_to():
    """Their own that a figure counts by, or that of the row each belongs to (period.parent)."""
    on = lambda table_id, name: JULY.model_copy(  # noqa: E731
        update={"column": ColumnRef(table=table_id, column=name)}
    )
    metric = [Measure(metric="dw.orders.ordered", label="주문액")]
    unused = refused(
        "period.column_unused",
        QuerySpec(answerable=True, measures=metric, period=on("dw.orders", "shipped_on")),
    )
    assert "ordered_on" in unused.text
    joined = bound(
        QuerySpec(answerable=True, measures=[amount()], period=on("dw.users", "signup_on"))
    )
    assert joined.period.on_parent
    assert [j.parent.id for j in joined.period.column.via] == ["dw.users"]
    assert joined.measures[0].time == joined.period.column
    users = Measure(table="dw.users", aggregation="count", label="사용자 수")
    refused(
        "period.column_elsewhere",
        QuerySpec(answerable=True, measures=[users], period=on("dw.orders", "ordered_on")),
    )
    refused(
        "period.column_not_time",
        QuerySpec(answerable=True, measures=[amount()], period=on("dw.orders", "amt")),
    )


@pytest.mark.parametrize(
    "condition, code",
    [
        (Condition(table="dw.orders", column="status", op="in", value=[]), "filter.empty_list"),
        (Condition(table="dw.orders", column="amt", op=">", value=["1", "2"]), "filter.one_value"),
        (Condition(table="dw.orders", column="amt", op="between", value=["1"]), "filter.between"),
        (Condition(table="dw.orders", column="amt", op=">", value="many"), "filter.value_type"),
        (Condition(table="dw.orders", column="status", op="like", value=""), "filter.no_value"),
        (Condition(table="dw.orders", column="nothing", op="=", value="x"), "column.unknown"),
        (Condition(table="dw.nothing", column="x", op="=", value="x"), "table.unknown"),
    ],
)
def test_a_condition_the_knowledge_cannot_read_as_written_is_refused(condition, code):
    refused(code, QuerySpec(answerable=True, measures=[amount()], filters=[condition]))


def test_a_shape_the_plan_does_not_compute_yet_is_refused_naming_its_field():
    """The rows inside another table's periods are planned (definition table during);
    a figure of the periods themselves is not."""
    during = During(
        column=ColumnRef(table="dw.orders", column="ordered_on"),
        table="dw.users",
        start="signup_on",
        end="signup_on",
    )
    counted = QuerySpec(answerable=True, measures=[amount()], during=during)
    assert bound(counted).during is not None
    periods = QuerySpec(
        answerable=True,
        measures=[amount(), Measure(table="dw.users", aggregation="count", label="y")],
        during=during,
    )
    assert refused("plan.unplanned", periods, kind=Unsupported).params == {"field": "during"}


def test_figures_of_two_tables_are_bound_as_a_part_each_met_on_the_breakdown():
    by_guild = Dimension(table="dw.guilds", column="guild_id", label="길드")
    across = bound(
        QuerySpec(
            answerable=True,
            measures=[amount(), Measure(table="dw.logs", aggregation="count", label="로그")],
            dimensions=[by_guild],
            filters=[Condition(table="dw.users", column="guild_id", op="!=", value="g0")],
        )
    )
    assert [p.tables[0].id for p in across.parts] == ["dw.orders", "dw.logs"]
    # Each part reads the breakdown and the condition through its own joins, and keeps
    # the measures' places in the whole spec.
    orders, logs = across.parts
    assert [m.index for m in orders.measures] == [0] and [m.index for m in logs.measures] == [1]
    assert [j.child for j in logs.dimensions[0].column.via] == ["dw.logs", "dw.users"]
    assert logs.filters[0][0] == "filters[0]"
    assert [m.index for m in across.measures] == [0, 1]


def test_the_fields_a_spec_sets_are_its_leaves_other_than_the_answer_s_words():
    spec = QuerySpec(
        answerable=True,
        reason="가정",
        measures=[
            amount(filters=[Condition(table="dw.orders", column="status", op="=", value="OK")])
        ],
        period=JULY,
    )
    assert set_fields(spec) == {
        "measures[0].table",
        "measures[0].aggregation",
        "measures[0].column",
        "measures[0].label",
        "measures[0].filters[0].table",
        "measures[0].filters[0].column",
        "measures[0].filters[0].op",
        "measures[0].filters[0].value",
        "period.start",
        "period.end",
    }


# A daily snapshot with no parent, its own subject (D8 rows_in.own): keyed by its day and
# its member.
MEMBERS = table(
    "dw.members",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("member_id", "string", "identifier"),
        column("active", "bigint", "measure"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-31"},
    key_columns=["base_dt", "member_id"],
    key_verified=True,
)
MEMBERED = snapshot([MEMBERS])
JUNE = Period(start=date(2026, 6, 1), end=date(2026, 6, 30))


def _kept(knowledge=MEMBERED, **rows_in):
    """Of June's members, those with rows of their own table as `rows_in` reads them."""
    kept = RowsIn(table="dw.members", **rows_in)
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.members",
                aggregation="count_distinct",
                column="member_id",
                label="남은",
                rows_in=[kept],
            )
        ],
        period=JUNE,
    )


NEXT_MONTH = {"date": "base_dt", "of": ColumnRef(table="dw.members", column="base_dt")}


def test_its_own_rows_of_a_later_period_are_tied_by_its_key_less_its_day():
    [measure] = bound(_kept(**NEXT_MONTH, grain="month"), MEMBERED).measures
    [kept] = measure.rows_in
    assert kept.subject.id == kept.other.id == "dw.members"
    assert [c.name for c in kept.mine] == [c.name for c in kept.theirs] == ["member_id"]
    assert kept.later is not None and kept.span is None


UNKEYED = snapshot([MEMBERS.model_copy(update={"key_verified": False})])


def test_its_own_rows_of_a_table_of_no_key_are_tied_by_the_identifier_counted():
    """Definition table rows_in.own: with no verified key, the one identifier the figure counts."""
    [measure] = bound(_kept(UNKEYED, **NEXT_MONTH, grain="month"), UNKEYED).measures
    [kept] = measure.rows_in
    assert kept.subject.id == kept.other.id == "dw.members"
    assert [c.name for c in kept.mine] == [c.name for c in kept.theirs] == ["member_id"]


@pytest.mark.parametrize(
    "knowledge",
    [MEMBERED, UNKEYED],
    ids=["undated", "dated, its key unverified, no identifier counted"],
)
def test_its_own_rows_with_no_date_or_no_key_to_tie_by_are_refused_naming_the_table(knowledge):
    fields = {} if knowledge is MEMBERED else {**NEXT_MONTH, "grain": "month"}
    asked = _kept(knowledge, **fields)
    if knowledge is UNKEYED:
        # Its rows counted, not a member: no identifier names whose rows come back.
        [m] = asked.measures
        rows = m.model_copy(update={"aggregation": "count", "column": None})
        asked = asked.model_copy(update={"measures": [rows]})
    said = refused("rows_in.tie", asked, knowledge)
    assert said.params == {"table": "dw.members", "subject": "dw.members"}


@pytest.mark.parametrize(
    "fields",
    [{"date": "base_dt"}, {"start_days": 0, "end_days": 7}, {"start_days": 1}, {"end_days": 7}],
    ids=["a date, of nothing", "a range, no date", "a start alone", "an end alone"],
)
def test_rows_read_by_a_date_or_a_range_need_both_the_date_and_what_it_is_of(fields):
    """Any of them dates the rows (so they ask something), and each needs `date` and `of`."""
    said = refused("rows_in.of", _kept(**fields), MEMBERED)
    assert said.params == {"table": "dw.members", "table_label": "dw.members"}


@pytest.mark.parametrize(
    "start, end", [(3, None), (None, 3), (7, 7), (7, 3)], ids=["start", "end", "empty", "reversed"]
)
def test_a_range_of_days_has_both_ends_and_some_days_between(start, end):
    fields = {k: v for k, v in (("start_days", start), ("end_days", end)) if v is not None}
    said = refused("rows_in.range", _kept(**NEXT_MONTH, **fields), MEMBERED)
    assert said.params == {"start": start, "end": end}


def test_rows_elsewhere_are_kept_by_their_own_table_s_conditions_only():
    elsewhere = Condition(table="dw.users", column="guild_id", op="=", value="g1")
    spec = QuerySpec(
        answerable=True,
        measures=[amount()],
        rows_in=[RowsIn(table="dw.logs", filters=[elsewhere])],
    )
    said = refused("rows_in.filter_table", spec)
    assert said.params == {"table": "dw.users", "other": "dw.logs"}


def _two_subjects():
    """Plays and logins, each of a player and of a game: two subjects equally near."""
    keyed = {"role": "dimension", "key_verified": True}
    players = table("t.players", [column("player_id", "string", "identifier")], **keyed)
    players = players.model_copy(update={"key_columns": ["player_id"]})
    games = table("t.games", [column("game_id", "string", "identifier")], **keyed)
    games = games.model_copy(update={"key_columns": ["game_id"]})
    both = [column("player_id", "string", "identifier"), column("game_id", "string", "identifier")]
    return snapshot(
        [players, games, table("t.plays", both), table("t.logins", both)],
        [
            join("t.plays", "t.players", ("player_id", "player_id")),
            join("t.plays", "t.games", ("game_id", "game_id")),
            join("t.logins", "t.players", ("player_id", "player_id")),
            join("t.logins", "t.games", ("game_id", "game_id")),
        ],
    )


def test_rows_elsewhere_of_two_subjects_equally_near_name_both_and_one_named_is_taken():
    known = _two_subjects()
    rows = QuerySpec(
        answerable=True,
        measures=[Measure(table="t.plays", aggregation="count", label="n")],
        rows_in=[RowsIn(table="t.logins", within="ever")],
    )
    said = refused("rows_in.subject", rows, known)
    assert said.params == {"table": "t.logins", "candidates": "t.games, t.players", "hint": ""}
    named = rows.model_copy(
        update={
            "measures": [
                Measure(
                    table="t.plays", aggregation="count_distinct", column="player_id", label="n"
                )
            ]
        }
    )
    [kept] = bound(named, known).rows_in
    assert kept.subject.id == "t.players"
    assert [c.name for c in kept.mine] == [c.name for c in kept.theirs] == ["player_id"]


def test_a_sentinel_newest_partition_covers_no_day_past_today():
    """A 9999-12-31 partition (a common sentinel) is not data through 9999: the coverage
    a period is said against stops at today."""
    sentinel = SHOP.model_copy(
        update={
            "tables": [
                t.model_copy(update={"latest_partition": {"base_dt": "99991231"}})
                if t.id == "dw.orders"
                else t
                for t in SHOP.tables
            ]
        }
    )
    spec = PlanSpec(
        answerable=True,
        measures=[Measure(metric="dw.orders.ordered", label="주문액")],
        period=RelativePeriod(relative="last_month"),
    )
    assert bound(spec, sentinel).period.covered_until == T
