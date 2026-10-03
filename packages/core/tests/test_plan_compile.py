"""The single-table shape through the plan compiler, run on rows: what it counts, what
it reads, what it says, and how it explains itself (COMPILER-DESIGN.md §2.2-§2.6)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.firewall import Refused, guard_sql, source_columns, visible
from knoria_core.query.plan import PlanCompiled, answer_rows, compile_plan
from knoria_core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Measure,
    Period,
    PlanSpec,
    QuerySpec,
    RelativePeriod,
    Top,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T
from test_query_semantics import _plain, _ran, loaded

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
ROWS = {
    "dw.orders": [
        # base_dt (yyyymmdd), ordered_on, shipped_on, user_id, status, amt
        ("20260701", date(2026, 7, 1), date(2026, 7, 2), "u1", "OK", 10.0),
        ("20260701", date(2026, 7, 1), date(2026, 7, 3), "u2", None, 5.0),
        ("20260702", date(2026, 7, 2), date(2026, 8, 1), "u3", "OK", 7.0),  # a banned guild's
        ("20260702", date(2026, 7, 2), date(2026, 7, 5), "u1", "CANCEL", 100.0),
        ("20260729", date(2026, 7, 29), date(2026, 7, 30), "u2", "OK", 1.0),
        ("20260729", date(2026, 7, 29), date(2026, 7, 30), None, "OK", 2.0),
        ("20260630", date(2026, 6, 30), date(2026, 7, 1), "u1", "OK", 50.0),
    ],
    "dw.users": [
        ("u1", "g1", date(2026, 1, 1)),
        ("u2", None, date(2026, 6, 1)),
        ("u3", "g2", None),
    ],
    "dw.guilds": [("g1", "N"), ("g2", "Y")],
    "dw.logs": [],
    "dw.daily": [
        ("2026-07-01", "u1"),
        ("2026-07-01", "u2"),
        ("2026-07-02", "u1"),
        ("2026-07-02", "u2"),
        ("2026-07-02", "u3"),
        ("2026-07-29", "u1"),
    ],
}


def compiled(spec, knowledge=SHOP, **options) -> PlanCompiled:
    return compile_plan(knowledge, spec, today_is=T, **options)


def answer(spec, knowledge=SHOP, rows=ROWS, **options) -> list[tuple]:
    """The rows the answer shows: what the columns carried after them say taken off, as
    the answer path does (answer_rows)."""
    c = compiled(spec, knowledge, **options)
    ran = [list(r) for r in _ran(loaded(knowledge, rows), c.sql)]
    own, _ = answer_rows(c, ran)
    return [tuple(_plain(v) for v in r) for r in own]


def amount(**extra):
    return Measure(table="dw.orders", aggregation="sum", column="amt", label="금액", **extra)


ORDERED_ON = ColumnRef(table="dw.orders", column="ordered_on")
BY_COUNTRY_OF_NONE = Dimension(table="dw.users", column="guild_id", label="길드")


def spec(**fields):
    return QuerySpec(answerable=True, **fields)


def said(c: PlanCompiled) -> list[str]:
    return [n.code for n in [*c.head, *c.notes]]


def test_rules_leave_out_the_table_s_own_rows_and_those_of_a_parent_s_parent_nulls_kept():
    july = spec(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    # 10 + 5 (no status: not the rule's value) + 1 + 2 (no user: no parent to exclude it);
    # the cancelled 100 is out, and u3's 7: its guild is banned, two joins away.
    assert answer(july) == [(18.0,)]
    c = compiled(july)
    assert {"rows.excluded", "rows.inherited"} <= set(said(c))
    assert c.sql.count("EXISTS") == 2  # the user's guild, read through the user


def test_not_a_value_keeps_the_rows_without_one_and_says_so_where_there_may_be_some():
    kept = spec(
        measures=[amount()],
        filters=[Condition(table="dw.users", column="guild_id", op="!=", value="g1")],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    # u2 (no guild) and the row of no user are not g1: 5 + 1 + 2.
    assert answer(kept) == [(8.0,)]
    assert "filter.null_kept" in said(compiled(kept))
    key = kept.model_copy(
        update={"filters": [Condition(table="dw.users", column="user_id", op="!=", value="u1")]}
    )
    assert "filter.null_kept" not in said(compiled(key))  # a verified key holds a value


def test_a_sum_of_no_rows_is_0_where_the_data_covers_the_period_and_empty_after_it():
    none_paid = spec(
        measures=[amount()],
        filters=[Condition(table="dw.orders", column="amt", op=">", value="1000")],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    assert answer(none_paid) == [(0.0,)]
    after = none_paid.model_copy(
        update={"period": Period(start=date(2026, 8, 1), end=date(2026, 8, 31), column=ORDERED_ON)}
    )
    assert answer(after) == [(None,)]
    # The days asked are the basis's (the answer's read says them); that none hold data is
    # the reader's.
    assert said(compiled(after))[0] == "period.no_data"
    assert "period.range" in [n.code for n in compiled(after).basis]


def test_the_partitions_read_are_pinned_ranged_or_said_to_be_read_in_full():
    newest = compiled(spec(measures=[amount()]))
    assert "\"base_dt\" = '20260729'" in newest.sql and "period.latest" in said(newest)
    by_day = compiled(
        spec(
            measures=[amount()],
            dimensions=[
                Dimension(table="dw.orders", column="base_dt", label="일", time_grain="day")
            ],
        )
    )
    assert 'base_dt" =' not in by_day.sql and "period.whole" in said(by_day)
    on_key = compiled(
        spec(
            measures=[amount()],
            period=JULY.model_copy(
                update={"column": ColumnRef(table="dw.orders", column="base_dt")}
            ),
        )
    )
    assert "\"base_dt\" BETWEEN '20260701' AND '20260731'" in on_key.sql
    # A period on another date prunes nothing: a row of that date may sit in any partition.
    # A period on another date, its lag not measured: every partition, said.
    elsewhere = compiled(
        spec(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    )
    assert 'base_dt" BETWEEN' not in elsewhere.sql
    assert "period.lag_unmeasured" in said(elsewhere)


def test_a_snapshot_counts_its_subjects_on_one_day_of_each_period_and_adds_up_its_sums():
    users = spec(
        measures=[Measure(table="dw.daily", aggregation="count", label="유저")],
        dimensions=[Dimension(table="dw.daily", column="base_dt", label="월", time_grain="month")],
        period=JULY,
    )
    # July's newest day it was taken on is 07-29: one user, not 6 rows of three days.
    assert answer(users) == [(date(2026, 7, 1), 1)]
    assert "period.snapshot_last" in said(compiled(users))
    distinct = users.model_copy(
        update={
            "measures": [
                Measure(
                    table="dw.daily", aggregation="count_distinct", column="user_id", label="유저"
                )
            ]
        }
    )
    # u1 and u2; u3's guild is banned, a rule two joins away.
    assert answer(distinct) == [(date(2026, 7, 1), 2)]


def test_the_top_days_are_the_highest_ones_shown_in_time_order():
    top = spec(
        measures=[amount()],
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")
        ],
        period=JULY,
        top=Top(n=2),
    )
    assert answer(top) == [(date(2026, 7, 1), 15.0), (date(2026, 7, 29), 3.0)]
    # Without the top, every day of July is a row (§2.3): of no order, 0 up to the data's
    # newest day (7/29), and NULL after it.
    series = top.model_copy(update={"top": None})
    got = compiled(series)
    days = answer(series)
    assert got.newest_kept and [r[0].day for r in days] == list(range(1, 32))
    assert [r[1] for r in days if r[1] != 0.0] == [15.0, 3.0, None, None]


def test_the_same_spec_is_the_same_sql_its_aliases_from_one_issuer():
    asked = spec(
        measures=[amount()],
        dimensions=[BY_COUNTRY_OF_NONE],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    first, again = compiled(asked), compiled(asked)
    assert first.sql == again.sql
    for alias in ("t0", "t1", "x0", "x1"):
        assert f"AS {alias}" in first.sql


def test_what_a_plan_reads_is_what_its_sql_reads_and_explain_says_where_each_came_from():
    asked = spec(
        measures=[amount()],
        dimensions=[BY_COUNTRY_OF_NONE],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    c = compiled(asked)
    assert c.reads == {"dw.orders", "dw.users", "dw.guilds"}
    assert guard_sql(c.sql, source_columns(SHOP)) == set(c.reads)
    nodes, node = [], c.explain_json
    while node:
        nodes.append(node["node"])
        node = node.get("input")
    assert nodes == [
        "Limit",
        "Sort",
        "Project",
        "Aggregate",
        "Filter",
        "Filter",
        "Filter",
        "Filter",
        "JoinN1",
        "Scan",
    ]
    assert "d0=dw.users.guild_id <- dimensions[0]" in c.explain
    assert "m0=sum(dw.orders.amt) by dw.orders.ordered_on <- measures[0]" in c.explain
    join = next(n for n in _nodes(c.explain_json) if n["node"] == "JoinN1")
    assert join["table"] == "dw.users" and "coverage" in join["evidence"]


def _nodes(tree):
    while tree:
        yield tree
        tree = tree.get("input")


def test_each_output_is_the_sql_type_its_project_declares():
    asked = spec(
        measures=[amount(), Measure(table="dw.orders", aggregation="count", label="건수")],
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="월", time_grain="month")
        ],
        period=JULY,
    )
    c = compiled(asked)
    db = loaded(SHOP, ROWS)
    import sqlglot

    [duck] = sqlglot.transpile(c.sql, read="trino", write="duckdb")
    types = [t for _, t, *_ in db.sql(f"DESCRIBE {duck}").fetchall()]
    assert types == ["DATE", "DOUBLE", "BIGINT"]
    assert [
        o["type"]
        for o in next(n for n in _nodes(c.explain_json) if n["node"] == "Project")["outputs"]
    ] == ["DATE", "DOUBLE", "BIGINT"]


def test_a_member_s_query_is_checked_without_the_rule_they_may_not_see_and_only_it():
    from test_scope_rules import KEPT, REVENUE, WHOLE

    everyone = compile_plan(WHOLE, REVENUE, today_is=T)
    assert everyone.checked_sql == "" and "rows.hidden_rule" not in said(everyone)
    for scope in KEPT.values():
        seen = visible(WHOLE, scope)
        member = compile_plan(seen, REVENUE, today_is=T)
        assert member.sql == everyone.sql and "rows.hidden_rule" in said(member)
        assert "EXISTS" in member.sql and "EXISTS" not in member.checked_sql
        guard_sql(member.checked_sql, source_columns(seen), scope)
        with pytest.raises(Refused):
            guard_sql(member.sql, source_columns(seen), scope)


# The migration item (COMPILER-DESIGN.md §6.7): the data ends on 2026-07-29, today is
# 2026-09-27. Phase 1's model resolves relative dates against the newest data day (the
# intent prompt: "resolve relative dates ... against the newest data date ... never
# against today"): last month is June, the last 7 days end on 07-29. The plan compiler
# resolves them on the calendar, the one clock for every project (user decision
# 2026-09-27), and answers with the data's reach at the head.
@pytest.mark.parametrize(
    "relative, start, end",
    [
        ("last_month", date(2026, 8, 1), date(2026, 8, 31)),
        ("last_n_days", date(2026, 9, 20), date(2026, 9, 26)),
    ],
)
def test_last_month_and_the_last_7_days_are_found_on_the_calendar_whatever_the_data_reaches(
    relative, start, end
):
    period = RelativePeriod(relative=relative, **({"n": 7} if relative == "last_n_days" else {}))
    asked = PlanSpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")],
        period=period.model_copy(update={"column": ColumnRef(table="dw.orders", column="base_dt")}),
    )
    c = compiled(asked)
    assert (c.bound.period.start, c.bound.period.end) == (start, end)
    assert said(c)[:2] == ["period.relative", "period.no_data"]
    assert c.head[0].text.endswith(f"({start}~{end}) 기준입니다.")
    assert c.head[1].text.endswith("최신 데이터는 2026-07-29까지입니다.")
    # The figure is empty, not 0, and says why.
    assert answer(asked) == [(None,)]
    assert "empty.after_newest" in [n.code for n in c.notes]


def test_a_value_past_the_data_s_newest_day_is_empty_and_said_to_be():
    august = spec(
        measures=[amount()],
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")
        ],
        period=Period(start=date(2026, 7, 29), end=date(2026, 8, 2), column=ORDERED_ON),
    )
    c = compiled(august)
    assert "empty.after_newest" in [n.code for n in c.notes]
    total = spec(
        measures=[amount()],
        period=Period(start=date(2026, 8, 1), end=date(2026, 8, 31), column=ORDERED_ON),
    )
    got = compiled(total)
    assert answer(total) == [(None,)]
    [after] = [n for n in got.notes if n.code == "empty.after_newest"]
    assert (
        after.text == "orders의 데이터는 2026-07-29까지라, 그 뒤 기간의 값은 0이 아니라 빈칸입니다."
    )
