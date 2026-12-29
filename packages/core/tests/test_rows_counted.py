"""Where a spec counts the rows of a table, and what it says of them there (core.query.
rows_counted). A made-up survey, whose parcels name two desks."""

from typing import Any

import pytest
from test_query_semantics import join, snapshot
from test_repeated_rows import (
    AREAS,
    DESKS,
    MANY,
    MARKS,
    METRIC,
    PER_ASK,
    QUERIES,
    SHARE,
    SHEETS,
    SIZED,
    SURVEY,
    asked,
    by,
    count,
    held,
    ident,
    keyed,
)

from core.knowledge.model import SameRows
from core.query.plan.same_rows import reads
from core.query.rows_counted import ITSELF, Place, Relations, firm, level_of, of_table, places
from core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    Dimension,
    During,
    Funnel,
    InnerQuery,
    Measure,
    Near,
    OneRow,
    QuerySpec,
    RowsIn,
    Step,
    Window,
)

METRICS = {m.id: m for m in SURVEY.metrics}
D, X = held("state", "D"), held("state", "X")
LONG = Condition(table=SHEETS, column="pages", op=">", value="5")
HIGH = Condition(table=MARKS, column="score", op=">=", value="5")
MARKED = RowsIn(table=MARKS, filters=[HIGH], kept=[ConditionTree(none_of=[HIGH])], within="ever")


def found(spec: QuerySpec) -> list[tuple]:
    return [(p.kind, p.table, list(p.holds), p.at) for p in places(METRICS, spec)]


def test_a_figure_counts_its_rows_with_all_that_is_said_of_them():
    spec = asked(count(filters=[D]), count(MARKS), filters=[LONG], dimensions=[by(DESKS, "area")])
    assert found(spec) == [
        ("figure", SHEETS, [LONG, D], ("measures", 0)),
        ("figure", MARKS, [LONG], ("measures", 1)),
    ]


def test_a_metric_counts_with_its_own_conditions_and_what_divides_it_with_its():
    assert found(asked(METRIC)) == [("figure", SHEETS, [], ("measures", 0))]
    assert found(asked(SHARE, filters=[LONG])) == [
        ("figure", SHEETS, [LONG, X], ("measures", 0)),
        ("below", SHEETS, [LONG], ("measures", 0)),
    ]
    assert [(kind, t) for kind, t, *_ in found(asked(PER_ASK))] == [
        ("figure", SHEETS),
        ("below", QUERIES),
    ]
    named = Measure(metric="svy.all", divide_by="svy.blank", label="n")
    assert found(asked(named))[1] == ("below", SHEETS, [X], ("measures", 0))
    # Of a share the question's own divisor, not the metric's; and the conditions of the figure
    # alone are none of what divides it.
    own = Measure(metric="svy.sheets_per_ask", divide_by="svy.blank", filters=[LONG], label="n")
    assert found(asked(own)) == [
        ("figure", SHEETS, [LONG], ("measures", 0)),
        ("below", SHEETS, [X], ("measures", 0)),
    ]


def test_a_number_made_of_others_counts_no_rows():
    share = Measure(derive=Derived(op="share", of=0), label="share")
    assert found(asked(count(), share, SIZED)) == [("figure", SHEETS, [], ("measures", 0))]


def test_a_query_inside_counts_the_rows_and_the_one_outside_none():
    outer = Measure(table="over", column="m0", aggregation="avg", label="average")
    inner = InnerQuery(measures=[count()], dimensions=[by(SHEETS, "desk_id")], filters=[D])
    spec = asked(outer, over=inner)
    assert found(spec) == [("figure", SHEETS, [D], ("over", "measures", 0))]
    assert level_of(spec) == (inner, ("over",))
    assert level_of(asked(count())) == (asked(count()), ())


def test_the_values_a_query_inside_lists_are_counted_and_those_a_question_lists_are_not():
    outer = Measure(table="over", aggregation="count", label="desks")
    two = [by(SHEETS, "desk_id"), by(DESKS, "area"), by(SHEETS, "day")]
    inner = InnerQuery(measures=[], dimensions=two, filters=[D])
    assert found(asked(outer, over=inner)) == [
        ("listed", SHEETS, [D], ("over",)),
        ("listed", DESKS, [D], ("over",)),
    ]
    assert found(asked(dimensions=two, filters=[D])) == []


def test_rows_elsewhere_are_counted_wherever_things_are_kept_by_them():
    kept = ("kept", MARKS, [HIGH, ConditionTree(none_of=[HIGH])])
    figure = ("figure", DESKS, [], ("measures", 0))
    assert found(asked(AREAS, rows_in=[MARKED])) == [figure, (*kept, ("rows_in", 0))]
    own = AREAS.model_copy(update={"rows_in": [MARKED]})
    assert found(asked(own)) == [figure, (*kept, ("measures", 0, "rows_in", 0))]
    split = Dimension(table=DESKS, label="has any", rows_in=MARKED)
    assert found(asked(AREAS, dimensions=[split]))[1] == (*kept, ("dimensions", 0, "rows_in"))
    inner = InnerQuery(measures=[AREAS], dimensions=[by(DESKS, "area")], rows_in=[MARKED])
    outer = Measure(table="over", column="m0", aggregation="avg", label="average")
    assert found(asked(outer, over=inner))[1] == (*kept, ("over", "rows_in", 0))
    assert found(asked(dimensions=[by(DESKS, "area")], rows_in=[MARKED])) == [
        (*kept, ("rows_in", 0))
    ]
    many = MARKED.model_copy(update={"having": MANY})
    assert found(asked(AREAS, rows_in=[many]))[1][:3] == kept


ASKED_ON = ColumnRef(table=QUERIES, column="asked_on")
LATE = Condition(table=QUERIES, column="minutes", op=">", value="9")


@pytest.mark.parametrize(
    ("said", "table", "holds"),
    [
        (
            {
                "windows": [
                    Window(
                        column=ColumnRef(table=SHEETS, column="day"),
                        anchor=ASKED_ON,
                        anchor_pick="earliest",
                        anchor_filters=[LATE],
                        end_days=7,
                    )
                ]
            },
            QUERIES,
            [LATE],
        ),
        (
            {
                "during": During(
                    column=ColumnRef(table=SHEETS, column="day"),
                    table=QUERIES,
                    start="asked_on",
                    end="asked_on",
                    filters=[LATE],
                )
            },
            QUERIES,
            [D, LATE],
        ),
        (
            {
                "near": [
                    Near(table=SHEETS, target=DESKS, filters=[held("area", "x", DESKS)], within_m=5)
                ]
            },
            DESKS,
            [held("area", "x", DESKS)],
        ),
    ],
)
def test_rows_taken_of_a_thing_are_read_and_not_counted(said: dict[str, Any], table, holds):
    spec = asked(count(), filters=[D], **said)
    assert found(spec) == [
        ("figure", SHEETS, [D], ("measures", 0)),
        ("picked", table, holds, ()),
    ]


def test_a_date_picked_of_a_thing_is_read_and_one_its_row_names_is_no_row():
    picked = DatePoint(table=QUERIES, column="asked_on", pick="latest", filters=[LATE])
    own = DatePoint(table=SHEETS, column="day")
    days = Measure(
        table=SHEETS, aggregation="avg", between=Between(start=own, end=picked), label="days"
    )
    assert found(asked(days))[1:] == [("picked", QUERIES, [LATE], ())]
    both = days.model_copy(update={"between": Between(start=picked, end=picked)})
    assert len(found(asked(both))) == 3
    near = Window(column=ASKED_ON, anchor=ColumnRef(table=SHEETS, column="day"), end_days=7)
    assert found(asked(count(QUERIES), windows=[near])) == [
        ("figure", QUERIES, [], ("measures", 0))
    ]


def test_each_step_of_a_funnel_is_read_of_its_own_rows():
    steps = [Step(label="one", filters=[X]), Step(label="two", table=QUERIES, filters=[LATE])]
    funnel = Funnel(table=SHEETS, subject="desk_id", time="day", steps=steps)
    assert found(QuerySpec(answerable=True, funnel=funnel, filters=[D])) == [
        ("picked", SHEETS, [D, X], ()),
        ("picked", QUERIES, [D, LATE], ()),
    ]


# Parcels that name the desk they left and the desk they are for; their bags, each of a parcel.
PARCELS, BAGS = "svy.parcels", "svy.bags"
SENT, FOR = (
    join(PARCELS, DESKS, ("from_desk", "desk_id")),
    join(PARCELS, DESKS, ("to_desk", "desk_id")),
)
SENT.id, FOR.id = "sent", "for"
IN = join(BAGS, PARCELS, ("parcel_id", "parcel_id"))
POST = snapshot(
    [
        keyed(DESKS, ident("desk_id", "string"), role="dimension"),
        keyed(
            PARCELS, ident("parcel_id"), ident("from_desk", "string"), ident("to_desk", "string")
        ),
        keyed(BAGS, ident("bag_id"), ident("parcel_id")),
    ],
    [SENT, FOR, IN],
    [],
)


def desk(value: str, *via: str) -> Condition:
    return Condition(table=DESKS, column="desk_id", op="=", value=value, via=list(via))


def test_a_relation_is_named_or_is_the_only_one_there_is():
    relations = Relations(POST)
    assert relations.by(PARCELS, PARCELS) == ITSELF
    assert relations.by(PARCELS, DESKS) is None  # which of the two, nothing says
    assert relations.by(PARCELS, DESKS, ["sent"]) == {("sent",)}
    assert relations.by(BAGS, DESKS, [IN.id, "for"]) == {(IN.id, "for")}
    assert relations.by(BAGS, PARCELS) == relations.by(BAGS, PARCELS, [IN.id]) == {(IN.id,)}
    assert relations.by(DESKS, PARCELS) is None  # none goes there
    # Where the data says the two reach one row, they are one, whichever is named.
    one = SameRows(
        table=PARCELS,
        other_table=DESKS,
        paths=[["sent"], ["for"]],
        read=[reads((SENT,)), reads((FOR,))],
        rows=9,
        met=9,
    )
    both = frozenset({("sent",), ("for",)})
    relations = Relations(POST.model_copy(update={"same_rows": [one]}))
    assert relations.by(PARCELS, DESKS) == relations.by(PARCELS, DESKS, ["for"]) == both
    relations = Relations(POST)
    assert relations.by(DESKS, DESKS, ["sent"]) is None  # one that starts elsewhere


def test_what_is_said_of_a_row_is_said_of_the_one_reached_by_that_relation():
    relations = Relations(POST)
    sent, for_ = desk("d1", "sent"), desk("d2", "for")
    either = ConditionTree(any_of=[desk("d3", "sent"), desk("d4", "sent")])
    mixed = ConditionTree(any_of=[sent, for_])
    place = Place(
        "figure", PARCELS, (ConditionTree(all_of=[sent, for_]), either, mixed, desk("d5"))
    )
    [by_sent] = [relations.said_of(place, DESKS, frozenset({("sent",)}))]
    assert by_sent == [desk("d1"), ConditionTree(any_of=[desk("d3"), desk("d4")])]
    assert relations.said_of(place, DESKS, frozenset({("for",)})) == [desk("d2")]
    assert relations.said_of(place, PARCELS, ITSELF) == []
    column = {(DESKS, "desk_id")}
    assert relations.ways(place, column) == {frozenset({("sent",)}), frozenset({("for",)}), None}
    assert relations.ways(place, {(PARCELS, "parcel_id")}) == set()


def test_what_the_one_row_kept_of_each_is_picked_among_holds_of_it():
    first = OneRow(table=SHEETS, each=["desk_id"], by="day", among=[D])
    tree = ConditionTree(all_of=[LONG, ConditionTree(one_row=first)])
    assert [*firm([tree, X])] == [(LONG, ()), (D, ()), (X, ())]
    relations = Relations(SURVEY)
    [to_sheets] = [j.id for j in SURVEY.joins if (j.child_table, j.parent_table) == (MARKS, SHEETS)]
    of_its_sheet = first.model_copy(update={"via": [to_sheets]})
    place = Place("figure", MARKS, (ConditionTree(one_row=of_its_sheet),))
    assert relations.said_of(place, SHEETS, frozenset({(to_sheets,)})) == [D]
    neither = ConditionTree(none_of=[D, X])
    assert [*firm([neither])] == [(neither, ())]
    # Of the desk a parcel is for, by the way there: the one it was sent from is another.
    row = OneRow(table=DESKS, each=["desk_id"], via=["for"], among=[desk("d1")])
    place = Place("figure", PARCELS, (ConditionTree(one_row=row),))
    relations = Relations(POST)
    assert relations.said_of(place, DESKS, frozenset({("for",)})) == [desk("d1")]
    assert relations.said_of(place, DESKS, frozenset({("sent",)})) == []


def test_a_condition_is_of_one_table_or_of_several():
    assert of_table(ConditionTree(any_of=[D, LONG]), SHEETS)
    assert not of_table(ConditionTree(any_of=[D, HIGH]), SHEETS)
    assert not of_table(HIGH, SHEETS)
