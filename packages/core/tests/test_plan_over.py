"""A question over an inner one through the plan compiler (compiler_semantics.ko.txt,
`over.inner`): the inner query's rows, counted again."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.nodes import InnerRows, walk
from core.query.spec import (
    Condition,
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
)

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import (
    PAY_DAYS,
    PAY_ROWS,
    PAYING,
    _plain,
    _ran,
    column,
    join,
    loaded,
    snapshot,
    table,
)

PER_PAYER = InnerQuery(
    measures=[Measure(table="dw.pay", column="amt", aggregation="sum", label="결제액")],
    dimensions=[
        Dimension(table="dw.pay", column="guid", label="결제자"),
        Dimension(table="dw.pay", column="platform", label="플랫폼"),
    ],
    period=PAY_DAYS,
)


def answer(spec):
    c = compile_plan(PAYING, spec, today_is=date(2026, 9, 27))
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, PAY_ROWS), c.sql)], c


def test_the_inner_rows_are_counted_again_by_their_own_columns():
    # u1: aos 100, ios 100; u2: ios 100. By platform: aos one row, ios two.
    rows, c = answer(
        QuerySpec(
            answerable=True,
            over=PER_PAYER,
            measures=[Measure(table="over", aggregation="count", label="행")],
            dimensions=[Dimension(table="over", column="d1", label="플랫폼")],
        )
    )
    assert sorted(rows) == [("aos", 1), ("ios", 2)]
    assert [n for n in walk(c.plan) if isinstance(n, InnerRows)]
    assert "over.twice" in [n.code for n in c.notes]
    # A line on the inner figure: the rows of more than 100 are none.
    rows, _ = answer(
        QuerySpec(
            answerable=True,
            over=PER_PAYER,
            measures=[Measure(table="over", aggregation="count", label="행")],
            filters=[Condition(table="over", column="m0", op=">", value="100")],
        )
    )
    assert rows == [(0,)]


def test_a_condition_on_the_inner_rows_is_said_by_the_inner_names():
    """What the note calls the column is what the question called it, not its place (d1)."""
    payer, platform = PER_PAYER.dimensions
    month = Dimension(table="dw.pay", column="paid_on", label="달", time_grain="month")
    for by, column_, value, named in (
        (platform, "d1", "aos", "플랫폼"),
        (month, "d1", "2026-06-01", "달"),
        (platform, "m0", "100", "결제액"),
    ):
        _, c = answer(
            QuerySpec(
                answerable=True,
                over=PER_PAYER.model_copy(update={"dimensions": [payer, by]}),
                measures=[Measure(table="over", aggregation="count", label="행")],
                filters=[Condition(table="over", column=column_, op="!=", value=value)],
            )
        )
        [said] = [n for n in c.notes if n.code == "filter.null_kept"]
        assert said.params["column"].split(".")[-1] == named


def test_steps_beside_a_tree_over_inner_rows_are_left_to_another_path_not_crashed():
    from core.query.spec import ConditionTree, Funnel

    steps = Funnel.model_validate(
        {
            "table": "dw.pay",
            "subject": "guid",
            "time": "paid_on",
            "steps": [{"label": "first"}, {"label": "second"}],
        }
    )
    either = ConditionTree(
        any_of=[
            Condition(table="over", column="m0", op=">", value="100"),
            Condition(table="over", column="d1", op="=", value="aos"),
        ]
    )
    with pytest.raises(PlanRefusal) as refused:
        answer(QuerySpec(answerable=True, over=PER_PAYER, funnel=steps, filters=[either]))
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "filters[0]"}


def test_the_period_is_the_inner_query_s():
    one_day = PER_PAYER.model_copy(
        update={"period": Period(start=date(2026, 7, 3), end=date(2026, 7, 3))}
    )
    rows, c = answer(
        QuerySpec(
            answerable=True,
            over=one_day,
            measures=[Measure(table="over", column="m0", aggregation="sum", label="합")],
        )
    )
    assert rows == [(100.0,)]
    assert any(n.code == "period.range" for n in c.basis)


def test_an_inner_time_bucket_is_said_of_the_inner_query_s_breakdown():
    """The inner query's time bucket is its own breakdown (d1), not the outer one's: the
    notes read it there (it was read in the outer breakdowns, of none: a crash). Its rows
    are the days each payer paid on (empty.zero, 2026-12-08 ruling): a day a payer paid
    nothing is no row of the inner query (it was, its sum 0)."""
    per_day = PER_PAYER.model_copy(
        update={
            "dimensions": [
                Dimension(table="dw.pay", column="guid", label="결제자"),
                Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day"),
            ]
        }
    )
    # The days each of the two payers paid on (u1 on two, u2 on one): three rows; their
    # sum of amounts is 300.
    rows, _ = answer(
        QuerySpec(
            answerable=True,
            over=per_day,
            measures=[
                Measure(table="over", aggregation="count", label="행"),
                Measure(table="over", aggregation="sum", column="m0", label="합"),
            ],
        )
    )
    assert rows == [(3, 300.0)]


def test_an_inner_figure_of_gaps_is_said_by_its_label():
    from core.query.spec import Gap

    gaps = InnerQuery(
        measures=[
            Measure(
                table="dw.pay",
                aggregation="avg",
                label="결제 간격",
                gap=Gap(by="paid_on", per="guid", unit="day"),
            )
        ],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=gaps,
        measures=[Measure(table="over", aggregation="avg", column="m0", label="평균 간격")],
    )
    c = compile_plan(PAYING, spec, today_is=date(2026, 9, 27))
    [said] = [n for n in c.notes if n.code == "measure.gap"]
    assert said.params["measure"] == "결제 간격"


def test_an_outer_time_bucket_of_an_inner_value_is_a_breakdown_with_no_calendar():
    """(D9's own-time rule) Payers by the day of their last payment: the
    bucket is of a value of the inner rows, not any figure's own time, so it groups those
    rows like bins and walks no calendar: no day of 0 between or around them. Phase 1
    reads it the same way."""

    last_day = InnerQuery(
        measures=[
            Measure(table="dw.pay", column="paid_on", aggregation="max", label="마지막 결제일")
        ],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=last_day,
        measures=[Measure(table="over", aggregation="count", label="결제자 수")],
        dimensions=[Dimension(table="over", column="m0", label="마지막 결제일", time_grain="day")],
    )
    # u2 last paid on 7/1, u1 on 7/3; 7/2 is no one's last day, and no row of 0.
    rows, _ = answer(spec)
    assert sorted(rows) == [(date(2026, 7, 1), 1), (date(2026, 7, 3), 1)]


def test_a_figure_of_two_outer_ones_by_a_bucket_of_an_inner_value_walks_no_calendar_either():
    """Oracle seed 7994: with a figure of two outer ones beside them, the outer counts by
    the month of an inner date walk no calendar on either compiler, no row of 0 for a day
    no inner row is of. An inner query's result has no dated columns (D9): the bucket
    groups its rows, as without the figure."""
    from core.query.spec import Derived

    last_day = InnerQuery(
        measures=[
            Measure(table="dw.pay", column="paid_on", aggregation="max", label="마지막 결제일")
        ],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=last_day,
        measures=[
            Measure(
                table="over",
                aggregation="count",
                label="7/2 뒤",
                filters=[Condition(table="over", column="m0", op=">", value="2026-07-02")],
            ),
            Measure(table="over", aggregation="count", label="전체"),
            Measure(label="비율", derive=Derived(op="ratio", of=0, other=1)),
        ],
        dimensions=[Dimension(table="over", column="m0", label="마지막 결제일", time_grain="day")],
    )
    want = [(date(2026, 7, 1), 0, 1, 0.0), (date(2026, 7, 3), 1, 1, 1.0)]
    rows, _ = answer(spec)
    assert sorted(rows) == want


def test_a_ratio_of_two_outer_counts_over_an_inner_query_answers_as_the_definition():
    """The repeat buyers' shape: the share of the inner rows whose figure is at least k is
    planned, as phase 1 answers it. A figure of two outer ones in a group is planned as a
    table's (D20), with the interpreter's own definition beside it; one read along time
    stays unplanned."""
    from oracle.engine import differ
    from oracle.generator import RandomChooser, over_example
    from oracle.shapes import shapes_of

    from core.query.plan import PlanRefusal
    from core.query.spec import Derived

    # The first draw of the shape: a figure of two outer ones, by a group (the draws move
    # as the generator grows, so the seed is searched, not fixed).
    ex = next(
        e
        for e in (over_example(RandomChooser(seed)) for seed in range(500))
        if any(m.derive for m in e.spec.measures) and e.spec.dimensions
    )
    assert differ(ex.world.snapshot, ex.spec, ex.world.rows).kind == "match"
    planned = compile_plan(ex.world.snapshot, ex.spec, today_is=date(2026, 9, 27))
    assert shapes_of(planned) == {"derived", "over"}
    along = ex.spec.model_copy(
        update={
            "measures": [
                *ex.spec.measures[:2],
                Measure(label="직전", derive=Derived(op="previous", of=0)),
            ]
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(ex.world.snapshot, along, today_is=date(2026, 9, 27))
    assert refused.value.code == "plan.unplanned"


def test_an_outer_column_is_read_by_its_inner_position_whatever_table_is_written():
    """Definition table over.inner: d1 with no table, or with the inner one's written
    beside it, is the inner result's d1, as phase 1 read it (over_columns); a table written
    is said not read (over.table_ignored), never refused (over.column)."""

    expected = [("aos", 1), ("ios", 2)]
    for written in (None, "dw.pay"):
        spec = QuerySpec(
            answerable=True,
            over=PER_PAYER,
            measures=[Measure(table=written, aggregation="count", label="행")],
            dimensions=[Dimension(table=written or "over", column="d1", label="플랫폼")],
        )
        rows, c = answer(spec)
        assert sorted(rows) == expected
        ignored = "over.table_ignored" in [n.code for n in c.notes]
        assert ignored == (written is not None)


def test_new_subjects_by_their_first_day_are_added_up_along_the_days_their_rows_bound():
    """A golden case phase 1 answers, which the plan must not refuse: new payers by the day of
    their first payment, an inner query's, and their running total. A figure read along
    the bucket walks the calendar the inner rows bound (D20), its running total carried
    over a day no one first paid on; that day is a row, of 0, only where the question
    asks for every day (empty.zero, 2026-12-08 ruling). No note says the inner result's
    first day was not measured: its rows bound the calendar by definition."""
    first = InnerQuery(
        measures=[Measure(table="dw.pay", column="paid_on", aggregation="min", label="첫 결제일")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=first,
        measures=[
            Measure(table="over", aggregation="count", label="새 결제자"),
            Measure(label="누적", derive=Derived(op="running_total", of=0)),
        ],
        dimensions=[Dimension(table="over", column="m0", label="첫 결제일", time_grain="day")],
    )
    rows = {"dw.pay": [*PAY_ROWS["dw.pay"], (date(2026, 7, 3), "u3", "aos", 5.0)]}

    def ran(asked):
        c = compile_plan(PAYING, asked, today_is=date(2026, 9, 27))
        assert not any("재지 않아" in n.text for n in c.notes), [n.text for n in c.notes]
        return sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, rows), c.sql))

    assert ran(spec) == [(date(2026, 7, 1), 2, 2), (date(2026, 7, 3), 1, 3)]
    every = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"fill": True})]}
    )
    assert ran(every) == [
        (date(2026, 7, 1), 2, 2),
        (date(2026, 7, 2), 0, 2),
        (date(2026, 7, 3), 1, 3),
    ]


def test_a_share_of_an_inner_column_s_distinct_subjects_reads_them_one_row_each():
    """A golden case phase 1 answers, which the plan must not refuse: payers by platform,
    each of them once a platform (the inner rows are one per payer and platform), as a
    share of all. Their distinct count adds up across the platforms the outer breakdown
    keeps (D20, phase 1's _one_row_each); one it does not keep would not, and is refused."""
    inner = InnerQuery(
        measures=[Measure(table="dw.pay", aggregation="count", label="건수")],
        dimensions=[
            Dimension(table="dw.pay", column="guid", label="결제자"),
            Dimension(table="dw.pay", column="platform", label="플랫폼"),
        ],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=inner,
        measures=[
            Measure(table="over", aggregation="count_distinct", column="d0", label="결제자 수"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
        ],
        dimensions=[Dimension(table="over", column="d1", label="플랫폼")],
    )
    rows, _ = answer(spec)
    got = sorted((p, n, round(s, 4)) for p, n, s in rows)
    assert got == [("aos", 1, 0.3333), ("ios", 2, 0.6667)]
    # Not one row each by what is kept (the distinct payers of all platforms): refused.
    alone = spec.model_copy(update={"dimensions": []})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(PAYING, alone, today_is=date(2026, 9, 27))
    assert refused.value.code == "derive.not_additive"


def test_the_inner_rows_are_the_subjects_its_figures_count_of_their_own_conditions():
    """Definition table over.inner (over.population): u1 paid on aos and ios, u2 on ios. An
    inner figure of aos alone has u1 alone as its rows; two figures, of aos and of a
    platform no one paid on, have the rows either counts (u1), each its own among them; of
    aos and of ios, both payers (planned as the rows any figure counts, was
    plan.unplanned)."""
    aos, ios, web = (
        Condition(table="dw.pay", column="platform", op="=", value=v) for v in ("aos", "ios", "web")
    )

    def per_payer(*conditions):
        return InnerQuery(
            measures=[
                Measure(table="dw.pay", column="amt", aggregation="sum", label=f"f{i}", filters=[c])
                for i, c in enumerate(conditions)
            ],
            dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
            period=PAY_DAYS,
        )

    def counted(inner, *more):
        return QuerySpec(
            answerable=True,
            over=inner,
            measures=[Measure(table="over", aggregation="count", label="행"), *more],
        )

    rows, _ = answer(counted(per_payer(aos)))
    assert rows == [(1,)]
    second = Measure(table="over", column="m1", aggregation="sum", label="둘째")
    rows, c = answer(counted(per_payer(aos, web), second))
    assert rows == [(1, 0.0)]
    assert "over.population_any" in [n.code for n in c.notes]
    rows, _ = answer(counted(per_payer(aos, ios), second))
    assert rows == [(2, 200.0)]


def test_a_sense_of_time_asked_over_an_inner_query_is_read_on_its_figures():
    """The figures a question over an inner one counts are the inner query's: a sense
    stated (over the period) is read on them, as of a question of its own, and consumed
    there; the outer figures have no time (was refused as sense.no_time). A day's state
    asked of payments is refused as of the inner question alone."""
    from core.query.settle import by_sense

    def asked(sense):
        return QuerySpec(
            answerable=True,
            over=PER_PAYER,
            time_sense=sense,
            measures=[Measure(table="over", column="m0", aggregation="avg", label="1인당")],
        )

    reading = by_sense(PAYING, asked("period"))
    assert not reading.refused and reading.read == (0,)
    c = compile_plan(PAYING, reading.spec, today_is=date(2026, 9, 27), sense_read=reading.read)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, PAY_ROWS), c.sql)]
    assert rows == [(100.0,)]  # u1 aos 100 and ios 100, u2 ios 100: three payer-platforms
    assert by_sense(PAYING, asked("day_state")).code == "sense.event_period"


# ---- a label chosen by an inner code that has a name ---------------------------------------

MEMBERS = table(
    "club.members",
    [column("member_id", "string", "identifier"), column("full_name", "string", "dimension")],
    role="dimension",
    key_columns=["member_id"],
    key_verified=True,
    names={"member_id": "full_name"},
)
VISITS = table(
    "club.visits",
    [
        column("visit_id", "string", "identifier"),
        column("member_id", "string", "identifier"),
        column("site", "string", "code"),
        column("minutes", "bigint", "measure"),
    ],
    key_columns=["visit_id"],
    key_verified=True,
)
CLUB = snapshot([MEMBERS, VISITS], [join(VISITS.id, MEMBERS.id, ("member_id", "member_id"))])
CLUB_ROWS = {
    MEMBERS.id: [("m1", "Ann"), ("m2", "Bo"), ("m3", "Cho")],
    VISITS.id: [
        ("v1", "m1", "A", 10),
        ("v2", "m1", "B", 20),
        ("v3", "m2", "A", 30),
        ("v4", "m3", "B", 40),
        ("v5", None, "A", 5),
    ],
}
OLD_ONES = {"table": "over", "column": "d0", "op": "in", "value": ["m1", "m2"]}
LONG_ONES = {"table": "over", "column": "m0", "op": ">", "value": "35"}


def over_members(measures, dimensions, by=("member_id",), **more) -> QuerySpec:
    """The minutes of each member (and site), asked again."""
    minutes = {"table": VISITS.id, "column": "minutes", "aggregation": "sum", "label": "minutes"}
    keys = [{"table": VISITS.id, "column": c, "label": c} for c in by]
    asked = {"over": {"measures": [minutes], "dimensions": keys}, "measures": measures, **more}
    return QuerySpec.model_validate({"answerable": True, "dimensions": dimensions, **asked})


def labelled(when, label="old", otherwise="new") -> list[dict]:
    labels = {"branches": [{"when": when, "label": label}], "otherwise": otherwise}
    return [{"table": "over", "column": "", "label": "who", "labels": labels}]


MEMBERS_COUNTED = {"table": "over", "aggregation": "count", "label": "members"}
TOTAL = {"table": "over", "column": "m0", "aggregation": "sum", "label": "minutes"}


def answered_alike(spec: QuerySpec) -> list[tuple]:
    """The rows in the answer's order, once the interpreter counts them so."""
    told = differ(CLUB, spec, CLUB_ROWS)
    assert told.kind == "match", (told.kind, told.detail)
    c = compile_plan(CLUB, spec, today_is=date(2026, 9, 27))
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(CLUB, CLUB_ROWS), c.sql)]


def test_a_label_chosen_by_an_inner_code_is_one_group_whatever_the_code_is_named():
    """The members of a label are one row of the answer, not one for each of their names: m1
    and m2 are 2 members of 60 minutes. The name beside a code is shown where the code itself
    is asked for."""
    share = {"label": "share", "derive": {"op": "share", "of": 1}}
    asked = over_members([MEMBERS_COUNTED, TOTAL, share], labelled(OLD_ONES))
    assert sorted((*r[:3], round(r[3], 4)) for r in answered_alike(asked)) == [
        ("new", 2, 45, round(45 / 105, 4)),
        ("old", 2, 60, round(60 / 105, 4)),
    ]
    first = over_members([TOTAL], labelled(OLD_ONES), order="highest", top={"n": 1})
    assert answered_alike(first) == [("old", 60)]
    itself = over_members([TOTAL], [{"table": "over", "column": "d0", "label": "member"}])
    named = [("m1", "Ann", 30), ("m2", "Bo", 30), ("m3", "Cho", 40), (None, None, 5)]
    assert sorted(answered_alike(itself), key=str) == sorted(named, key=str)


def test_a_label_is_the_same_whichever_of_its_conditions_is_written_first():
    for either in ([OLD_ONES, LONG_ONES], [LONG_ONES, OLD_ONES]):
        rows = answered_alike(over_members([TOTAL], labelled({"any_of": either}, "a", "b")))
        assert sorted(rows) == [("a", 100), ("b", 5)]


def test_the_distinct_subjects_of_a_label_do_not_add_up_as_those_of_the_code_do():
    """m1 visited a site of each label: their 2 members and 2 are 3 members, not 4. A share of
    what does not add up is refused, as it is of a table's rows; by the site itself each inner
    row is one member's of it (D20)."""
    who = {"table": "over", "column": "d0", "aggregation": "count_distinct", "label": "who"}
    share = {"label": "share", "derive": {"op": "share", "of": 0}}
    of_site = {"table": "over", "column": "d1", "op": "in", "value": ["A", "C"]}
    both = ("member_id", "site")
    assert sorted(answered_alike(over_members([who], labelled(of_site), both))) == [
        ("new", 2),
        ("old", 2),
    ]
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(CLUB, over_members([who, share], labelled(of_site), both))
    assert refused.value.code == "derive.not_additive"
    assert differ(CLUB, over_members([who, share], labelled(of_site), both), CLUB_ROWS).kind == (
        "refused_both"
    )
    itself = [{"table": "over", "column": "d1", "label": "site"}]
    assert sorted(answered_alike(over_members([who, share], itself, both))) == [
        ("A", 2, 0.5),
        ("B", 2, 0.5),
    ]


def test_a_range_and_a_month_of_a_named_code_are_one_group_whatever_the_code_is_named():
    """A member's number has a name, and so has a day (its weekday): the numbers below 3 are one
    group, and the days of a month one."""
    members = MEMBERS.model_copy(
        update={"columns": [column("member_id", "bigint", "identifier"), MEMBERS.columns[1]]}
    )
    days = table(
        "club.days",
        [column("day", "date", "time"), column("weekday", "string", "dimension")],
        role="dimension",
        key_columns=["day"],
        key_verified=True,
        names={"day": "weekday"},
    )
    visits = VISITS.model_copy(
        update={
            "columns": [
                column("visit_id", "string", "identifier"),
                column("member_id", "bigint", "identifier"),
                column("day", "date", "time"),
                column("minutes", "bigint", "measure"),
            ]
        }
    )
    known = snapshot(
        [members, days, visits],
        [
            join(VISITS.id, MEMBERS.id, ("member_id", "member_id")),
            join(VISITS.id, "club.days", ("day", "day")),
        ],
    )
    on = [date(2026, 3, 2), date(2026, 3, 3), date(2026, 4, 1)]
    rows = {
        MEMBERS.id: [(1, "Ann"), (2, "Bo"), (3, "Cho")],
        "club.days": [(on[0], "Mon"), (on[1], "Tue"), (on[2], "Wed")],
        VISITS.id: [("v1", 1, on[0], 10), ("v2", 2, on[1], 20), ("v3", 3, on[2], 40)],
    }

    def asked(by: str, **outer) -> list[tuple]:
        dims = [{"table": "over", "column": "d0", "label": "group", **outer}]
        spec = over_members([TOTAL], dims, (by,))
        told = differ(known, spec, rows)  # ranges of an inner number: not read there yet
        assert told.kind == ("uncovered" if "bins" in outer else "match"), told.detail
        c = compile_plan(known, spec, today_is=date(2026, 9, 27))
        return sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(known, rows), c.sql))

    assert asked("member_id") == [(1, "Ann", 10), (2, "Bo", 20), (3, "Cho", 40)]
    assert asked("member_id", bins=[3]) == [("< 3", 30), ("≥ 3", 40)]
    assert asked("day") == [(on[0], "Mon", 10), (on[1], "Tue", 20), (on[2], "Wed", 40)]
    of_month = [(date(2026, 3, 1), 30), (date(2026, 4, 1), 40)]
    assert asked("day", time_grain="month") == of_month


STANDS = table(
    "club.stands",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("stand_id", "string", "identifier"),
        column("bikes", "bigint", "measure"),
    ],
    role="snapshot",
    key_columns=["base_dt", "stand_id"],
    key_verified=True,
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-05-31"},
    earliest_partition={"base_dt": "2026-02-28"},
)
# Not taken in April.
STAND_ROWS = {
    STANDS.id: [
        ("2026-02-28", "s1", 4), ("2026-03-30", "s1", 2), ("2026-03-31", "s1", 4),
        ("2026-05-31", "s1", 8), ("2026-02-28", "s2", 1), ("2026-05-31", "s2", 3),
    ]
}  # fmt: skip


@pytest.mark.parametrize(
    ("figure", "kept"),
    [("avg", [("s1", 5.0)]), ("sum", [("s1", 6.0)])],
)
def test_the_months_a_stock_was_taken_in_are_counted_inside_and_its_line_drawn_outside(
    figure, kept
):
    """The months of a daily stock are the inner question's: how many of them it was taken in is
    counted there, and looked for beside the outer rows no more than it is brought there, whatever
    else those carry (the stands no line could be drawn for)."""
    known = snapshot([STANDS])
    month = {"table": STANDS.id, "column": "base_dt", "label": "month", "time_grain": "month"}
    asked = QuerySpec.model_validate({
        "answerable": True,
        "over": {
            "measures": [
                {"table": STANDS.id, "column": "bikes", "aggregation": figure, "label": "bikes"}
            ],
            "dimensions": [
                {"table": STANDS.id, "column": "stand_id", "label": "stand"}, month,
            ],
        },
        "measures": [{"table": "over", "column": "m0", "aggregation": "avg", "label": "mean"}],
        "dimensions": [{"table": "over", "column": "d0", "label": "stand"}],
        "compare": [{"measure": 0, "op": ">", "value": 2}],
    })  # fmt: skip
    planned = compile_plan(known, asked, today_is=date(2026, 6, 2))
    rows, said = answer_rows(planned, _ran(loaded(known, STAND_ROWS), planned.sql))
    assert [tuple(_plain(v) for v in r) for r in rows] == kept
    assert planned.taken == () and said == []
    told = differ(known, asked, STAND_ROWS)
    assert told.kind == "match", (told.kind, told.detail)
    # The same months asked for themselves carry their count, beside what a line drawn on them
    # carries too, and say the one it was not taken in.
    own = asked.over.model_dump(exclude_unset=True)
    for line in ({}, {"compare": asked.compare}):
        planned = compile_plan(
            known, QuerySpec(answerable=True, **own, **line), today_is=date(2026, 6, 2)
        )
        _, said = answer_rows(planned, _ran(loaded(known, STAND_ROWS), planned.sql))
        assert len(planned.taken) == 1 and [n.code for n in said] == ["empty.snapshot_days"]
