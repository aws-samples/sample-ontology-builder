"""What a condition on a row asks of the thing the row is of: that its rows in another table come to
so much (definition table cond.thing_rows, D62), all of them or those of one month at a time
(thing_rows.bucket, D63). As one of several conditions of which one is enough, in a complement, of
one figure alone, and in the labels of a breakdown, which put each row in the class its thing is
in. Every number here was counted by hand. Synthetic data."""

from datetime import date

import pytest
from oracle.engine import differ, execute
from oracle.interpreter import TODAY, Undefined, interpret
from test_query_semantics import column, join, snapshot, table
from test_same_rows import measured

from core.knowledge.model import MetricKnowledge
from core.query.plan import compile_plan
from core.query.spec import (
    ColumnRef,
    ConditionTree,
    Dimension,
    LabelBranch,
    Labels,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
)

HUTS, STAYS = "alp.huts", "alp.stays"
KEY = {"key_columns": ["id"], "key_verified": True}
MARCH, APRIL = 3, 4


def day(month: int, of_month: int) -> date:
    return date(2026, month, of_month)


KNOWN = snapshot(
    [
        table(
            HUTS,
            [
                column("id", "bigint", "identifier"),
                column("side", "string", "code"),
                column("built_on", "date", "time"),
            ],
            role="dimension",
            **KEY,
        ),
        table(
            STAYS,
            [
                column("id", "bigint", "identifier"),
                column("hut_id", "bigint", "identifier"),
                column("slept_on", "date", "time"),
                column("beds", "bigint", "measure"),
                column("paid", "string", "code"),
            ],
            **KEY,
        ),
    ],
    [join(STAYS, HUTS, ("hut_id", "id"))],
)
ROWS: dict[str, list[tuple]] = {
    HUTS: [
        (1, "north", day(MARCH, 5)),
        (2, "south", day(APRIL, 9)),
        (3, "north", None),
        (4, "north", day(MARCH, 1)),
        (5, "south", day(MARCH, 8)),
    ],
    STAYS: [
        # Hut 1: four stays, two of them paid, 21 beds; three in March and one in April.
        (1, 1, day(MARCH, 2), 3, "y"),
        (2, 1, day(MARCH, 9), 4, "y"),
        (3, 1, day(MARCH, 20), 5, "n"),
        (4, 1, day(APRIL, 1), 9, "n"),
        # Hut 2: three stays, one of them paid, 8 beds; one in March and two in April.
        (5, 2, day(MARCH, 5), 2, "y"),
        (6, 2, day(APRIL, 7), 6, "n"),
        (7, 2, day(APRIL, 8), None, "n"),
        # Hut 3: one stay, paid, of no day, 12 beds. Huts 4 and 5: none.
        (8, 3, None, 12, "y"),
        # Of no hut.
        (9, None, day(MARCH, 11), 8, "y"),
        (10, None, None, 1, "n"),
    ],
}

IS_PAID = {"table": STAYS, "column": "paid", "op": "=", "value": "y"}
IN_THE_SOUTH = {"table": HUTS, "column": "side", "op": "=", "value": "south"}
COUNT = {"aggregation": "count"}
PAID = {"aggregation": "count", "filters": [IS_PAID]}
BEDS = {"aggregation": "sum", "column": "beds"}
# Of a hundred stays, how many are paid.
PAID_SHARE = {
    "op": "*",
    "left": {"number": 100},
    "right": {"op": "/", "left": {"measure": 0}, "right": {"measure": 1}},
}


def of_hut(op: str, value: float, *figures: dict, formula: dict | None = None, **said) -> dict:
    """That the stays of the row's hut come to so much, over every day unless `said`."""
    having = {"aggregation": "made", "figures": [*(figures or (COUNT,))], "op": op, "value": value}
    if formula is not None:
        having["formula"] = formula
    return {"thing_rows": {"table": STAYS, "within": "ever", "having": having, **said}}


def paid_share(op: str, value: float, **said) -> dict:
    return of_hut(op, value, PAID, COUNT, formula=PAID_SHARE, **said)


def in_its_month(of: str, on: str, after: int = 0) -> dict:
    """Of the hut's stays of one month: the one `after` months after the row's own date."""
    return {
        "date": "slept_on",
        "of": {"table": of, "column": on},
        "grain": "month",
        "after": after,
        "within": "question",
    }


def tree(**node) -> ConditionTree:
    return ConditionTree.model_validate(node)


def counted(of: str, *own) -> Measure:
    return Measure(table=of, aggregation="count", label="rows", filters=[tree(**c) for c in own])


def labelled(*branches: tuple[str, dict], otherwise: str | None = None, of: str) -> Dimension:
    when = [LabelBranch(label=label, when=tree(**c)) for label, c in branches]
    return Dimension(table=of, label="class", labels=Labels(branches=when, otherwise=otherwise))


def answered(spec: QuerySpec, knowledge=KNOWN, rows=ROWS) -> dict | list:
    """What the compiled SQL answers, as the definitions do: of one breakdown by its groups, else
    its rows."""
    out = differ(knowledge, spec, rows)
    assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    found = [row.values for row in interpret(knowledge, spec, rows).rows if row.required]
    if len(spec.dimensions) == 1 and len(spec.measures) == 1:
        return dict(found)
    return sorted(found, key=str)


def left_out(spec: QuerySpec) -> str:
    """The place told where a question is left to another path: not said to be wrong, and not
    answered (plan.unplanned)."""
    out = differ(KNOWN, spec, ROWS)
    assert out.kind == "unplanned", (out.kind, out.detail, out.refusal)
    with pytest.raises(Undefined) as found:
        interpret(KNOWN, spec, ROWS)
    assert not found.value.strict
    return out.detail


def asked(of: str, *filters: dict, **more) -> QuerySpec:
    said = {"measures": [counted(of)], "filters": [tree(**c) for c in filters]} | more
    return QuerySpec(answerable=True, **said)


FEW = of_hut(">=", 2, present=False)  # fewer than two: those of none, too
CLASSES = (("few", FEW), ("good", paid_share(">=", 50)), ("poor", paid_share("<", 50)))


@pytest.mark.parametrize("otherwise", [None, "poor"])
def test_every_row_is_in_the_class_of_its_thing(otherwise):
    """Huts 3 (one stay), 4 and 5 (none) are of few stays; two of hut 1's four are paid, and one
    of hut 2's three. The two stays of no hut are in no class, not in what is left."""
    classes = CLASSES if otherwise is None else CLASSES[:2]
    of_huts = asked(HUTS, dimensions=[labelled(*classes, otherwise=otherwise, of=HUTS)])
    assert answered(of_huts) == {"few": 3, "good": 1, "poor": 1}
    of_stays = asked(STAYS, dimensions=[labelled(*classes, otherwise=otherwise, of=STAYS)])
    assert answered(of_stays) == {"few": 1, "good": 4, "poor": 3, None: 2}


def test_a_class_does_not_change_with_what_else_is_asked_of_the_rows():
    """Of the stays that were paid: hut 1 is still the one of which half are."""
    paid = {"all_of": [IS_PAID]}
    of_stays = asked(STAYS, paid, dimensions=[labelled(*CLASSES, of=STAYS)])
    assert answered(of_stays) == {"few": 1, "good": 2, "poor": 1, None: 1}


EITHER = {"any_of": [of_hut(">=", 4), of_hut(">=", 10, BEDS)]}


def test_a_thing_is_kept_by_either_of_two_numbers_of_its_rows():
    """Four stays or more: hut 1. Ten beds or more: huts 1 (21) and 3 (12)."""
    assert answered(asked(HUTS, EITHER)) == [(2,)]
    assert answered(asked(STAYS, EITHER)) == [(5,)]
    # The others: huts 2, 4 and 5; of the stays those of hut 2, and never one of no hut.
    assert answered(asked(HUTS, {"none_of": [EITHER]})) == [(3,)]
    assert answered(asked(STAYS, {"none_of": [EITHER]})) == [(3,)]


def test_a_row_shown_or_counted_by_its_own_key_is_still_of_its_thing():
    """Whose rows are asked of the two tables tell, never what the question shows: a stay listed by
    its own key is no thing of one stay."""
    stay = Dimension(table=STAYS, column="id", label="stay")
    by_class = labelled(*CLASSES, of=STAYS)
    called = {1: "good", 2: "good", 3: "good", 4: "good", 5: "poor", 6: "poor", 7: "poor"}
    called |= {8: "few", 9: None, 10: None}

    def shown(*by: Dimension, kept: tuple[dict, ...] = ()) -> set[tuple]:
        listed = asked(STAYS, *kept, measures=[], dimensions=[*by])
        return {tuple(row) for row in execute(KNOWN, listed, ROWS)[0]}

    assert shown(stay, by_class) == {*called.items()}
    assert shown(by_class) == {("few",), ("good",), ("poor",), (None,)}
    assert shown(stay, kept=(EITHER,)) == {(1,), (2,), (3,), (4,), (8,)}
    # And counted: each beside its class, and by its key.
    beside = answered(asked(STAYS, dimensions=[stay, by_class]))
    assert {*beside} == {(at, name, 1) for at, name in called.items()}
    stays = Measure(table=STAYS, aggregation="count_distinct", column="id", label="stays")
    assert answered(asked(STAYS, EITHER, measures=[stays])) == [(5,)]


def test_a_number_of_its_rows_or_a_column_of_the_row_itself():
    either = {"any_of": [IN_THE_SOUTH, of_hut(">=", 4)]}
    assert answered(asked(HUTS, either)) == [(3,)]  # 2 and 5, and 1
    assert answered(asked(STAYS, either)) == [(7,)]
    # None of the two: huts 3 and 4. Of a stay of no hut neither the one nor the other is known.
    assert answered(asked(HUTS, {"none_of": [either]})) == [(2,)]
    assert answered(asked(STAYS, {"none_of": [either]})) == [(1,)]


def test_of_one_figure_alone():
    """Beside every hut's stays, those of huts of four or more."""
    both = asked(STAYS, measures=[counted(STAYS), counted(STAYS, of_hut(">=", 4))])
    assert answered(both) == [(10, 4)]


def test_that_the_thing_has_any_row_there_or_none():
    some = {"thing_rows": {"table": STAYS, "within": "ever"}}
    assert answered(asked(HUTS, {"any_of": [some, IN_THE_SOUTH]})) == [(4,)]  # 1, 2, 3 and 5
    none = {"thing_rows": {"table": STAYS, "within": "ever", "present": False}}
    assert answered(asked(HUTS, {"any_of": [none, IN_THE_SOUTH]})) == [(3,)]  # 4, 5 and 2


BUSY = (("busy", of_hut(">=", 2, **in_its_month(STAYS, "slept_on"))),)


def test_a_thing_is_in_one_class_in_a_month_and_in_another_in_the_next():
    """Hut 1 had three stays in March and one in April, hut 2 one and then two. A stay of no day,
    or of no hut, is in neither class."""
    month = Dimension(table=STAYS, column="slept_on", label="month", time_grain="month")
    classes = labelled(*BUSY, otherwise="calm", of=STAYS)
    assert answered(asked(STAYS, dimensions=[classes])) == {"busy": 5, "calm": 2, None: 3}
    found = answered(asked(STAYS, dimensions=[month, classes]))
    assert sorted(found, key=str) == sorted(
        [
            (day(MARCH, 1), "busy", 3),
            (day(MARCH, 1), "calm", 1),
            (day(MARCH, 1), None, 1),
            (day(APRIL, 1), "busy", 2),
            (day(APRIL, 1), "calm", 1),
            (None, None, 2),
        ],
        key=str,
    )


def test_a_month_a_period_ends_inside_is_a_whole_month():
    """The stays up to 10 March: of hut 1 two, whose month has three; of hut 2 one."""
    early = Period(
        start=day(MARCH, 1), end=day(MARCH, 10), column=ColumnRef(table=STAYS, column="slept_on")
    )
    three = of_hut(">=", 3, **in_its_month(STAYS, "slept_on"))
    classes = labelled(("full", three), otherwise="not", of=STAYS)
    found = answered(asked(STAYS, period=early, time_sense="period", dimensions=[classes]))
    assert found == {"full": 2, "not": 1}


def test_the_month_after_the_rows_own():
    """Of the stays, those whose hut had two or more in the next month: hut 2's of March. Of the
    huts, by the day each was built on: 1 (March, one stay in April) and 2 (April, none in May)."""
    after = in_its_month(STAYS, "slept_on", after=1)
    assert answered(asked(STAYS, {"any_of": [of_hut(">=", 2, **after)]})) == [(1,)]
    built = in_its_month(HUTS, "built_on", after=1)
    assert answered(asked(HUTS, {"any_of": [of_hut(">=", 1, **built)]})) == [(1,)]
    # Without one: 2, 4 and 5; hut 3 was built on no known day.
    without = of_hut(">=", 1, **built, present=False)
    assert answered(asked(HUTS, {"any_of": [without]})) == [(3,)]


def test_a_period_of_the_question_is_of_the_rows_it_reads_unless_every_day_is_asked():
    """In April hut 1 had one stay and hut 2 two; over every day four and three."""
    april = Period(
        start=day(APRIL, 1), end=day(APRIL, 30), column=ColumnRef(table=STAYS, column="slept_on")
    )
    two = of_hut(">=", 2, within="question")
    said = {"period": april, "time_sense": "period"}
    assert answered(asked(STAYS, {"any_of": [two]}, **said)) == [(2,)]
    ever = of_hut(">=", 2)
    assert answered(asked(STAYS, {"any_of": [ever]}, **said)) == [(3,)]


def test_what_is_not_covered_is_said():
    ranged = of_hut(">=", 1, date="slept_on", of={"table": HUTS, "column": "built_on"})
    ranged["thing_rows"] |= {"start_days": 0, "end_days": 7, "within": "question"}
    assert left_out(asked(HUTS, {"any_of": [ranged]})) == "filters[0].any_of[0].thing_rows"
    # Among the conditions another table's rows are chosen by.
    inside = RowsIn.model_validate(
        {"table": STAYS, "within": "ever", "kept": [{"any_of": [of_hut(">=", 2)]}]}
    )
    assert left_out(asked(HUTS, rows_in=[inside])) == "rows_in[0].kept[0].any_of.0.thing_rows"


def test_a_condition_on_a_column_reads_as_it_did():
    """The leaf changes nothing beside it: the stays paid, or of more than five beds."""
    more = {"table": STAYS, "column": "beds", "op": ">", "value": "5"}
    assert answered(asked(STAYS, {"any_of": [IS_PAID, more]})) == [(7,)]


def said(spec: QuerySpec, code: str = "", knowledge=KNOWN) -> list[str]:
    """What the answer says beside its numbers, of one code or all of it."""
    notes = compile_plan(knowledge, spec, today_is=TODAY).notes
    return [n.text for n in notes if n.code == code or not code]


def test_the_answer_says_what_was_asked_of_each_rows_thing():
    assert said(asked(HUTS, EITHER)) == [
        "같은 huts의 stays에서 행 수 >= 4 또는 같은 huts의 stays에서 stays.beds 합계 >= 10인 "
        "행만 셌습니다."
    ]
    share = "100 * (stays.paid = y인 행의 행 수 / 행 수)"
    [classes, _] = said(asked(STAYS, dimensions=[labelled(*CLASSES[:2], otherwise="x", of=STAYS)]))
    assert classes == (
        "class: 행마다 처음 맞는 조건의 이름표로 나눴습니다: 같은 huts의 stays에서 행 수 < 2이면 "
        f"'few', 같은 huts의 stays에서 {share} >= 50이면 'good', 그 밖에는 'x'."
    )
    # What is no count, of those it does not come to: a thing of no rows is one of them.
    light = of_hut(">=", 10, BEDS, present=False)
    [told] = said(asked(HUTS, {"any_of": [light, IN_THE_SOUTH]}))
    assert told == (
        "같은 huts의 stays에서 stays.beds 합계 >= 10이(가) 아님 또는 huts.side = south인 "
        "행만 셌습니다."
    )
    none = {"thing_rows": {"table": STAYS, "within": "ever", "present": False}}
    some = {"thing_rows": {"table": STAYS, "within": "ever", "filters": [IS_PAID]}}
    [told] = said(asked(HUTS, {"any_of": [none, some]}))
    assert told == (
        "같은 huts의 stays에서 행 수 = 0 또는 같은 huts의 stays에서 stays.paid = y인 행의 행 수 "
        ">= 1인 행만 셌습니다."
    )


@pytest.mark.parametrize(
    ("grain", "after", "days"),
    [
        *(("day", 0, "같은 날"), ("week", 0, "같은 주"), ("month", 0, "같은 달")),
        *(("day", 3, "3일 뒤"), ("week", 1, "1주 뒤"), ("month", 2, "2달 뒤")),
    ],
)
def test_the_answer_says_which_of_the_things_days_were_read(grain, after, days):
    of = {**in_its_month(STAYS, "slept_on", after), "grain": grain}
    [told] = said(asked(STAYS, {"any_of": [of_hut(">=", 2, **of)]}))
    assert told == f"같은 huts의 {days} stays에서 행 수 >= 2인 행만 셌습니다."


NO_HUT, NO_DAY = "stays.hut_id이(가)", "stays.slept_on이(가)"


@pytest.mark.parametrize(
    ("spec", "of"),
    [
        # A row of no thing is kept by no condition on it, and that needs no word ...
        (asked(STAYS, EITHER), []),
        (asked(STAYS, measures=[counted(STAYS), counted(STAYS, EITHER)]), []),
        # ... but where those are told apart that it does not hold of.
        (asked(STAYS, {"none_of": [EITHER]}), [NO_HUT]),
        (asked(STAYS, {"any_of": [{"all_of": [FEW, IS_PAID]}, IS_PAID]}), [NO_HUT]),
        (asked(STAYS, dimensions=[labelled(*CLASSES, of=STAYS)]), [NO_HUT]),
        # A row whose own day says which of the thing's is asked may have none.
        (asked(STAYS, dimensions=[labelled(*BUSY, of=STAYS)]), [NO_HUT, NO_DAY]),
        # Every hut has its key.
        (asked(HUTS, {"none_of": [EITHER]}), []),
    ],
)
def test_a_row_of_no_thing_is_told_of_where_it_could_be_missed(spec, of):
    assert [text.split(" ")[0] for text in said(spec, "thing.unknown")] == of


def test_a_row_of_no_day_is_none_of_a_period_s():
    march = Period(
        start=day(MARCH, 1), end=day(MARCH, 31), column=ColumnRef(table=STAYS, column="slept_on")
    )
    monthly = asked(STAYS, period=march, dimensions=[labelled(*BUSY, of=STAYS)])
    assert [text.split(" ")[0] for text in said(monthly, "thing.unknown")] == [NO_HUT]


def test_a_month_the_data_ends_inside_is_told_of():
    """The stays are known up to 8 April: a month of a hut's then says less than it will."""
    tables = [
        t.model_copy(update={"newest_date": "2026-04-08"}) if t.id == STAYS else t
        for t in KNOWN.tables
    ]
    knowledge = KNOWN.model_copy(update={"tables": tables})
    on = ColumnRef(table=STAYS, column="slept_on")
    for start, end, told in (
        (day(MARCH, 1), day(MARCH, 20), []),
        (
            day(MARCH, 20),
            day(APRIL, 5),
            [
                "stays의 데이터가 2026-04-08까지라, 2026-03-01~2026-04-30 중 그 뒤의 날은 읽지 "
                "못했습니다."
            ],
        ),
    ):
        some = Period(start=start, end=end, column=on)
        spec = asked(STAYS, period=some, dimensions=[labelled(*BUSY, of=STAYS)])
        assert said(spec, "rows_in.period_partial", knowledge) == told


def test_a_complement_of_a_value_beside_one_of_a_thing_is_told_of_the_value_alone():
    both = {"none_of": [IN_THE_SOUTH, of_hut(">=", 4)]}
    assert len(said(asked(STAYS, both), "filter.tree_null")) == 1
    assert said(asked(STAYS, {"none_of": [of_hut(">=", 4)]}), "filter.tree_null") == []


def test_the_plan_says_what_is_read_beside_the_rows():
    explained = str(compile_plan(KNOWN, asked(HUTS, EITHER), today_is=TODAY).explain)
    of = "SemiJoin with alp.stays rows of the same alp.huts"
    assert (
        f"JoinThings things: [filters[0].any_of[0].thing_rows] {of}; count(*) >= 4 per subject, "
        f"[filters[0].any_of[1].thing_rows] {of}; sum(alp.stays.beds) >= 10 per subject\n"
    ) in explained
    monthly = asked(STAYS, dimensions=[labelled(*BUSY, of=STAYS)])
    assert "alp.stays.slept_on 0 months after alp.stays.slept_on; " in str(
        compile_plan(KNOWN, monthly, today_is=TODAY).explain
    )


def test_what_is_asked_of_the_same_rows_is_read_once():
    def read(spec: QuerySpec) -> int:
        return compile_plan(KNOWN, spec, today_is=TODAY).sql.count('"alp"."stays"')

    classes = labelled(*CLASSES, otherwise="x", of=STAYS)
    assert read(asked(STAYS)) == 1
    assert read(asked(STAYS, dimensions=[classes])) == 2
    assert read(asked(STAYS, EITHER, dimensions=[classes])) == 2
    # Of other rows of the thing, or of other days of it, once more.
    paid = of_hut(">=", 1, filters=[IS_PAID])
    assert read(asked(STAYS, {"any_of": [paid, *EITHER["any_of"]]})) == 3
    monthly = labelled(*BUSY, of=STAYS)
    assert read(asked(STAYS, EITHER, dimensions=[monthly])) == 3


# Which month of its thing a row asks for, where the condition leaves it to the question
# (definition table held.anew, D65).

CHORES, HELPERS = "alp.chores", "alp.helpers"
GIVEN_OUT = MetricKnowledge(
    id="given_out",
    name="given_out",
    label="chores given out",
    table=CHORES,
    aggregation="count",
    target_column=None,
    time_column="given_on",
)


def alp(*dates: str, metrics: tuple[MetricKnowledge, ...] = (), asked_too: bool = True):
    """The huts and their stays, each also asked for on a day (`asked_too`), and the chores done
    at a hut (of these `dates`), each with those who helped."""
    huts, stays = KNOWN.tables
    asked_on = [column("asked_on", "date", "time")] if asked_too else []
    chores = [
        column("id", "bigint", "identifier"),
        column("hut_id", "bigint", "identifier"),
        *(column(name, "date", "time") for name in dates),
        column("cost", "bigint", "measure"),
    ]
    helpers = [
        column("id", "bigint", "identifier"),
        column("hut_id", "bigint", "identifier"),
        column("chore_id", "bigint", "identifier"),
        column("hands", "bigint", "measure"),
    ]
    return snapshot(
        [
            huts,
            stays.model_copy(update={"columns": [*stays.columns, *asked_on]}),
            table(CHORES, chores, **KEY),
            table(HELPERS, helpers, **KEY),
        ],
        [
            join(STAYS, HUTS, ("hut_id", "id")),
            join(CHORES, HUTS, ("hut_id", "id")),
            join(HELPERS, HUTS, ("hut_id", "id")),
            join(HELPERS, CHORES, ("chore_id", "id")),
        ],
        list(metrics),
    )


ONE_DATE, TWO_DATES = alp("done_on"), alp("done_on", "given_on")
# Hut 1 is busy in March (three stays), hut 2 in April (two).
CHORES_DONE = [
    (1, 1, day(MARCH, 30), 10),
    (2, 1, day(APRIL, 2), 20),
    (3, 2, day(MARCH, 3), 40),
    (4, 2, day(APRIL, 4), 80),
    (5, None, day(APRIL, 5), 160),
    (6, 1, None, 320),
]
HAD = {
    HUTS: ROWS[HUTS],
    # Every stay was asked for in April.
    STAYS: [(*row, day(APRIL, 20)) for row in ROWS[STAYS]],
    CHORES: CHORES_DONE,
    # Those who helped, each at a hut and with one of its chores.
    HELPERS: [
        (1, 1, 1, 1),
        (2, 1, 2, 2),
        (3, 2, 3, 4),
        (4, 2, 4, 8),
        (5, 2, 4, 16),
        (6, 2, None, 32),
    ],
}
# The same chores, each given out in the other month.
GIVEN = HAD | {
    CHORES: [
        (*r[:3], day(APRIL if r[2] and r[2].month == MARCH else MARCH, 15), r[3])
        for r in CHORES_DONE
    ]
}
# Busy in a month: two stays or more; which month, the row says.
ANEW = {"date": "slept_on", "grain": "month", "after": 0, "within": "question"}
ONCE_BUSY = {"any_of": [of_hut(">=", 2, **ANEW)]}
BY_MONTH = {"label": "month", "time_grain": "month"}


def cost(*own: dict) -> Measure:
    filters = [tree(**c) for c in own]
    return Measure(table=CHORES, aggregation="sum", column="cost", label="cost", filters=filters)


def of_month(month: int, of: str, on: str, via: tuple[str, ...] = ()) -> dict:
    last = 31 if month == MARCH else 30
    named = ColumnRef(table=of, column=on, via=list(via))
    return {"period": Period(start=day(month, 1), end=day(month, last), column=named)}


def test_the_rows_a_thing_is_told_by_are_each_of_their_own_month():
    """By whichever of their dates the question reads them: the stays asked for in April, every one,
    are as busy as the month they were slept in."""
    classes = labelled(("busy", of_hut(">=", 2, **ANEW)), otherwise="calm", of=STAYS)
    named = labelled(*BUSY, otherwise="calm", of=STAYS)
    for more in ({}, of_month(APRIL, STAYS, "asked_on")):
        found = answered(asked(STAYS, dimensions=[classes], **more), ONE_DATE, HAD)
        assert found == {"busy": 5, "calm": 2, None: 3}
        assert found == answered(asked(STAYS, dimensions=[named], **more), ONE_DATE, HAD)
    assert answered(asked(STAYS, dimensions=[classes])) == {"busy": 5, "calm": 2, None: 3}


@pytest.mark.parametrize(("month", "busy", "all_of_it"), [(MARCH, 10, 50), (APRIL, 80, 260)])
def test_the_rows_of_another_table_are_of_the_month_the_question_reads_them_by(
    month, busy, all_of_it
):
    period = of_month(month, CHORES, "done_on")
    both = asked(CHORES, measures=[cost(), cost(ONCE_BUSY)], **period)
    assert answered(both, ONE_DATE, HAD) == [(all_of_it, busy)]
    assert answered(asked(CHORES, ONCE_BUSY, measures=[cost()], **period), ONE_DATE, HAD) == [
        (busy,)
    ]
    # The one date they have, named by no one.
    unnamed = {"period": period["period"].model_copy(update={"column": None})}
    assert answered(asked(CHORES, ONCE_BUSY, measures=[cost()], **unnamed), ONE_DATE, HAD) == [
        (busy,)
    ]


def test_each_month_of_a_breakdown_asks_its_own():
    month = Dimension(table=CHORES, column="done_on", **BY_MONTH)
    found = answered(asked(CHORES, ONCE_BUSY, measures=[cost()], dimensions=[month]), ONE_DATE, HAD)
    assert found == {day(MARCH, 1): 10, day(APRIL, 1): 80}


def test_a_row_may_be_of_the_day_of_the_row_it_belongs_to():
    """The hands that helped with the chores of March, and of April, at a hut busy then."""
    for month, hands in ((MARCH, 1), (APRIL, 24)):
        spec = asked(
            HELPERS,
            ONCE_BUSY,
            measures=[Measure(table=HELPERS, aggregation="sum", column="hands", label="hands")],
            **of_month(month, CHORES, "done_on"),
        )
        assert answered(spec, ONE_DATE, HAD) == [(hands,)]


def test_a_metric_s_own_date_is_the_one_its_rows_are_read_by():
    """Given out in March: chores 2, 4 and 5, and 6, given out in March and done on no known day; of
    hut 1, busy then, 2 and 6."""
    knowledge = alp("done_on", "given_on", metrics=(GIVEN_OUT,))
    march = Period(start=day(MARCH, 1), end=day(MARCH, 31))
    given = Measure(metric="given_out", label="given")
    busy = given.model_copy(update={"filters": [tree(**ONCE_BUSY)]})
    spec = asked(CHORES, measures=[given, busy], period=march)
    assert answered(spec, knowledge, GIVEN) == [(4, 2)]
    # Beside a figure of the date the question names, the rows are read by two.
    both = asked(CHORES, ONCE_BUSY, measures=[given, cost()], **of_month(MARCH, CHORES, "done_on"))
    assert differ(knowledge, both, GIVEN).kind == "unplanned"


@pytest.mark.parametrize(
    ("spec", "knowledge", "rows"),
    [
        # Of the things themselves, their day of building is of another matter.
        (asked(HUTS, ONCE_BUSY), ONE_DATE, HAD),
        (asked(HUTS, ONCE_BUSY, **of_month(MARCH, HUTS, "built_on")), ONE_DATE, HAD),
        # Of two dates and none named, of none at all.
        (asked(CHORES, ONCE_BUSY), TWO_DATES, GIVEN),
        (asked(HELPERS, ONCE_BUSY), ONE_DATE, HAD),
        # Read by one date and divided by the months of another, its own or its parent's.
        (
            asked(
                CHORES,
                ONCE_BUSY,
                dimensions=[Dimension(table=CHORES, column="given_on", **BY_MONTH)],
                **of_month(MARCH, CHORES, "done_on"),
            ),
            TWO_DATES,
            GIVEN,
        ),
        (
            asked(
                CHORES,
                ONCE_BUSY,
                dimensions=[Dimension(table=HUTS, column="built_on", **BY_MONTH)],
            ),
            ONE_DATE,
            HAD,
        ),
    ],
)
def test_whose_month_is_asked_is_never_guessed(spec, knowledge, rows):
    out = differ(knowledge, spec, rows)
    assert (out.kind, out.detail) == ("unplanned", "filters[0].any_of[0].thing_rows")


def test_two_tables_are_each_read_by_their_own_date():
    """In April: the cost of the chores at the huts busy then, and the stays there."""
    april = {"period": Period(start=day(APRIL, 1), end=day(APRIL, 30))}
    knowledge, rows = alp("done_on", asked_too=False), HAD | {STAYS: ROWS[STAYS]}
    for period in (april, of_month(APRIL, CHORES, "done_on"), of_month(APRIL, STAYS, "slept_on")):
        both = asked(CHORES, ONCE_BUSY, measures=[cost(), counted(STAYS)], **period)
        assert answered(both, knowledge, rows) == [(80, 2)]


# ---- whose each of the rows is, of two relations ------------------------------------------


def with_first(first: dict[int, int | None]) -> tuple:
    """The stays with the hut each was first given (`first`, by its id) beside the hut it was in:
    another relation to the same huts."""
    columns = [column("first_id", "bigint", "identifier")]
    tables = [
        t.model_copy(update={"columns": [*t.columns, *columns]}) if t.id == STAYS else t
        for t in KNOWN.tables
    ]
    before = join(STAYS, HUTS, ("first_id", "id")).model_copy(update={"id": "the hut before"})
    rows = ROWS | {STAYS: [(*row, first.get(row[0])) for row in ROWS[STAYS]]}
    return KNOWN.model_copy(update={"tables": tables, "joins": [*KNOWN.joins, before]}), rows


# Four were first given hut 3, and one hut 1; the rest say none.
MOVED = with_first({1: 3, 2: 3, 5: 3, 6: 3, 7: 1})


def by(name: str, at_least: int = 2, **said) -> dict:
    """That so many of the stays are of the row's hut by this one of their columns."""
    limit = of_hut(">=", at_least, subject=HUTS, **said)
    limit["thing_rows"]["having"]["by"] = {"table": STAYS, "column": name}
    return limit


def test_of_two_relations_the_rows_are_of_their_thing_by_the_one_named():
    """Huts 1 (four) and 2 (three) by where they were slept in, 3 (four) by what was given first."""
    for named, huts in (("hut_id", 2), ("first_id", 1)):
        assert answered(asked(HUTS, by(named)), *MOVED) == [(huts,)]
    either = {"any_of": [by("hut_id", 4), by("first_id")]}
    assert answered(asked(HUTS, either), *MOVED) == [(2,)]
    neither = {"none_of": [by("hut_id"), by("first_id")]}
    assert answered(asked(HUTS, neither), *MOVED) == [(2,)]  # 4 and 5
    classes = [labelled(("left", by("first_id")), otherwise="kept", of=HUTS)]
    assert answered(asked(HUTS, dimensions=classes), *MOVED) == {"left": 1, "kept": 4}
    # By the month of each hut's own building: in March hut 3 was given first to three of them.
    of_month_ = by("first_id", **in_its_month(HUTS, "built_on"))
    assert answered(asked(HUTS, {"any_of": [of_month_, IN_THE_SOUTH]}), *MOVED) == [(2,)]
    unnamed = asked(HUTS, {"any_of": [of_hut(">=", 2), IN_THE_SOUTH]})
    assert differ(MOVED[0], unnamed, MOVED[1]).refusal.startswith("rows_in.tie:")


def test_by_which_relation_the_counted_rows_themselves_are_meant_is_not_guessed():
    """The stays "of a hut that was left": of the one they were in, or of the one given first."""
    for named in ("hut_id", "first_id"):
        out = differ(MOVED[0], asked(STAYS, by(named)), MOVED[1])
        assert out.kind == "refused_both" and out.refusal.startswith("rows_in.tie:")
    # Where every stay was in the hut first given, there is one relation (same_rows).
    many = {
        HUTS: [(i, "north", None) for i in range(30)],
        STAYS: [(i, i % 30, day(MARCH, 2), 1, "y", i % 30) for i in range(75)],
    }
    known = measured(MOVED[0], many)
    assert known.same_rows
    assert answered(asked(STAYS, by("first_id", 3)), known, many) == [(45,)]
