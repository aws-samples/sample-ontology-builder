"""What the compiled SQL computes, run on rows: the SQL is written for Athena (Trino),
read into DuckDB by sqlglot and run over small tables whose answers are known.

The other query tests read the SQL; these read its results, where fan-out, NULL groups,
time buckets and the meeting of two tables' figures show.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

import duckdb
import pytest
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    SharedAxis,
    TableKnowledge,
)
from core.query.plan import PlanCompiled, PlanRefusal, answer_rows, compile_plan
from core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    During,
    Measure,
    Period,
    QuerySpec,
)


def every_bucket(d: Dimension) -> Dimension:
    """A time dimension asked to fill: every bucket of the calendar a row, one of no rows
    too. The tests of the calendar's own rules ask it; unasked, a bucket is a row only
    where its group has rows (empty.zero, 2026-12-08 user ruling)."""
    return d.model_copy(update={"fill": True})


_TYPES = {"string": "VARCHAR", "double": "DOUBLE", "bigint": "BIGINT", "date": "DATE"}


# The day the plan compiler takes as today: past every row here, so "the newest
# partition" and "so far" are the data's, not the calendar's.
TODAY = date(2026, 9, 27)


def compiled(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> PlanCompiled:
    """The spec compiled as the answer path compiles it (PlanRefusal: refused)."""
    return compile_plan(snapshot, spec, today_is=TODAY, question=question)


def run(snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: dict[str, list[tuple]]) -> list:
    """The spec's answer over `rows` (table id -> rows in column order), as DuckDB gives it."""
    plan = compiled(snapshot, spec)
    own, _ = answer_rows(plan, [list(r) for r in _ran(loaded(snapshot, rows), plan.sql)])
    return [tuple(_plain(v) for v in row) for row in own]


def on_duck(snapshot: KnowledgeSnapshot, rows: dict[str, list[tuple]]):
    """`run_sql` for an answer: its SQL run over `rows` in DuckDB, values as text."""
    db = loaded(snapshot, rows)

    def run_sql(_table: str, sql: str, *_checked: str) -> QueryResult:
        found = _ran(db, sql)
        texts = [[None if v is None else str(_plain(v)) for v in row] for row in found]
        return QueryResult(columns=[], rows=texts, scanned_bytes=0)

    return run_sql


def _ran(db, sql: str) -> list:
    # As Trino runs it (trino_duckdb.py, held to Athena by test_trino_conformance.py).
    return db.sql(to_duckdb(sql)).fetchall()


def loaded(snapshot: KnowledgeSnapshot, rows: dict[str, list[tuple]]):
    db = duckdb.connect()
    db.execute("SET TimeZone = 'UTC'")  # Athena's session, not this machine's
    for table in snapshot.tables:
        db.execute(f'CREATE SCHEMA IF NOT EXISTS "{table.database}"')
        columns = ", ".join(
            f'"{c.name}" {_TYPES.get(c.type, c.type.upper())}' for c in table.columns
        )
        db.execute(f'CREATE TABLE "{table.database}"."{table.name}" ({columns})')
        for row in rows.get(table.id, []):
            marks = ", ".join("?" for _ in row)
            db.execute(f'INSERT INTO "{table.database}"."{table.name}" VALUES ({marks})', row)
    return db


def _plain(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        return value.date()
    if isinstance(value, float):
        return round(value, 6)
    return value


def column(name, type_, role, **extra):
    return ColumnKnowledge(name=name, type=type_, role=role, **extra)


def table(id_, columns, role="event", **extra):
    database, name = id_.split(".")
    return TableKnowledge(
        id=id_, source_id="s", database=database, name=name, role=role, columns=columns, **extra
    )


def join(child, parent, *pairs):
    return JoinKnowledge(
        id=f"{child}->{parent}",
        child_table=child,
        parent_table=parent,
        pairs=list(pairs),
        cardinality="N:1",
        inner_safe=True,
    )


def snapshot(tables, joins=(), metrics=(), **extra):
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=list(tables),
        joins=list(joins),
        code_domains=[],
        concepts=[],
        metrics=list(metrics),
        **extra,
    )


# Sales by day, each tied to its country: the newest partition is 2026-07-29.
SALES = table(
    "dw.sales",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("country_cd", "string", "code"),
        column("guid", "string", "identifier"),
        column("expt_yn", "string", "code"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
COUNTRY = table(
    "meta.country",
    [
        column("country_cd", "string", "identifier"),
        column("continent_nm", "string", "attribute"),
    ],
    role="dimension",
)
REVENUE = MetricKnowledge(
    id="dw.sales.revenue",
    name="revenue",
    label="매출",
    table="dw.sales",
    aggregation="sum",
    target_column="amt",
    time_column="base_dt",
    filters=[Filter(column="expt_yn", op="=", value="N")],
)
PAYERS = MetricKnowledge(
    id="dw.sales.payers",
    name="payers",
    label="결제자",
    table="dw.sales",
    aggregation="count_distinct",
    target_column="guid",
    time_column="base_dt",
)
SHOP = snapshot(
    [SALES, COUNTRY],
    [join("dw.sales", "meta.country", ("country_cd", "country_cd"))],
    [REVENUE, PAYERS],
)
SHOP_ROWS = {
    "dw.sales": [
        ("2026-07-29", "KR", "u1", "N", 10.0),
        ("2026-07-29", "KR", "u1", "N", 4.0),
        ("2026-07-29", "KR", "u2", "Y", 100.0),  # an excluded row: not revenue
        ("2026-07-29", "JP", "u3", "N", 7.0),
        ("2026-07-29", "US", "u4", "N", 3.0),
        ("2026-07-29", None, "u5", "N", 2.0),  # no country: its own group
        ("2026-07-28", "KR", "u1", "N", 50.0),  # an older partition: not the newest
    ],
    "meta.country": [("KR", "아시아"), ("JP", "아시아"), ("US", "북미")],
}


def test_a_breakdown_through_a_parent_counts_each_row_once():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[Dimension(table="meta.country", column="continent_nm", label="대륙")],
    )
    # The newest partition only, the excluded row out, the row with no country kept apart.
    assert run(SHOP, spec, SHOP_ROWS) == [("아시아", 21.0), ("북미", 3.0), (None, 2.0)]


def test_distinct_subjects_and_shares_add_up():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="dw.sales.payers", label="결제자"),
            Measure(metric="dw.sales.revenue", label="매출"),
            Measure(label="비중", derive=Derived(op="share", of=1)),
        ],
        dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
    )
    found = {row[0]: row[1:] for row in run(SHOP, spec, SHOP_ROWS)}
    # u1 paid twice in KR and counts once; u2's excluded row still makes u2 a payer (the
    # metric has no filter of its own).
    assert found["KR"][:2] == (2, 14.0)
    assert sum(share for _, _, share in found.values()) == pytest.approx(1.0)


def test_a_period_reads_the_partitions_it_names():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        period=Period(start=date(2026, 7, 28), end=date(2026, 7, 29)),
    )
    assert run(SHOP, spec, SHOP_ROWS) == [(76.0,)]


# Two tables whose times are written differently: a DATE and a TIMESTAMP.
PURCHASES = table(
    "g.purchases",
    [
        column("channel", "string", "dimension"),
        column("paid_on", "date", "time"),
        column("amount", "double", "measure"),
    ],
)
CAMPAIGNS = table(
    "g.campaigns",
    [
        column("channel", "string", "dimension"),
        column("started_at", "timestamp", "time"),
        column("spend", "double", "measure"),
    ],
)
MARKET = snapshot(
    [PURCHASES, CAMPAIGNS],
    metrics=[
        MetricKnowledge(
            id="g.purchases.revenue",
            name="revenue",
            label="매출",
            table="g.purchases",
            aggregation="sum",
            target_column="amount",
            time_column="paid_on",
        ),
        MetricKnowledge(
            id="g.campaigns.spend",
            name="spend",
            label="광고비",
            table="g.campaigns",
            aggregation="sum",
            target_column="spend",
            time_column="started_at",
        ),
    ],
    shared_axes=[
        SharedAxis(
            id="axis",
            table="g.campaigns",
            column="channel",
            other_table="g.purchases",
            other_column="channel",
            shared=2,
            overlap=1.0,
        )
    ],
)
MARKET_ROWS = {
    "g.purchases": [
        ("ads", date(2026, 7, 3), 30.0),
        ("ads", date(2026, 7, 20), 10.0),
        ("ads", date(2026, 8, 2), 5.0),
    ],
    "g.campaigns": [
        ("ads", datetime(2026, 7, 1, 9, 30), 20.0),
        ("ads", datetime(2026, 8, 1, 0, 0), 10.0),
    ],
}


def test_figures_of_two_tables_meet_on_the_same_month_whatever_their_times_are_written_as():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="g.purchases.revenue", label="매출", divide_by="g.campaigns.spend"),
        ],
        dimensions=[
            Dimension(table="g.purchases", column="paid_on", label="월", time_grain="month")
        ],
    )
    # Trino truncates a DATE to a DATE and a TIMESTAMP to a TIMESTAMP, whose text differ
    # ("2026-07-01" and "2026-07-01 00:00:00.000"); DuckDB truncates both to a TIMESTAMP,
    # so the SQL is read for that and the rows for the figures.
    sql = compiled(MARKET, spec).sql
    assert '"started_at" as date))' in sql.lower() and "date_trunc('month', cast(" in sql.lower()
    found = [(str(month)[:10], ratio) for month, ratio in run(MARKET, spec, MARKET_ROWS)]
    assert found == [("2026-07-01", 2.0), ("2026-08-01", 0.5)]


def test_a_condition_on_one_side_of_a_shared_axis_keeps_both_tables_and_says_what_it_read():
    """The channel of the campaigns alone is asked for: the purchases are kept by their own."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="g.purchases.revenue", label="매출"),
            Measure(metric="g.campaigns.spend", label="광고비"),
        ],
        filters=[Condition(table="g.campaigns", column="channel", op="=", value="ads")],
    )
    rows = {
        "g.purchases": [*MARKET_ROWS["g.purchases"], ("search", date(2026, 7, 5), 100.0)],
        "g.campaigns": [*MARKET_ROWS["g.campaigns"], ("search", datetime(2026, 7, 5), 50.0)],
    }
    assert run(MARKET, spec, rows) == [(45.0, 30.0)]
    [said] = [n for n in compiled(MARKET, spec).notes if n.code == "across.axis"]
    assert said.params == {"a": "campaigns.channel", "b": "purchases.channel", "n": 2}


def test_a_time_bucket_is_a_day_whatever_the_column_is_written_as():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="g.campaigns.spend", label="광고비")],
        dimensions=[
            Dimension(
                table="g.campaigns", column="started_at", label="일", time_grain="day", fill=True
            )
        ],
    )
    # Asked to fill, every day of the calendar is a row (§2.3): with no period and no first day
    # measured, from its rows' first day to their last, an empty one 0.
    july = [(date(2026, 7, d), 0.0) for d in range(2, 32)]
    assert run(MARKET, spec, MARKET_ROWS) == [
        (date(2026, 7, 1), 20.0),
        *july,
        (date(2026, 8, 1), 10.0),
    ]


# Sales during events of their game; two events of one game overlap.
GAMES = table("e.games", [column("game_id", "bigint", "identifier")], "dimension")
GAME_SALES = table(
    "e.sales",
    [
        column("game_id", "bigint", "identifier"),
        column("paid_on", "date", "time"),
        column("amount", "double", "measure"),
    ],
)
EVENTS = table(
    "e.events",
    [
        column("game_id", "bigint", "identifier"),
        column("kind", "string", "dimension"),
        column("starts", "date", "time"),
        column("ends", "date", "time"),
    ],
)
FESTIVAL = snapshot(
    [GAMES, GAME_SALES, EVENTS],
    [
        join("e.sales", "e.games", ("game_id", "game_id")),
        join("e.events", "e.games", ("game_id", "game_id")),
    ],
)
FESTIVAL_ROWS = {
    "e.games": [(1,)],
    "e.sales": [
        (1, date(2026, 7, 5), 10.0),  # in both events
        (1, date(2026, 7, 15), 20.0),  # in the summer event only
        (1, date(2026, 8, 30), 40.0),  # in none
    ],
    "e.events": [
        (1, "summer", date(2026, 7, 1), date(2026, 7, 31)),
        (1, "weekend", date(2026, 7, 4), date(2026, 7, 6)),
    ],
}


def during(**extra):
    return QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="sum", table="e.sales", column="amount", label="매출")],
        during=During(
            column=ColumnRef(table="e.sales", column="paid_on"),
            table="e.events",
            start="starts",
            end="ends",
        ),
        **extra,
    )


def test_rows_during_periods_count_once_for_each_period_they_fall_in_by_that_period():
    by_kind = during(dimensions=[Dimension(table="e.events", column="kind", label="이벤트")])
    assert run(FESTIVAL, by_kind, FESTIVAL_ROWS) == [("summer", 30.0), ("weekend", 10.0)]


def test_rows_during_any_period_count_once_when_the_periods_are_not_the_breakdown():
    # Sales during events, not per event: the sale in two overlapping events is one sale.
    assert run(FESTIVAL, during(), FESTIVAL_ROWS) == [(30.0,)]


def test_a_condition_on_the_counted_table_keeps_to_its_rows():
    spec = during(
        filters=[Condition(table="e.sales", column="amount", op=">", value="15")],
    )
    assert run(FESTIVAL, spec, FESTIVAL_ROWS) == [(20.0,)]


# Players' actions, for funnels and per-group rankings.
ACTIONS = table(
    "f.actions",
    [
        column("player_id", "bigint", "identifier"),
        column("action", "string", "code"),
        column("done_on", "date", "time"),
        column("game", "string", "dimension"),
        column("item", "string", "dimension"),
        column("amount", "double", "measure"),
    ],
)
PLAY = snapshot([ACTIONS])
PLAY_ROWS = {
    "f.actions": [
        (1, "signup", date(2026, 7, 1), "a", "x", 0.0),
        (1, "login", date(2026, 7, 2), "a", "x", 0.0),
        (1, "pay", date(2026, 7, 3), "a", "sword", 9.0),
        (2, "signup", date(2026, 7, 1), "a", "x", 0.0),
        (2, "pay", date(2026, 7, 2), "a", "shield", 5.0),  # paid before logging in
        (2, "login", date(2026, 7, 4), "a", "x", 0.0),
        (3, "signup", date(2026, 7, 5), "b", "x", 0.0),
        (3, "pay", date(2026, 7, 6), "b", "bow", 7.0),
        (3, "pay", date(2026, 7, 6), "b", "arrow", 1.0),
    ]
}


def test_a_funnel_counts_a_step_only_after_the_one_before_it():
    from core.query.spec import Funnel, Step

    def step(label, action):
        return Step(
            label=label,
            filters=[Condition(table="f.actions", column="action", op="=", value=action)],
        )

    spec = QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="f.actions",
            subject="player_id",
            time="done_on",
            steps=[step("가입", "signup"), step("로그인", "login"), step("결제", "pay")],
        ),
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    # 3 signed up, 2 logged in after, and of those only player 1 paid after logging in.
    assert run(PLAY, spec, PLAY_ROWS) == [
        (1, "가입", 3, 1.0),
        (2, "로그인", 2, 0.666667),
        (3, "결제", 1, 0.333333),
    ]


def test_days_without_rows_are_zero_when_filled():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="sum", table="f.actions", column="amount", label="매출")],
        dimensions=[
            Dimension(table="f.actions", column="done_on", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 7)),
    )
    found = run(PLAY, spec, PLAY_ROWS)
    assert [row[0] for row in found] == [date(2026, 7, d) for d in range(1, 8)]
    assert [row[1] for row in found] == [0.0, 5.0, 9.0, 0.0, 0.0, 8.0, 0.0]


def test_the_first_n_of_each_group_are_ranked_within_it():
    from core.query.spec import TopPerGroup

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="sum", table="f.actions", column="amount", label="매출")],
        dimensions=[
            Dimension(table="f.actions", column="game", label="게임"),
            Dimension(table="f.actions", column="item", label="아이템"),
        ],
        filters=[Condition(table="f.actions", column="action", op="=", value="pay")],
        top_per_group=TopPerGroup(dimension=0, n=1),
    )
    assert sorted(run(PLAY, spec, PLAY_ROWS)) == [("a", "sword", 9.0), ("b", "bow", 7.0)]


def test_a_name_through_a_composite_key_never_splits_one_code_into_groups():
    sales = table(
        "m.sales",
        [
            column("market_cd", "string", "code"),
            column("game_id", "string", "code"),
            column("amt", "double", "measure"),
        ],
    )
    codes = table(
        "m.codes",
        [
            column("cd", "string", "identifier"),
            column("service", "string", "identifier"),
            column("name", "string", "attribute"),
        ],
        role="dictionary",
        names={"cd": "name"},
    )
    shop = snapshot(
        [sales, codes],
        [join("m.sales", "m.codes", ("market_cd", "cd"), ("game_id", "service"))],
    )
    rows = {
        "m.sales": [("PC", "a", 1.0), ("PC", "b", 2.0)],
        # Named for one game only: its name depends on the game as well as the code.
        "m.codes": [("PC", "a", "PC 마켓")],
    }
    by_market = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="sum", table="m.sales", column="amt", label="매출")],
        dimensions=[Dimension(table="m.sales", column="market_cd", label="마켓")],
    )
    assert run(shop, by_market, rows) == [("PC", 3.0)]
    # Grouped by the game too, the name is the pair's: shown beside it.
    both = by_market.model_copy(
        update={
            "dimensions": [
                *by_market.dimensions,
                Dimension(table="m.sales", column="game_id", label="게임"),
            ]
        }
    )
    assert set(run(shop, both, rows)) == {("PC", None, "b", 2.0), ("PC", "PC 마켓", "a", 1.0)}
    # Over an inner query of both, an outer breakdown by the code alone carries no name of
    # the pair's (it would split PC in two again).
    from core.query.spec import InnerQuery

    inner = InnerQuery(measures=by_market.measures, dimensions=both.dimensions)
    over = QuerySpec(
        answerable=True,
        over=inner,
        measures=[Measure(aggregation="sum", table="over", column="m0", label="합")],
        dimensions=[Dimension(table="over", column="d0", label="마켓")],
    )
    assert run(shop, over, rows) == [("PC", 3.0)]
    # A name of the code alone is carried: beside each outer group, the inner rows' name.
    alone = snapshot(
        [sales, codes.model_copy(update={"key_columns": ["cd"]})],
        [join("m.sales", "m.codes", ("market_cd", "cd"))],
    )
    assert run(alone, over, rows) == [("PC", "PC 마켓", 3.0)]


# Days of July's first week: revenue 1, 100, 2, 200.
DAYS = {
    "dw.sales": [
        ("2026-07-01", "KR", "u1", "N", 1.0),
        ("2026-07-02", "KR", "u1", "N", 100.0),
        ("2026-07-03", "KR", "u1", "N", 2.0),
        ("2026-07-04", "KR", "u1", "N", 200.0),
    ],
    "meta.country": [],
}
BY_DAY = Dimension(table="dw.sales", column="base_dt", label="일", time_grain="day")
JULY_FIRST_DAYS = Period(start=date(2026, 7, 1), end=date(2026, 7, 4))


@pytest.mark.parametrize(
    "extra",
    [
        [],
        # A figure made after aggregating goes through the query around it.
        [Measure(label="비중", derive=Derived(op="share", of=0))],
    ],
)
def test_the_top_days_are_the_highest_ones_shown_in_time_order(extra):
    from core.query.spec import Top

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출"), *extra],
        dimensions=[BY_DAY],
        period=JULY_FIRST_DAYS,
        top=Top(n=2),
    )
    found = run(SHOP, spec, DAYS)
    assert [(row[0], row[1]) for row in found] == [
        (date(2026, 7, 2), 100.0),
        (date(2026, 7, 4), 200.0),
    ]


def test_the_lowest_days_are_the_lowest_ones_and_offset_skips_by_rank():
    from core.query.spec import Top

    lowest = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[BY_DAY],
        period=JULY_FIRST_DAYS,
        top=Top(n=2, lowest=True),
    )
    assert [row[1] for row in run(SHOP, lowest, DAYS)] == [1.0, 2.0]
    second = lowest.model_copy(update={"top": Top(n=1), "offset": 1})
    assert [row[1] for row in run(SHOP, second, DAYS)] == [100.0]


def test_without_top_a_breakdown_reads_by_rank_and_a_series_by_time():
    by_country = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
    )
    assert [row[-1] for row in run(SHOP, by_country, SHOP_ROWS)] == [14.0, 7.0, 3.0, 2.0]
    series = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[BY_DAY],
        period=JULY_FIRST_DAYS,
    )
    assert [row[0] for row in run(SHOP, series, DAYS)] == [date(2026, 7, d) for d in range(1, 5)]


# Orders placed and shipped on different days: two figures, each counted by its own date.
ORDERS = table(
    "dw.orders",
    [
        column("order_id", "string", "identifier"),
        column("ordered_on", "date", "time"),
        column("shipped_on", "date", "time"),
        column("amt", "double", "measure"),
    ],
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
SHIPPED = MetricKnowledge(
    id="dw.orders.shipped",
    name="shipped",
    label="출고 건수",
    table="dw.orders",
    aggregation="count",
    target_column=None,
    time_column="shipped_on",
)
TRADE = snapshot([ORDERS], metrics=[ORDERED, SHIPPED])
TRADE_ROWS = {
    "dw.orders": [
        ("o1", date(2026, 6, 28), date(2026, 7, 2), 10.0),  # ordered in June, shipped in July
        ("o2", date(2026, 7, 3), date(2026, 7, 5), 20.0),
        ("o3", date(2026, 7, 30), date(2026, 8, 2), 40.0),  # ordered in July, shipped in August
        ("o4", date(2026, 6, 20), date(2026, 7, 9), 80.0),  # ordered in June, shipped in July
    ]
}
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))


def test_two_figures_of_one_table_are_each_counted_by_their_own_date():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="dw.orders.ordered", label="주문액"),
            Measure(metric="dw.orders.shipped", label="출고 건수"),
        ],
        period=JULY,
    )
    # July's orders: o2 and o3 (60); July's shipments: o1, o2 and o4 (3).
    assert run(TRADE, spec, TRADE_ROWS) == [(60.0, 3)]
    alone = spec.model_copy(update={"measures": [spec.measures[1]]})
    assert run(TRADE, alone, TRADE_ROWS) == [(3,)]


def test_a_count_on_a_table_of_several_dates_is_asked_which_date_unless_it_is_said():
    from core.query.spec import ColumnRef

    count = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        period=JULY,
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(TRADE, count)
    assert refused.value.code == "time.ambiguous"
    said = count.model_copy(
        update={
            "period": JULY.model_copy(
                update={"column": ColumnRef(table="dw.orders", column="shipped_on")}
            )
        }
    )
    assert run(TRADE, said, TRADE_ROWS) == [(3,)]
    # A breakdown by one of the dates says which.
    by_day = count.model_copy(
        update={
            "dimensions": [
                Dimension(
                    table="dw.orders", column="ordered_on", label="주문일", time_grain="month"
                )
            ]
        }
    )
    assert run(TRADE, by_day, TRADE_ROWS) == [(date(2026, 7, 1), 2)]


# A player the player master does not hold yet (a late load) logged in and paid.
GAMERS = table("g.players", [column("player_id", "string", "identifier")], role="dimension")
LOGINS = table(
    "g.logins",
    [column("login_on", "date", "time"), column("player_id", "string", "identifier")],
)
PAID = table(
    "g.purchases",
    [column("paid_on", "date", "time"), column("player_id", "string", "identifier")],
)
PLAYED = snapshot(
    [GAMERS, LOGINS, PAID],
    [
        join("g.logins", "g.players", ("player_id", "player_id")),
        join("g.purchases", "g.players", ("player_id", "player_id")),
    ],
)
PLAYED_ROWS = {
    "g.players": [("u1",)],
    "g.logins": [(date(2026, 7, 5), "u1"), (date(2026, 7, 5), "u2")],
    "g.purchases": [(date(2026, 7, 6), "u1"), (date(2026, 7, 6), "u2")],
}


@pytest.mark.parametrize("present, players", [(True, 2), (False, 0)])
def test_whether_a_subject_has_rows_elsewhere_does_not_hang_on_its_master_row(present, players):
    from core.query.spec import RowsIn

    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.logins", column="player_id", aggregation="count_distinct", label="접속자"
            )
        ],
        rows_in=[RowsIn(table="g.purchases", present=present)],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert run(PLAYED, spec, PLAYED_ROWS) == [(players,)]


# Purchases leave out refunded ones; a purchase long before July is not July's.
BUYERS = table(
    "g.players",
    [column("player_id", "string", "identifier")],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
VISITS = table(
    "g.logins",
    [column("login_on", "date", "time"), column("player_id", "string", "identifier")],
)
BOUGHT = table(
    "g.purchases",
    [
        column("paid_on", "date", "time"),
        column("player_id", "string", "identifier"),
        column("status", "string", "code", excludes_rows_when="REFUND"),
    ],
)
SHOPPING = snapshot(
    [BUYERS, VISITS, BOUGHT],
    [
        join("g.logins", "g.players", ("player_id", "player_id")),
        join("g.purchases", "g.players", ("player_id", "player_id")),
    ],
)
SHOPPING_ROWS = {
    "g.players": [("u1",), ("u2",), ("u3",)],
    "g.logins": [(date(2026, 7, 5), "u1"), (date(2026, 7, 5), "u2"), (date(2026, 7, 5), "u3")],
    "g.purchases": [
        (date(2026, 7, 6), "u1", "PAID"),
        (date(2026, 7, 6), "u2", "REFUND"),  # only a refunded purchase
        (date(2025, 1, 1), "u3", "PAID"),  # a purchase a year and a half before
    ],
}


@pytest.mark.parametrize("within, buyers", [("question", 1), ("ever", 2)])
def test_rows_elsewhere_are_counted_by_that_table_s_rules_and_the_question_s_period(within, buyers):
    from core.query.spec import RowsIn

    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.logins", column="player_id", aggregation="count_distinct", label="접속자"
            )
        ],
        rows_in=[RowsIn(table="g.purchases", within=within)],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    # A refund is never a purchase; "ever" reads every period, the question's reads July.
    assert run(SHOPPING, spec, SHOPPING_ROWS) == [(buyers,)]


# Two payers on two platforms; u1 pays on both, on the 1st and the 3rd.
PAY = table(
    "dw.pay",
    [
        column("paid_on", "date", "time"),
        column("guid", "string", "identifier"),
        column("platform", "string", "code"),
        column("amt", "double", "measure"),
    ],
)
PAY_METRICS = [
    MetricKnowledge(
        id="dw.pay.payers",
        name="payers",
        label="결제자",
        table="dw.pay",
        aggregation="count_distinct",
        target_column="guid",
        time_column="paid_on",
    ),
    MetricKnowledge(
        id="dw.pay.revenue",
        name="revenue",
        label="매출",
        table="dw.pay",
        aggregation="sum",
        target_column="amt",
        time_column="paid_on",
    ),
    MetricKnowledge(
        id="dw.pay.arppu",
        name="arppu",
        label="ARPPU",
        table="dw.pay",
        aggregation="sum",
        target_column="amt",
        time_column="paid_on",
        divide_by="dw.pay.payers",
    ),
]
PAYING = snapshot([PAY], metrics=PAY_METRICS)
PAY_ROWS = {
    "dw.pay": [
        (date(2026, 7, 1), "u1", "aos", 100.0),
        (date(2026, 7, 1), "u2", "ios", 100.0),
        (date(2026, 7, 3), "u1", "ios", 100.0),
    ]
}
PAY_DAYS = Period(start=date(2026, 7, 1), end=date(2026, 7, 3))
PAY_BY_DAY = Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day")
PAY_BY_PLATFORM = Dimension(table="dw.pay", column="platform", label="플랫폼")


def _pay(*measures, dimensions=(PAY_BY_DAY,)):
    return QuerySpec(
        answerable=True, measures=list(measures), dimensions=list(dimensions), period=PAY_DAYS
    )


@pytest.mark.parametrize(
    "spec",
    [
        # Distinct payers day by day do not add up to the payers so far, nor share a total.
        _pay(
            Measure(metric="dw.pay.payers", label="결제자"),
            Measure(label="누적", derive=Derived(op="running_total", of=0)),
        ),
        _pay(
            Measure(table="dw.pay", column="guid", aggregation="count_distinct", label="결제자"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
            dimensions=(PAY_BY_PLATFORM,),
        ),
        _pay(
            Measure(metric="dw.pay.arppu", label="ARPPU"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
            dimensions=(PAY_BY_PLATFORM,),
        ),
        # AOS payers and iOS payers: one person paying on both is not two.
        _pay(
            Measure(
                metric="dw.pay.payers",
                label="AOS",
                filters=[Condition(table="dw.pay", column="platform", op="=", value="aos")],
            ),
            Measure(
                metric="dw.pay.payers",
                label="iOS",
                filters=[Condition(table="dw.pay", column="platform", op="=", value="ios")],
            ),
            Measure(label="합", derive=Derived(op="sum", of=0, other=1)),
        ),
    ],
)
def test_a_figure_that_does_not_add_up_is_not_added_up_again(spec):

    with pytest.raises(PlanRefusal) as refused:
        compiled(PAYING, spec)
    assert refused.value.code == "derive.not_additive"


def test_figures_that_add_up_are_shared_and_run_and_an_empty_day_is_zero_only_for_counts():
    shares = _pay(
        Measure(metric="dw.pay.revenue", label="매출"),
        Measure(label="비중", derive=Derived(op="share", of=0)),
        dimensions=(PAY_BY_PLATFORM,),
    )
    assert sorted(run(PAYING, shares, PAY_ROWS)) == [
        ("aos", 100.0, 0.333333),
        ("ios", 200.0, 0.666667),
    ]
    running = _pay(
        Measure(metric="dw.pay.revenue", label="매출"),
        Measure(label="누적", derive=Derived(op="running_total", of=0)),
    )
    # Asked to fill, every day of the period is a row (§2.3): 7/2 had none, its total runs
    # on. Unasked, the days of rows alone, the same totals (empty.zero, 2026-12-08 ruling).
    every_day = running.model_copy(update={"dimensions": [every_bucket(PAY_BY_DAY)]})
    assert [row[-1] for row in run(PAYING, every_day, PAY_ROWS)] == [200.0, 200.0, 300.0]
    assert [row[-1] for row in run(PAYING, running, PAY_ROWS)] == [200.0, 300.0]
    filled = Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day", fill=True)
    payers = _pay(Measure(metric="dw.pay.payers", label="결제자"), dimensions=(filled,))
    assert [row[1] for row in run(PAYING, payers, PAY_ROWS)] == [2, 0, 1]
    average = _pay(
        Measure(table="dw.pay", column="amt", aggregation="avg", label="평균"), dimensions=(filled,)
    )
    # A day with no payment has no average, not an average of 0.
    assert [row[1] for row in run(PAYING, average, PAY_ROWS)] == [100.0, None, 100.0]


def test_distinct_subjects_each_on_one_row_add_up_and_are_shared():
    members = table(
        "dw.members",
        [column("player_id", "string", "identifier"), column("channel", "string", "code")],
        role="dimension",
        key_columns=["player_id"],
        key_verified=True,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.members", column="player_id", aggregation="count_distinct", label="수"
            ),
            Measure(label="비중", derive=Derived(op="share", of=0)),
        ],
        dimensions=[Dimension(table="dw.members", column="channel", label="채널")],
    )
    rows = {"dw.members": [("u1", "ads"), ("u2", "ads"), ("u3", "organic"), ("u4", "ads")]}
    assert sorted(run(snapshot([members]), spec, rows)) == [("ads", 3, 0.75), ("organic", 1, 0.25)]


# Monthly revenue with an empty March, and a month before the question's period.
MONTHLY = {
    "dw.pay": [
        (date(2026, 1, 10), "u1", "aos", 50.0),  # before the period: what February follows
        (date(2026, 2, 10), "u1", "aos", 100.0),
        (date(2026, 4, 10), "u1", "aos", 300.0),  # March has nothing
        (date(2026, 4, 11), "u2", "ios", 30.0),
    ]
}
FEB_TO_APR = Period(start=date(2026, 2, 1), end=date(2026, 4, 30))
BY_MONTH = Dimension(table="dw.pay", column="paid_on", label="월", time_grain="month")


EVERY_MONTH = every_bucket(BY_MONTH)


def _monthly(derived, dimensions=(EVERY_MONTH,)):
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.revenue", label="매출"), derived],
        dimensions=list(dimensions),
        period=FEB_TO_APR,
    )


def test_the_month_before_is_the_calendar_month_before_even_when_it_is_empty_or_outside():
    previous = run(
        PAYING, _monthly(Measure(label="전월", derive=Derived(op="previous", of=0))), MONTHLY
    )
    # February follows January (outside the period); March is covered and empty, a row
    # of 0 asked to fill (§2.3), and April follows it, filled or not.
    assert previous == [
        (date(2026, 2, 1), 100.0, 50.0),
        (date(2026, 3, 1), 0.0, 100.0),
        (date(2026, 4, 1), 330.0, 0.0),
    ]


def test_a_moving_average_reads_the_months_before_the_period_and_the_empty_ones():
    moving = run(
        PAYING,
        _monthly(Measure(label="2개월 평균", derive=Derived(op="moving_average", of=0, periods=2))),
        MONTHLY,
    )
    # March is a row of 0 asked to fill (§2.3); April's is of an empty March and itself.
    assert [row[-1] for row in moving] == [75.0, 50.0, 165.0]


def test_the_month_before_is_found_within_each_group_of_another_breakdown():
    by_platform = run(
        PAYING,
        _monthly(
            Measure(label="전월", derive=Derived(op="previous", of=0)),
            dimensions=(every_bucket(BY_MONTH), PAY_BY_PLATFORM),
        ),
        MONTHLY,
    )
    aos = [row for row in by_platform if row[1] == "aos"]
    # Asked to fill, each platform has every month of the period (§2.3), aos's empty March
    # too.
    assert [(row[0], row[2], row[3]) for row in aos] == [
        (date(2026, 2, 1), 100.0, 50.0),
        (date(2026, 3, 1), 0.0, 100.0),
        (date(2026, 4, 1), 300.0, 0.0),
    ]


def test_what_is_read_back_for_one_figure_changes_no_other():
    plain = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.revenue", label="매출")],
        dimensions=[every_bucket(BY_MONTH)],
        period=FEB_TO_APR,
    )
    alone = run(PAYING, plain, MONTHLY)
    with_more = run(
        PAYING,
        plain.model_copy(
            update={
                "measures": [
                    *plain.measures,
                    Measure(label="누적", derive=Derived(op="running_total", of=0)),
                    Measure(
                        label="2개월 평균", derive=Derived(op="moving_average", of=0, periods=2)
                    ),
                ]
            }
        ),
        MONTHLY,
    )
    # The months and their revenue are the same; the running total starts with February.
    assert [(row[0], row[1]) for row in with_more] == sorted(alone)
    assert [row[2] for row in with_more] == [100.0, 100.0, 430.0]
    assert [row[3] for row in with_more] == [75.0, 50.0, 165.0]


# Days written as 20260701: a date column of text that is not ISO.
COMPACT = table(
    "dw.csales",
    [
        column("paymt_dt", "string", "time"),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
)
COMPACT_REVENUE = MetricKnowledge(
    id="dw.csales.revenue",
    name="revenue",
    label="매출",
    table="dw.csales",
    aggregation="sum",
    target_column="amt",
    time_column="paymt_dt",
)
COMPACT_SHOP = snapshot([COMPACT], metrics=[COMPACT_REVENUE])
COMPACT_ROWS = {
    "dw.csales": [("20260701", "u1", 10.0), ("20260702", "u2", 20.0), ("20260801", "u1", 5.0)]
}


def test_days_written_without_dashes_are_read_as_days_in_a_period_and_a_trend():
    july = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.csales.revenue", label="매출")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert run(COMPACT_SHOP, july, COMPACT_ROWS) == [(30.0,)]
    daily = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.csales.revenue", label="매출")],
        dimensions=[
            Dimension(table="dw.csales", column="paymt_dt", label="일", time_grain="day", fill=True)
        ],
    )
    # Asked to fill, every day from the rows' first to their last is a row (§2.3), an empty
    # one 0.
    assert run(COMPACT_SHOP, daily, COMPACT_ROWS) == [
        (date(2026, 7, 1), 10.0),
        (date(2026, 7, 2), 20.0),
        *((date(2026, 7, d), 0.0) for d in range(3, 32)),
        (date(2026, 8, 1), 5.0),
    ]


def test_a_funnel_over_days_written_without_dashes_counts_its_steps():
    from core.query.spec import Funnel, Step

    spec = QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="dw.csales",
            subject="guid",
            time="paymt_dt",
            steps=[
                Step(label="첫 결제"),
                Step(
                    label="작은 결제",
                    filters=[Condition(table="dw.csales", column="amt", op="<", value="10")],
                ),
            ],
        ),
    )
    # Step, label, subjects reached, the share of the first step: u1's 20260801 payment
    # is after its first, 20260701; u2 has no other.
    assert [row[2] for row in run(COMPACT_SHOP, spec, COMPACT_ROWS)] == [2, 1]


# A daily snapshot: every user is a row on each of three days.
DAILY_USERS = table(
    "dw.daily_users",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("guid", "string", "identifier"),
        column("signup_date", "date", "time"),
        column("grade", "string", "code"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-03"},
)
SNAP = snapshot([DAILY_USERS])
SNAP_ROWS = {
    "dw.daily_users": [
        (d, g, date(2026, 6, 20), "VIP")
        for d in ("2026-07-01", "2026-07-02", "2026-07-03")
        for g in ("u1", "u2")
    ]
}


def test_a_snapshot_counts_its_rows_once_not_once_a_day():
    signups = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.daily_users", aggregation="count", label="가입자")],
        dimensions=[
            Dimension(
                table="dw.daily_users", column="signup_date", label="가입월", time_grain="month"
            )
        ],
    )
    assert run(SNAP, signups, SNAP_ROWS) == [(date(2026, 6, 1), 2)]
    vip_july = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.daily_users", aggregation="count", label="VIP 수")],
        filters=[Condition(table="dw.daily_users", column="grade", op="=", value="VIP")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert run(SNAP, vip_july, SNAP_ROWS) == [(2,)]
    by_month = vip_july.model_copy(
        update={
            "dimensions": [
                Dimension(table="dw.daily_users", column="base_dt", label="월", time_grain="month")
            ]
        }
    )
    assert run(SNAP, by_month, SNAP_ROWS) == [(date(2026, 7, 1), 2)]


def test_distinct_subjects_of_a_snapshot_over_days_are_the_subjects_of_any_day():
    # Distinct users over July's days: each once, whatever day (a monthly active count).
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.daily_users", column="guid", aggregation="count_distinct", label="유저"
            )
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert run(SNAP, spec, SNAP_ROWS) == [(2,)]


EVENTS = table(
    "f.events",
    [
        column("at", "timestamp", "time"),
        column("user_id", "string", "identifier"),
        column("name", "string", "code"),
    ],
)
EVENTED = snapshot([EVENTS])


def _funnel(*names):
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


def test_a_funnel_step_is_reached_by_its_first_row_after_the_step_before():
    rows = {
        "f.events": [
            # u1 viewed before signing up, then again after: it reaches every step.
            (datetime(2026, 7, 1, 9), "u1", "view"),
            (datetime(2026, 7, 1, 10), "u1", "signup"),
            (datetime(2026, 7, 1, 11), "u1", "view"),
            (datetime(2026, 7, 1, 12), "u1", "purchase"),
            (datetime(2026, 7, 1, 10), "u2", "signup"),
            (datetime(2026, 7, 1, 11), "u2", "view"),
            (datetime(2026, 7, 1, 12), "u2", "purchase"),
            # u3 bought before signing up and never after: it stops at the sign-up.
            (datetime(2026, 7, 1, 8), "u3", "purchase"),
            (datetime(2026, 7, 1, 10), "u3", "signup"),
        ]
    }
    got = run(EVENTED, _funnel("signup", "view", "purchase"), rows)
    assert [row[2] for row in got] == [3, 2, 2]


def test_a_step_repeating_the_one_before_is_another_row_after_it():
    rows = {
        "f.events": [
            (datetime(2026, 7, 1, 10), "u1", "purchase"),
            (datetime(2026, 7, 2, 10), "u1", "purchase"),  # a second purchase
            (datetime(2026, 7, 1, 10), "u2", "purchase"),  # one only
        ]
    }
    got = run(EVENTED, _funnel("purchase", "purchase"), rows)
    assert [row[2] for row in got] == [2, 1]


def test_a_funnel_refuses_what_it_would_leave_out():
    from core.query.spec import RowsIn

    spec = _funnel("signup", "purchase")
    with pytest.raises(PlanRefusal):
        compiled(
            EVENTED,
            spec.model_copy(
                update={"filters": [Condition(table="dw.sales", column="amt", op=">", value="0")]}
            ),
        )
    with pytest.raises(PlanRefusal):
        compiled(EVENTED, spec.model_copy(update={"rows_in": [RowsIn(table="f.events")]}))


def test_a_return_rate_over_a_next_period_the_data_holds_in_part_says_so():
    """A table's own rows of the month after (D8): its subject is itself, by its verified
    key less its day; unkeyed and with no parent, by the identifier its figures count
    (definition table rows_in.own), as phase 1 tied it. Counting its rows, none: refused."""
    from core.query.spec import ColumnRef, RowsIn

    logins = table(
        "g.logins",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("player_id", "string", "identifier"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-08-02"},
        key_columns=["base_dt", "player_id"],
        key_verified=True,
    )
    back = RowsIn(
        table="g.logins",
        date="base_dt",
        of=ColumnRef(table="g.logins", column="base_dt"),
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
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    said = [n.code for n in compiled(snapshot([logins]), spec).notes]
    assert "rows_in.partial" in said
    unkeyed = logins.model_copy(update={"key_columns": [], "key_verified": False})
    assert compiled(snapshot([unkeyed]), spec).sql == compiled(snapshot([logins]), spec).sql
    rows = [m.model_copy(update={"aggregation": "count", "column": None}) for m in spec.measures]
    with pytest.raises(PlanRefusal) as refused:
        compiled(snapshot([unkeyed]), spec.model_copy(update={"measures": rows}))
    assert refused.value.code == "rows_in.tie"


@pytest.mark.parametrize(
    "measure, code",
    [
        (
            Measure(
                metric="dw.pay.revenue",
                label="간격",
                gap={"by": "paid_on", "per": "guid", "unit": "day"},
            ),
            "gap.metric",
        ),
        (
            Measure(
                table="dw.pay",
                aggregation="avg",
                label="간격",
                gap={"by": "paid_on", "per": "guid", "unit": "day"},
                between={
                    "start": {"table": "dw.pay", "column": "paid_on"},
                    "end": {"table": "dw.pay", "column": "paid_on"},
                    "unit": "day",
                },
            ),
            "gap.between",
        ),
        (
            Measure(label="전월", derive=Derived(op="previous", of=0), period_shift="previous"),
            "derive.fields",
        ),
    ],
)
def test_a_measure_whose_fields_would_be_left_out_is_refused(measure, code):

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.revenue", label="매출"), measure],
        dimensions=[BY_MONTH],
        period=FEB_TO_APR,
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(PAYING, spec)
    assert refused.value.code == code


def test_a_breakdown_both_binned_and_timed_is_refused():

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.revenue", label="매출")],
        dimensions=[
            Dimension(table="dw.pay", column="amt", label="금액대", bins=[0, 100], time_grain="day")
        ],
    )
    with pytest.raises(PlanRefusal):
        compiled(PAYING, spec)


def test_equals_a_list_keeps_every_value_listed():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.revenue", label="매출")],
        filters=[Condition(table="dw.pay", column="platform", op="=", value=["aos", "ios"])],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 3)),
    )
    assert run(PAYING, spec, PAY_ROWS) == [(300.0,)]
    apart = spec.model_copy(
        update={
            "filters": [Condition(table="dw.pay", column="platform", op="!=", value=["aos", "ios"])]
        }
    )
    # No payment is of neither: a sum of no rows of a period the data covers is 0.
    assert run(PAYING, apart, PAY_ROWS) == [(0.0,)]


def test_a_question_over_an_inner_one_keeps_its_period():
    from core.query.spec import InnerQuery

    per_payer = InnerQuery(
        measures=[Measure(table="dw.pay", column="amt", aggregation="sum", label="결제액")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
    )
    spec = QuerySpec(
        answerable=True,
        over=per_payer,
        measures=[Measure(table="over", column="m0", aggregation="avg", label="1인당")],
        period=Period(start=date(2026, 7, 3), end=date(2026, 7, 3)),
    )
    # Only the 3rd: u1's 100.
    assert run(PAYING, spec, PAY_ROWS) == [(100.0,)]


def test_new_subjects_by_their_first_day_are_0_on_the_days_between_and_so_many_so_far():
    from core.query.spec import InnerQuery

    first_paid = InnerQuery(
        measures=[Measure(table="dw.pay", column="paid_on", aggregation="min", label="첫 결제일")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
    )
    spec = QuerySpec(
        answerable=True,
        over=first_paid,
        measures=[
            Measure(table="over", aggregation="count", label="새 결제자"),
            Measure(label="누적", derive=Derived(op="running_total", of=0)),
        ],
        dimensions=[Dimension(table="over", column="m0", label="일", time_grain="day", fill=True)],
    )
    rows = {"dw.pay": [*PAY_ROWS["dw.pay"], (date(2026, 7, 4), "u3", "aos", 50.0)]}
    # u1 and u2 first paid on 7/1, u3 on 7/4. The inner question's rows bound the
    # calendar (§2.3): 7/2 and 7/3, asked to fill, are days of no new payer, and nothing is
    # left unmeasured.
    assert run(PAYING, spec, rows) == [
        (date(2026, 7, 1), 2, 2),
        (date(2026, 7, 2), 0, 2),
        (date(2026, 7, 3), 0, 2),
        (date(2026, 7, 4), 1, 3),
    ]
    assert "period.spine_from_rows" not in [n.code for n in compiled(PAYING, spec).notes]


# Revenue beside refunds, met on the month: the drill-across shape with the rest.
REFUNDS = table(
    "dw.refunds",
    [
        column("refunded_on", "date", "time"),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
)
REFUNDED = MetricKnowledge(
    id="dw.refunds.refunded",
    name="refunded",
    label="환불",
    table="dw.refunds",
    aggregation="sum",
    target_column="amt",
    time_column="refunded_on",
)
BOTH = snapshot([PAY, REFUNDS], metrics=[*PAY_METRICS, REFUNDED])
BOTH_ROWS = {
    "dw.pay": MONTHLY["dw.pay"],
    "dw.refunds": [(date(2026, 1, 20), "u1", 5.0), (date(2026, 4, 5), "u1", 7.0)],
}
TWO_FIGURES = QuerySpec(
    answerable=True,
    measures=[
        Measure(metric="dw.pay.revenue", label="매출"),
        Measure(metric="dw.refunds.refunded", label="환불"),
    ],
    dimensions=[BY_MONTH],
    period=FEB_TO_APR,
)


def test_figures_of_two_tables_are_ranked_and_read_along_time_like_one():
    from core.query.spec import Top

    top = run(BOTH, TWO_FIGURES.model_copy(update={"top": Top(n=1)}), BOTH_ROWS)
    assert [(row[1], row[2]) for row in top] == [(330.0, 7.0)]
    two = TWO_FIGURES.model_copy(
        update={
            "measures": [
                *TWO_FIGURES.measures,
                Measure(label="환불 2개월", derive=Derived(op="moving_average", of=1, periods=2)),
            ]
        }
    )
    every_month = two.model_copy(update={"dimensions": [every_bucket(d) for d in two.dimensions]})
    moving = run(BOTH, every_month, BOTH_ROWS)
    # February reads January's refund back; March has none of either, a row of 0 asked to
    # fill (§2.3). Unasked, it is no row, and April's window still reads it (empty.zero).
    assert [row[-1] for row in moving] == [2.5, 0.0, 3.5]
    assert [row[-1] for row in run(BOTH, two, BOTH_ROWS)] == [2.5, 3.5]


def test_a_moving_average_over_days_written_without_dashes_reads_the_day_before():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="dw.csales.revenue", label="매출"),
            Measure(label="2일 평균", derive=Derived(op="moving_average", of=0, periods=2)),
        ],
        dimensions=[
            Dimension(table="dw.csales", column="paymt_dt", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 2), end=date(2026, 7, 3)),
    )
    # 7/3 has no rows: a row of 0 asked to fill (§2.3), its average of 7/2 and itself.
    assert run(COMPACT_SHOP, spec, COMPACT_ROWS) == [
        (date(2026, 7, 2), 20.0, 15.0),
        (date(2026, 7, 3), 0.0, 10.0),
    ]


def test_a_breakdown_by_rows_elsewhere_does_not_hang_on_the_master_row_either():
    from core.query.spec import RowsIn

    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.logins", column="player_id", aggregation="count_distinct", label="접속자"
            )
        ],
        dimensions=[
            Dimension(
                table="g.logins",
                column="player_id",
                label="구매",
                rows_in=RowsIn(table="g.purchases"),
            )
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert run(PLAYED, spec, PLAYED_ROWS) == [("있음", 2)]


# A breakdown's groups are the question's rows' (compiler_semantics.ko.txt): a figure's
# own condition is part of the figure, so a group it counts no
# row of is a row of 0 (it adds up) and no group is left out for it.
LARGE = Measure(
    metric="dw.pay.revenue",
    label="큰 결제",
    filters=[Condition(table="dw.pay", column="amt", op=">=", value="100")],
)


def test_a_group_a_figure_s_own_condition_counts_none_of_is_a_row_of_0():
    by_platform = QuerySpec(
        answerable=True, measures=[LARGE], dimensions=[PAY_BY_PLATFORM], period=FEB_TO_APR
    )
    # ios paid 30 in April: none of it 100 or more.
    assert sorted(run(PAYING, by_platform, MONTHLY)) == [("aos", 400.0), ("ios", 0.0)]
    by_month = by_platform.model_copy(
        update={"dimensions": [every_bucket(BY_MONTH), PAY_BY_PLATFORM]}
    )
    partitioned = PAY.model_copy(
        update={
            "temporal_partition_keys": ["paid_on"],
            "latest_partition": {"paid_on": "2026-04-30"},
        }
    )
    got = sorted(run(snapshot([partitioned], metrics=PAY_METRICS), by_month, MONTHLY))
    assert got == [
        (date(2026, 2, 1), "aos", 100.0),
        (date(2026, 2, 1), "ios", 0.0),
        (date(2026, 3, 1), "aos", 0.0),
        (date(2026, 3, 1), "ios", 0.0),
        (date(2026, 4, 1), "aos", 300.0),
        (date(2026, 4, 1), "ios", 0.0),
    ]


def test_a_published_metric_s_filters_asked_alone_leave_no_group_out_of_a_breakdown():
    """A metric's filters are the figure's (§2.3 rule 1): asked alone by platform, a
    platform of no row they keep is 0, as it is beside another figure."""
    large = MetricKnowledge(
        id="dw.pay.large",
        name="large",
        label="큰 결제",
        table="dw.pay",
        aggregation="sum",
        target_column="amt",
        time_column="paid_on",
        filters=[Filter(column="amt", op=">=", value="100")],
    )
    knowing = snapshot([PAY], metrics=[*PAY_METRICS, large])
    alone = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.large", label="큰 결제")],
        dimensions=[PAY_BY_PLATFORM],
        period=FEB_TO_APR,
    )
    assert sorted(run(knowing, alone, MONTHLY)) == [("aos", 400.0), ("ios", 0.0)]
    # A total reads the rows it keeps alone: the same 400.
    total = alone.model_copy(update={"dimensions": []})
    assert run(knowing, total, MONTHLY) == [(400.0,)]


def test_figures_each_on_a_partition_key_read_only_their_partitions_and_say_so():
    """The defined exception (§2.3 rule 1): a figure's condition on a partition key is its
    period. When every figure has one, the groups are those of the rows in their union,
    said in a note; a figure without one reads the whole period again."""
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
    # Only aos paid on April 10th: ios (April 11th) is outside what is read.
    assert run(knowing, spec, MONTHLY) == [("aos", 300.0)]
    assert "measure.partition_range" in [n.code for n in compiled(knowing, spec).notes]
    every = spec.model_copy(
        update={"measures": [on_day, Measure(table="dw.pay", aggregation="count", label="건")]}
    )
    assert sorted(run(knowing, every, MONTHLY)) == [("aos", 300.0, 2), ("ios", 0.0, 1)]
    assert "measure.partition_range" not in [n.code for n in compiled(knowing, every).notes]


def test_a_calendar_alone_keeps_its_edge_buckets_at_0_when_the_filter_is_read_as_rows():
    """A time bucket alone over a calendar the knowledge bounds reads only the rows the
    metric's filter keeps (prefilter_keeps_groups): its first, a middle and its last
    month, none of whose rows the filter keeps, are each 0, as with the filter inside the
    aggregate beside another figure; on phase 1 and the plan alike."""
    from core.query.plan.resolve import resolve
    from core.query.plan.single import _prefilter_keeps_groups

    def prefilter_keeps_groups(knowledge, spec):
        return _prefilter_keeps_groups(resolve(knowledge, spec, today=TODAY))

    large = MetricKnowledge(
        id="dw.pay.large",
        name="large",
        label="큰 결제",
        table="dw.pay",
        aggregation="sum",
        target_column="amt",
        time_column="paid_on",
        filters=[Filter(column="amt", op=">=", value="100")],
    )
    partitioned = PAY.model_copy(
        update={
            "temporal_partition_keys": ["paid_on"],
            "latest_partition": {"paid_on": "2026-06-30"},
            "earliest_partition": {"paid_on": "2026-02-01"},
        }
    )
    knowing = snapshot([partitioned], metrics=[*PAY_METRICS, large])
    rows = {
        "dw.pay": [
            (date(2026, m, 10), "u1", "aos", amount)
            for m, amount in [(2, 30.0), (3, 150.0), (4, 20.0), (5, 200.0), (6, 10.0)]
        ]
    }
    feb_to_jun = Period(start=date(2026, 2, 1), end=date(2026, 6, 30))
    alone = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.large", label="큰 결제")],
        dimensions=[every_bucket(BY_MONTH)],
        period=feb_to_jun,
    )
    assert prefilter_keeps_groups(knowing, alone)
    assert '"amt" >= 100' in compiled(knowing, alone).sql.split("GROUP BY")[0].split("WHERE")[1]
    expected = [
        (date(2026, m, 1), v) for m, v in [(2, 0.0), (3, 150.0), (4, 0.0), (5, 200.0), (6, 0.0)]
    ]
    assert sorted(run(knowing, alone, rows)) == expected
    beside = alone.model_copy(
        update={
            "measures": [*alone.measures, Measure(table="dw.pay", aggregation="count", label="건")]
        }
    )
    assert sorted((r[0], r[1]) for r in run(knowing, beside, rows)) == expected
    # No period and no measured cover: the rows bound the calendar, so the filter stays
    # inside the aggregate (a filtered-out edge month would leave the calendar).
    unmeasured = snapshot([PAY], metrics=[*PAY_METRICS, large])
    assert not prefilter_keeps_groups(unmeasured, alone.model_copy(update={"period": None}))
    # Nor beside another breakdown.
    assert not prefilter_keeps_groups(
        knowing, alone.model_copy(update={"dimensions": [every_bucket(BY_MONTH), PAY_BY_PLATFORM]})
    )


def test_a_statistic_over_an_inner_query_counts_the_subjects_its_figure_counts_and_says_so():
    """An inner query's rows are not shown: they are the subjects of the statistic over
    them. A subject none of whose rows the inner figure's filter keeps
    is not one (it would silently halve a median), and the answer says whom it counts."""
    from core.query.spec import InnerQuery

    large = MetricKnowledge(
        id="dw.pay.large",
        name="large",
        label="큰 결제",
        table="dw.pay",
        aggregation="sum",
        target_column="amt",
        time_column="paid_on",
        filters=[Filter(column="amt", op=">=", value="100")],
    )
    knowing = snapshot([PAY], metrics=[*PAY_METRICS, large])
    each = InnerQuery(
        measures=[Measure(metric="dw.pay.large", label="결제자별 큰 결제")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=FEB_TO_APR,
    )
    spec = QuerySpec(
        answerable=True,
        over=each,
        measures=[
            Measure(table="over", aggregation="count", label="결제자 수"),
            Measure(table="over", column="m0", aggregation="median", label="중앙값"),
        ],
    )
    # u1 paid 100 and 300 (400); u2 paid 30 alone, none of it 100 or more: not a subject.
    assert run(knowing, spec, MONTHLY) == [(1, 400.0)]
    said = [n.text for n in compiled(knowing, spec).notes]
    assert "대상은 결제자별 큰 결제이(가) 있는 결제자만입니다." in said


def test_figures_across_tables_by_month_keep_a_month_their_rows_bound_when_a_filter_empties_it():
    """The prefilter is the question's (prefilter_keeps_groups over the whole spec): with
    one table's cover not measured, the calendar is bounded by both tables' rows, so a
    part's filter must not take a month out of them (found by the oracle, seed 250)."""
    dated = PURCHASES.model_copy(
        update={
            "temporal_partition_keys": ["paid_on"],
            "earliest_partition": {"paid_on": "2026-06-01"},
            "latest_partition": {"paid_on": "2026-08-31"},
        }
    )
    market = MARKET.model_copy(update={"tables": [dated, CAMPAIGNS]})
    rows = {
        **MARKET_ROWS,
        "g.purchases": [*MARKET_ROWS["g.purchases"], ("ads", date(2026, 6, 15), 5.0)],
    }
    large = Measure(
        metric="g.purchases.revenue",
        label="큰 매출",
        filters=[Condition(table="g.purchases", column="amount", op=">=", value="20")],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[large, Measure(metric="g.campaigns.spend", label="광고비")],
        dimensions=[
            Dimension(table="g.purchases", column="paid_on", label="월", time_grain="month")
        ],
    )
    got = {m: revenue for m, revenue, _ in run(market, spec, rows)}
    # June holds only a payment of 5: not 20 or more, and still a month of the calendar.
    assert got == {date(2026, 6, 1): 0.0, date(2026, 7, 1): 30.0, date(2026, 8, 1): 0.0}
