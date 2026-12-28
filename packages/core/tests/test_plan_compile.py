"""The single-table shape through the plan compiler, run on rows: what it counts, what
it reads, what it says, and how it explains itself (query-compiler.md)."""

import sys
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from core.query.firewall import Refused, guard_sql, source_columns, visible
from core.query.plan import PlanCompiled, PlanRefusal, Unsupported, answer_rows, compile_plan
from core.query.plan.errors import PlanBug
from core.query.plan.lower_relations import COMPARED_UNKNOWN, LOOKBACK_ONLY
from core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Measure,
    Period,
    PlanSpec,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Top,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_compare_unknown import COUNTED
from test_compare_unknown import KNOWN as CLUBS
from test_compare_unknown import ROWS as CLUB_ROWS
from test_plan_resolve import SHOP, T
from test_query_semantics import _plain, _ran, column, loaded, snapshot, table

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
            Dimension(
                table="dw.orders", column="ordered_on", label="일", time_grain="day", fill=True
            )
        ],
        period=JULY,
        top=Top(n=2),
    )
    assert answer(top) == [(date(2026, 7, 1), 15.0), (date(2026, 7, 29), 3.0)]
    # Without the top, every day of July asked to fill is a row (§2.3): of no order, 0 up to
    # the data's newest day (7/29), and NULL after it.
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

    def hidden(c):
        # The rules the plan as the web draws it marks as not seen by the member.
        return [n for n in _nodes(c.explain_json) if n["node"] == "Filter" and "hidden" in n]

    everyone = compile_plan(WHOLE, REVENUE, today_is=T)
    assert everyone.checked_sql == "" and "rows.hidden_rule" not in said(everyone)
    assert hidden(everyone) == []
    for scope in KEPT.values():
        seen = visible(WHOLE, scope)
        member = compile_plan(seen, REVENUE, today_is=T)
        assert member.sql == everyone.sql and "rows.hidden_rule" in said(member)
        assert [n["hidden"] for n in hidden(member)] == [True]
        assert "EXISTS" in member.sql and "EXISTS" not in member.checked_sql
        guard_sql(member.checked_sql, source_columns(seen), scope)
        with pytest.raises(Refused):
            guard_sql(member.sql, source_columns(seen), scope)


def test_a_member_s_checked_query_keeping_a_rule_they_may_not_see_is_refused_as_a_bug(
    monkeypatch,
):
    """I11: were the query checked for a member not the plan without its hidden rules
    (here the rules left in), the plan is refused, never run."""
    from test_scope_rules import KEPT, REVENUE, WHOLE

    import core.query.plan as plan

    monkeypatch.setattr(plan, "_without_hidden", lambda p: p)
    seen = visible(WHOLE, next(iter(KEPT.values())))
    with pytest.raises(PlanBug) as refused:
        compile_plan(seen, REVENUE, today_is=T)
    assert refused.value.code == "bug.scope"
    compile_plan(WHOLE, REVENUE, today_is=T)  # nothing hidden: nothing to compare


# The migration item (query-compiler.md): the data ends on 2026-07-29, today is
# 2026-09-27. Phase 1's model resolves relative dates against the newest data day (the
# intent prompt: "resolve relative dates ... against the newest data date ... never
# against today"): last month is June, the last 7 days end on 07-29. The plan compiler
# resolves them on the calendar, the one clock for every project, and answers with the
# data's reach at the head.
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


def test_the_groups_only_the_lookback_holds_are_named_and_counted_and_none_said_without_any():
    """answer_rows: the columns carried after the answer's own say which groups the periods
    read back alone hold (the first three by name, how many); none counted, no row, nothing."""
    back = replace(
        compiled(spec(measures=[amount()])), carried=LOOKBACK_ONLY, lookback_only="2026-06-01"
    )

    def told(side):
        return [n.text for n in answer_rows(back, [[10, *side]])[1]]

    assert told(["a", "b", "c", "5"]) == [
        "a, b, c 등 5개 그룹은 질문 기간에 행이 없어 뺐습니다. "
        "기간을 2026-06-01부터로 잡으면 보입니다."
    ]
    assert told(["a", "b", None, "2"]) == [
        "a, b은(는) 질문 기간에 행이 없어 뺐습니다. 기간을 2026-06-01부터로 잡으면 보입니다."
    ]
    assert told(["a", None, None, None]) == []
    assert answer_rows(back, []) == ([], [])


def test_the_groups_not_compared_are_counted_beside_the_lookback_s_and_said_without_a_row():
    """answer_rows: a compare of figures not known carries how many groups it compared
    with nothing; with no group kept, no row carries it, said without a count."""
    both = replace(
        compiled(spec(measures=[amount()])),
        carried=(*LOOKBACK_ONLY, COMPARED_UNKNOWN),
        lookback_only="2026-06-01",
        compared=("금액", "건수"),
    )
    own, told = answer_rows(both, [[10, "a", None, None, "1", "2"]])
    assert own == [[10]]
    assert [n.text for n in told] == [
        "a은(는) 질문 기간에 행이 없어 뺐습니다. 기간을 2026-06-01부터로 잡으면 보입니다.",
        "2개 그룹은 금액, 건수 값이 없어 비교하지 않았습니다.",
    ]
    assert [n.text for n in answer_rows(both, [[10, None, None, None, "0", "0"]])[1]] == []
    assert [n.text for n in answer_rows(both, [])[1]] == [
        "조건을 만족하는 그룹이 없습니다. 값이 없는 그룹은 비교하지 않았습니다."
    ]


def test_a_compiled_plan_names_its_base_table_and_labels_its_outputs():
    c = compiled(
        spec(
            measures=[amount()],
            dimensions=[Dimension(table="dw.orders", column="status", label="상태")],
        )
    )
    assert c.base_table == "dw.orders" and c.labels == ("상태", "금액")


def test_a_column_asked_to_be_two_values_is_refused_naming_it():
    both = [
        Condition(table="dw.orders", column="status", op="=", value="OK"),
        Condition(table="dw.orders", column="status", op="=", value="CANCEL"),
    ]
    with pytest.raises(PlanRefusal) as refused:
        compiled(spec(measures=[amount()], filters=both))
    assert refused.value.code == "spec.contradiction"
    assert "status" in str(refused.value.params.get("column"))


def test_a_partition_key_s_days_no_period_can_say_are_refused_saying_how_to_write_them():
    days = Condition(table="dw.orders", column="base_dt", op="in", value=["20260701", "20260729"])
    asked = spec(measures=[amount(filters=[days])])
    # Of what happened the days are read (days.said); a day's state is of one day (D5).
    assert answer(asked) == [(18.0,)]
    tables = [
        t.model_copy(update={"role": "snapshot"}) if t.id == "dw.orders" else t for t in SHOP.tables
    ]
    with pytest.raises(Unsupported) as refused:
        compiled(asked, SHOP.model_copy(update={"tables": tables}))
    assert refused.value.code == "period.key_condition"
    # Said back to the writer of the spec: which column, and to write it as the period.
    assert refused.value.text.startswith("dw.orders.base_dt") and "period(" in refused.value.text


# The orders' data from 2026-07-02 (its first partition) to 2026-07-29 (its newest).
FROM_JULY_2 = SHOP.model_copy(
    update={
        "tables": [
            t.model_copy(update={"earliest_partition": {"base_dt": "20260702"}})
            if t.id == "dw.orders"
            else t
            for t in SHOP.tables
        ]
    }
)
ROWS_FROM_JULY_2 = {**ROWS, "dw.orders": [r for r in ROWS["dw.orders"] if r[0] >= "20260702"]}
ON_KEY = ColumnRef(table="dw.orders", column="base_dt")
NONE_PAID = Condition(table="dw.orders", column="amt", op=">", value="1000")


def _on_key(start, end, **fields):
    return spec(period=Period(start=start, end=end, column=ON_KEY), **fields)


def _by_key(grain, fill=False):
    """`fill`: every bucket of the calendar a row; unasked, the buckets of rows alone
    (empty.zero, 2026-12-08 user ruling)."""
    return [
        Dimension(table="dw.orders", column="base_dt", label="기준", time_grain=grain, fill=fill)
    ]


def _empties(c: PlanCompiled) -> list[str]:
    return [n.code for n in c.notes if n.code.startswith("empty.")]


def test_a_day_before_the_data_s_first_is_empty_and_said_from_the_first_on_0():
    july = _on_key(
        date(2026, 7, 1),
        date(2026, 7, 29),
        measures=[amount()],
        dimensions=_by_key("day", fill=True),
    )
    days = answer(july, FROM_JULY_2, ROWS_FROM_JULY_2)
    # 07-02's rows are a banned guild's and a cancelled one: 0, as each day up to the last.
    assert days[:2] == [(date(2026, 7, 1), None), (date(2026, 7, 2), 0.0)]
    assert days[-1] == (date(2026, 7, 29), 3.0) and len(days) == 29
    # Up to the newest day itself: nothing after the data is asked.
    [before] = [n for n in compiled(july, FROM_JULY_2).notes if n.code.startswith("empty.")]
    assert (
        before.text
        == "orders의 데이터는 2026-07-02부터라, 그 앞 기간의 값은 0이 아니라 빈칸입니다."
    )
    # From the first day itself, nothing before it either.
    from_first = july.model_copy(
        update={"period": july.period.model_copy(update={"start": date(2026, 7, 2)})}
    )
    assert None not in [v for _, v in answer(from_first, FROM_JULY_2, ROWS_FROM_JULY_2)]
    assert _empties(compiled(from_first, FROM_JULY_2)) == []


def test_the_bucket_the_data_starts_in_is_covered_the_one_before_it_not():
    months = _on_key(
        date(2026, 6, 1),
        date(2026, 7, 29),
        measures=[amount(filters=[NONE_PAID])],
        dimensions=_by_key("month", fill=True),
    )
    # July holds the data from its second day: a July of no such order is 0, June empty.
    assert answer(months, FROM_JULY_2, ROWS_FROM_JULY_2) == [
        (date(2026, 6, 1), None),
        (date(2026, 7, 1), 0.0),
    ]


def test_an_average_says_the_days_asked_before_and_after_the_data_hold_none():
    average = Measure(table="dw.orders", aggregation="avg", column="amt", label="평균")
    asked = _on_key(date(2026, 7, 1), date(2026, 8, 31), measures=[average])
    assert answer(asked, FROM_JULY_2, ROWS_FROM_JULY_2) == [(1.5,)]
    found = compiled(asked, FROM_JULY_2)
    # A total: its value is of the days up to the newest (period.covered_until), said once,
    # not as buckets after it; the days before the first, as before.
    assert set(_empties(found)) == {"empty.before_earliest"}
    assert [n.code for n in found.head if n.code == "period.covered_until"] == [
        "period.covered_until"
    ]


def test_a_total_is_0_where_the_period_meets_the_data_by_a_day_and_empty_where_it_misses_it():
    none_paid = [amount(filters=[NONE_PAID])]
    # From the newest day on, or up to the first day: covered by one day of data, 0.
    assert answer(_on_key(date(2026, 7, 29), date(2026, 8, 5), measures=none_paid)) == [(0.0,)]
    up_to_first = _on_key(date(2026, 6, 1), date(2026, 7, 2), measures=none_paid)
    assert answer(up_to_first, FROM_JULY_2, ROWS_FROM_JULY_2) == [(0.0,)]
    # All of it before the first day: no data to be 0 of, though its newest day is not known.
    unknown_newest = FROM_JULY_2.model_copy(
        update={
            "tables": [
                t.model_copy(update={"latest_partition": {}}) if t.id == "dw.orders" else t
                for t in FROM_JULY_2.tables
            ]
        }
    )
    june = _on_key(date(2026, 6, 1), date(2026, 6, 30), measures=none_paid)
    assert answer(june, unknown_newest, ROWS_FROM_JULY_2) == [(None,)]


def test_a_snapshot_count_reads_the_newest_day_taken_within_the_period_or_of_all_its_days():
    users = Measure(table="dw.daily", aggregation="count", label="유저")
    monthly = [Dimension(table="dw.daily", column="base_dt", label="월", time_grain="month")]
    # 07-02's three, u3 of a banned guild: two. Not 07-29's, a day after the period.
    two_days = spec(
        measures=[users],
        dimensions=monthly,
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 2)),
    )
    assert answer(two_days) == [(date(2026, 7, 1), 2)]
    # No period: the newest day of each month, 07-29's one.
    assert answer(spec(measures=[users], dimensions=monthly)) == [(date(2026, 7, 1), 1)]


def test_a_figure_of_a_table_of_no_date_keeps_its_own_conditions_and_rows_elsewhere():
    """Clubs and members, neither dated: two figures of one table, one of them conditioned
    on its own, its rows or the rows the clubs keep."""
    in_c1 = Condition(table="x.members", column="club_id", op="=", value="c1")
    big = RowsIn(
        table="x.clubs",
        subject="x.clubs",
        filters=[Condition(table="x.clubs", column="quota", op=">=", value="4")],
    )
    of_c1 = COUNTED.model_copy(update={"filters": [in_c1], "label": "c1 회원"})
    of_big = COUNTED.model_copy(update={"rows_in": [big], "label": "큰 클럽 회원"})
    # Three members, two of c1; of the clubs of a quota of 4 or more (c2, c3), m3 alone.
    for second, want in ((of_c1, (3, 2)), (of_big, (3, 1))):
        c = compile_plan(CLUBS, spec(measures=[COUNTED, second]), today_is=T)
        assert [tuple(r) for r in _ran(loaded(CLUBS, CLUB_ROWS), c.sql)] == [want]


def test_beside_a_figure_of_another_table_a_day_before_the_data_s_first_is_empty_not_0():
    """Met along the day: the logs hold 07-01, the orders start on 07-02."""
    logs = Measure(table="dw.logs", aggregation="count", label="로그")
    rows = {
        **ROWS_FROM_JULY_2,
        "dw.logs": [("2026-07-01", "2026-07-01", "u1"), ("2026-07-02", "2026-07-02", "u2")],
    }
    asked = spec(
        measures=[amount(), logs],
        dimensions=_by_key("day", fill=True),
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 3)),
    )
    assert answer(asked, FROM_JULY_2, rows) == [
        (date(2026, 7, 1), None, 1),
        (date(2026, 7, 2), 0.0, 1),
        (date(2026, 7, 3), 0.0, 0),
    ]
    assert "empty.before_earliest" in said(compiled(asked, FROM_JULY_2))


def test_a_period_wholly_before_the_data_s_first_day_is_no_data_never_0():
    """A year asked before the data begins: no data for that period (period.no_data_before),
    the figure empty, not 0 (a coverage rule reading only the newest day answered such a
    count 0)."""
    from core.knowledge.sql import coverage

    asked = spec(
        measures=[amount()],
        filters=[NONE_PAID],
        period=Period(start=date(2025, 1, 1), end=date(2025, 12, 31), column=ORDERED_ON),
    )
    assert answer(asked, FROM_JULY_2, ROWS_FROM_JULY_2) == [(None,)]
    found = compiled(asked, FROM_JULY_2)
    assert said(found)[0] == "period.no_data_before"
    [head] = [n for n in found.head if n.code == "period.no_data_before"]
    assert head.params == {"earliest": "2026-07-02", "start": "2025-01-01", "end": "2025-12-31"}
    # Wholly after the newest is as it was; reaching into the data is no "no data".
    assert coverage(date(2026, 8, 1), date(2026, 8, 2), date(2026, 7, 29), date(2026, 7, 2)) == (
        "period.no_data",
        {"newest": "2026-07-29", "start": "2026-08-01", "end": "2026-08-02"},
    )
    assert coverage(date(2026, 6, 1), date(2026, 7, 2), date(2026, 7, 29), date(2026, 7, 2)) is None
    assert coverage(date(2026, 6, 1), date(2026, 6, 30), None, None) is None


def test_days_along_time_wholly_before_the_data_say_no_data_once():
    """Along time, a period wholly before the first day is said once, as no data
    (period.no_data_before), not again as its buckets before the first day; one reaching
    into the data says those buckets (empty.before_earliest)."""
    june = _on_key(
        date(2026, 6, 1), date(2026, 6, 3), measures=[amount()], dimensions=_by_key("day")
    )
    found = compiled(june, FROM_JULY_2)
    assert [n.code for n in found.head] == ["period.no_data_before"]
    assert _empties(found) == []
    into = _on_key(
        date(2026, 6, 30), date(2026, 7, 3), measures=[amount()], dimensions=_by_key("day")
    )
    assert "period.no_data_before" not in said(compiled(into, FROM_JULY_2))
    assert _empties(compiled(into, FROM_JULY_2)) == ["empty.before_earliest"]


def test_the_day_read_back_before_the_data_s_first_is_empty_and_said():
    before = Measure(label="전일", derive=Derived(op="previous", of=0))
    asked = _on_key(
        date(2026, 7, 2),
        date(2026, 7, 4),
        measures=[amount(), before],
        dimensions=_by_key("day", fill=True),
    )
    assert answer(asked, FROM_JULY_2, ROWS_FROM_JULY_2) == [
        (date(2026, 7, 2), 0.0, None),
        (date(2026, 7, 3), 0.0, 0.0),
        (date(2026, 7, 4), 0.0, 0.0),
    ]
    assert _empties(compiled(asked, FROM_JULY_2)) == ["empty.before_earliest"]


def test_a_sum_of_no_column_is_refused_as_the_plan_s_bug_not_typed():
    """resolve refuses a sum, an average, a min or a max of no column
    (measure.needs_column); one reaching the plan anyway is its bug, in every runtime."""
    from test_plan_resolve import bound

    from core.query.plan.single import plan_single

    asked = bound(spec(measures=[amount()]))
    lost = replace(asked, measures=tuple(replace(m, target=None) for m in asked.measures))
    with pytest.raises(PlanBug) as refused:
        plan_single(lost)
    assert refused.value.code == "bug.no_target" and "금액" in refused.value.text


def test_a_group_of_no_date_is_empty_for_a_figure_of_none_of_its_rows_not_0():
    """A row of no order date is in no day, and a user of no signup in no month: a figure
    with none of its rows there is not 0 of any period, but empty (§2.3, Empty.dated)."""
    undated = {**ROWS, "dw.orders": [*ROWS["dw.orders"], ("20260729", None, None, "u1", "OK", 4.0)]}
    big = amount(filters=[NONE_PAID]).model_copy(update={"label": "큰 금액"})
    by_day = [Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")]
    days = answer(spec(measures=[amount(), big], dimensions=by_day), rows=undated)
    assert days[-2:] == [(date(2026, 7, 29), 3.0, 0.0), (None, 4.0, None)]
    by_signup = [
        Dimension(table="dw.users", column="signup_on", label="가입월", time_grain="month")
    ]
    july = JULY.model_copy(update={"column": ORDERED_ON})
    months = answer(spec(measures=[amount(), big], dimensions=by_signup, period=july), rows=undated)
    # The order of no user is of no signup month.
    assert months == [
        (date(2026, 1, 1), 10.0, 0.0),
        (date(2026, 6, 1), 6.0, 0.0),
        (None, 2.0, None),
    ]


SCORES = table(
    "x.scores",
    [
        column("player_id", "string", "identifier"),
        column("big", "int", "measure"),
        column("mid", "smallint", "measure"),
        column("small", "tinyint", "measure"),
    ],
    grain_columns=["player_id"],
    key_columns=["player_id"],
    key_verified=True,
)


def test_a_sum_of_small_integers_is_whole_and_past_their_range_an_average_not_whole():
    scored = snapshot([SCORES], [])
    rows = {"x.scores": [("p1", 2_000_000_000, 30_000, 100), ("p2", 2_000_000_001, 30_000, 101)]}
    figures = [
        *(
            Measure(table="x.scores", aggregation="sum", column=c, label=c)
            for c in ("big", "mid", "small")
        ),
        Measure(table="x.scores", aggregation="avg", column="small", label="평균"),
        Measure(table="x.scores", aggregation="count", column="player_id", label="수"),
    ]
    c = compiled(spec(measures=figures), scored)
    # Each sum past what its column's type holds; the average of 100 and 101 is 100.5.
    assert answer(spec(measures=figures), scored, rows) == [(4_000_000_001, 60_000, 201, 100.5, 2)]
    [shown] = [n for n in _nodes(c.explain_json) if n["node"] == "Project"]
    assert [o["type"] for o in shown["outputs"]] == ["BIGINT"] * 3 + ["DOUBLE", "BIGINT"]


@pytest.mark.parametrize(
    "dimensions, said",
    [
        (lambda: _by_key("day"), "empty.after_newest"),
        (lambda: [], "period.covered_until"),
        (
            lambda: [Dimension(table="dw.orders", column="status", label="상태")],
            "period.covered_until",
        ),
    ],
    ids=["along time", "a total", "a total of each group"],
)
def test_a_period_past_the_data_s_newest_day_is_said_once_by_the_answer_s_time_axis(
    dimensions, said
):
    """The newest day before the period's end, said once: along time, by
    the buckets after it, blank, not 0; a total (a group's too), by the days its value is
    of. Never both, and never neither."""
    asked = _on_key(
        date(2026, 7, 1), date(2026, 8, 31), measures=[amount()], dimensions=dimensions()
    )
    found = compiled(asked)
    codes = [n.code for n in [*found.head, *found.notes]]
    cover = [c for c in codes if c in ("empty.after_newest", "period.covered_until")]
    assert cover == [said]


# Days on a time-of-day column (definition table filter, §2.3): whole days, as a period
# reads them.
SEEN = "dw.seen"
SEEN_KNOWN = snapshot(
    [
        table(
            SEEN,
            [column("device_id", "string", "identifier"), column("seen_at", "timestamp", "time")],
        )
    ]
)
SEEN_ROWS = {
    SEEN: [
        ("a", datetime(2026, 9, 29, 23, 59)),
        ("b", datetime(2026, 9, 30, 0, 0)),
        ("c", datetime(2026, 9, 30, 18, 30)),  # the last day's evening: BETWEEN left it out
        ("d", datetime(2026, 10, 1, 0, 0)),
    ]
}


def _seen(op: str, value) -> list[tuple]:
    asked = spec(
        measures=[Measure(table=SEEN, aggregation="count", label="n")],
        filters=[Condition(table=SEEN, column="seen_at", op=op, value=value)],
    )
    return answer(asked, SEEN_KNOWN, SEEN_ROWS)


@pytest.mark.parametrize(
    ("op", "value", "n"),
    [
        ("between", ["2026-09-01", "2026-09-30"], 3),  # a, b, c: all of the 30th
        ("<=", "2026-09-30", 3),
        (">", "2026-09-29", 3),  # b, c, d: from the 30th
        ("=", "2026-09-30", 2),  # b, c: every instant of the day
        ("in", ["2026-09-29", "2026-10-01"], 2),  # a, d
        ("!=", "2026-09-30", 2),  # a, d
        ("<", "2026-09-30", 1),
        (">=", "2026-09-30", 3),
        # A value with a time of day is the instant it says.
        ("between", ["2026-09-01 00:00:00", "2026-09-30 00:00:00"], 2),
        ("<=", "2026-09-30 12:00:00", 2),
    ],
)  # fmt: skip
def test_days_on_a_timestamp_column_are_whole_days_never_their_midnight(op, value, n):
    assert _seen(op, value) == [(n,)]


# A period's last day is the period's on a date and on a timestamp column alike: the end
# bound of a timestamp is the next day's midnight, as a literal ("2024년" written as
# < CAST('2024-12-31 00:00:00') + INTERVAL '1' DAY was taken, by the read and by anyone
# reading the SQL, for an end before the 31st).
PLACED = "dw.placed"
PLACED_KNOWN = snapshot(
    [
        table(
            PLACED,
            [
                column("order_id", "string", "identifier"),
                column("placed_at", "timestamp", "time"),
                column("placed_on", "date", "time"),
            ],
        )
    ]
)
GRAIN_SPANS = {
    "day": (date(2024, 12, 31), date(2024, 12, 31)),
    "week": (date(2024, 12, 30), date(2025, 1, 5)),
    "month": (date(2024, 12, 1), date(2024, 12, 31)),
    "year": (date(2024, 1, 1), date(2024, 12, 31)),
}


@pytest.mark.parametrize("grain", sorted(GRAIN_SPANS))
@pytest.mark.parametrize("on", ["placed_at", "placed_on"])
def test_a_period_holds_its_first_and_last_day_whole_on_every_grain(grain, on):
    from datetime import timedelta

    from core.query.read import answer_read

    start, end = GRAIN_SPANS[grain]
    after = end + timedelta(days=1)
    rows = {
        PLACED: [
            ("before", datetime(2024, 1, 1) - timedelta(seconds=1), start - timedelta(days=1)),
            ("first", datetime.combine(start, datetime.min.time()), start),
            ("last", datetime.combine(end, datetime.max.time().replace(microsecond=0)), end),
            ("after", datetime.combine(after, datetime.min.time()), after),
        ]
    }
    asked = spec(
        measures=[Measure(table=PLACED, aggregation="count", label="n")],
        period=Period(start=start, end=end, column=ColumnRef(table=PLACED, column=on)),
    )
    c = compiled(asked, PLACED_KNOWN)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(PLACED_KNOWN, rows), c.sql)]
    assert got == [(2,)]  # the first and the last day, nothing past either
    if on == "placed_at":
        # The end said as the instant it is: the next day's midnight, no arithmetic.
        assert f"< CAST('{after} 00:00:00' AS TIMESTAMP)" in c.sql and "INTERVAL" not in c.sql
    read = answer_read(PLACED_KNOWN, c.sql, [])
    assert read is not None
    bounds = {(f.column, f.op): f.values for f in read.filters}
    if on == "placed_at":
        assert bounds[(on, ">=")] == [f"{start} 00:00:00"]
        assert bounds[(on, "<")] == [f"{after} 00:00:00"]
    else:
        assert bounds[(on, "between")] == [str(start), str(end)]


# Days on a text time column: its day as written, by its form.
TEXT_SEEN = "dw.text_seen"


def _text_seen(form_values: list[str], rows: list[tuple]):
    known = snapshot(
        [
            table(
                TEXT_SEEN,
                [
                    column("device_id", "string", "identifier"),
                    column("created", "string", "time", values=form_values),
                ],
            )
        ]
    )
    return known, {TEXT_SEEN: rows}


ISO_TIMES = [
    ("a", "2026-07-30 23:59:59"),
    ("b", "2026-07-31 00:00:00"),
    ("c", "2026-07-31 04:58:44"),  # compared as text, > '2026-07-31': left out
    ("d", "2026-08-01 00:00:00"),
]
COMPACT_TIMES = [(i, v.replace("-", "").replace(":", "").replace(" ", "")) for i, v in ISO_TIMES]


@pytest.mark.parametrize(
    ("samples", "rows"),
    [
        (["2026-07-31 04:58:44"], ISO_TIMES),
        (["20260731045844"], COMPACT_TIMES),
        ([], ISO_TIMES),  # not measured: read as either
    ],
)
@pytest.mark.parametrize(
    ("op", "value", "n"),
    [
        ("between", ["2026-07-31", "2026-07-31"], 2),
        ("=", "2026-07-31", 2),
        ("<=", "2026-07-31", 3),
        (">", "2026-07-30", 3),
        (">=", "2026-07-31", 3),
        ("<", "2026-07-31", 1),
        ("in", ["2026-07-30", "2026-08-01"], 2),
    ],
)
def test_days_on_a_text_time_column_read_its_rows_days(samples, rows, op, value, n):
    known, data = _text_seen(samples, rows)
    asked = spec(
        measures=[Measure(table=TEXT_SEEN, aggregation="count", label="n")],
        filters=[Condition(table=TEXT_SEEN, column="created", op=op, value=value)],
    )
    assert answer(asked, known, data) == [(n,)]


def test_days_on_an_iso_day_text_column_stay_a_text_comparison_that_prunes():
    known, data = _text_seen(["2026-07-31"], [("a", "2026-07-31"), ("b", "2026-08-01")])
    asked = spec(
        measures=[Measure(table=TEXT_SEEN, aggregation="count", label="n")],
        filters=[Condition(table=TEXT_SEEN, column="created", op="=", value="2026-07-31")],
    )
    assert answer(asked, known, data) == [(1,)]
    assert "\"created\" BETWEEN '2026-07-31' AND '2026-07-31'" in compiled(asked, known).sql


# A text's containment (like) is read whatever its letters' case (Synthea: '%Diabetes%'
# must find "... due to type 2 diabetes mellitus").
NOTED = "dw.conditions"
NOTED_KNOWN = snapshot(
    [
        table(
            NOTED,
            [
                column("patient", "string", "identifier"),
                column("description", "string", "attribute"),
                column("code", "string", "code"),
            ],
        )
    ]
)
NOTED_ROWS = {
    NOTED: [
        ("p1", "Diabetes mellitus type 2 (disorder)", "44054006"),
        ("p2", "Neuropathy due to type 2 diabetes mellitus (disorder)", "368581000119106"),
        ("p3", "Hypertension (disorder)", "38341003"),
        ("p4", "DIABETES (finding)", "73211009"),
    ]
}


@pytest.mark.parametrize(
    ("op", "value", "n"),
    [("like", "%Diabetes%", 3), ("like", "%diabetes%", 3), ("not like", "%diabetes%", 1)],
)
def test_a_text_containment_reads_every_case_of_its_letters(op, value, n):
    asked = spec(
        measures=[Measure(table=NOTED, aggregation="count", label="n")],
        filters=[Condition(table=NOTED, column="description", op=op, value=value)],
    )
    assert answer(asked, NOTED_KNOWN, NOTED_ROWS) == [(n,)]


def test_an_exact_code_stays_exact():
    asked = spec(
        measures=[Measure(table=NOTED, aggregation="count", label="n")],
        filters=[Condition(table=NOTED, column="description", op="=", value="diabetes (finding)")],
    )
    assert answer(asked, NOTED_KNOWN, NOTED_ROWS) == [(0,)]
