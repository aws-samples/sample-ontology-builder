"""Which of some columns each figure of a spec is worked out of (query/worked_out.py): one
number of several, or each by itself. Synthetic knowledge."""

import sys
from pathlib import Path

from core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    Dimension,
    Expression,
    FigureFormula,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    MeasureCompare,
    QuerySpec,
    RowsIn,
    Window,
)
from core.query.worked_out import WorkedOut, worked_out

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT

AMOUNT, WHO, KIND = (("dw.sales", c) for c in ("amt", "guid", "user_type_cd"))
SERVER = ("dw.sales", "server_cd")
PAID = Measure(table="dw.sales", aggregation="sum", column="amt", label="Paid")
PAYERS = Measure(table="dw.sales", aggregation="count_distinct", column="guid", label="Payers")
BY_KIND = Dimension(table="dw.sales", column="user_type_cd", label="Kind")
NEW = Condition(table="dw.sales", column="user_type_cd", op="=", value="NEW")


def spec(*measures: Measure, **extra) -> QuerySpec:
    return QuerySpec(answerable=True, **({"measures": [*measures], "dimensions": []} | extra))


def found(given: QuerySpec, *columns) -> dict[str, set]:
    every = worked_out(SNAPSHOT, given, frozenset(columns or (AMOUNT, WHO, KIND)))
    return {f.label: set(f.of) for f in every}


def made(label: str, **derive) -> Measure:
    return Measure(derive=Derived(**derive), label=label)


def test_each_figure_shown_by_itself_is_worked_out_of_its_own_column():
    got = worked_out(SNAPSHOT, spec(PAID, PAYERS, dimensions=[BY_KIND]), {AMOUNT, WHO, KIND})
    assert got == [
        WorkedOut("Paid", frozenset({AMOUNT})),
        WorkedOut("Payers", frozenset({WHO})),
    ]
    # Of the columns asked of alone.
    assert found(spec(PAID, PAYERS), AMOUNT) == {"Paid": {AMOUNT}, "Payers": set()}


def test_a_figure_of_a_formula_is_worked_out_of_every_column_it_reads():
    each = Expression.model_validate(
        {
            "op": "*",
            "left": {"column": "dw.sales.amt"},
            "right": {
                "case": {
                    "branches": [
                        {"when": NEW.model_dump(mode="json"), "then": {"number": 2}},
                    ],
                    "otherwise": {"number": 1},
                }
            },
        }
    )
    weighed = Measure(table="dw.sales", aggregation="sum", expression=each, label="Weighed")
    assert found(spec(weighed)) == {"Weighed": {AMOUNT, KIND}}


def test_the_rows_a_figure_reads_are_no_part_of_what_it_is_worked_out_of():
    paid_at = ColumnRef(table="dw.sales", column="payment_time")
    through = RowsIn(table="dw.sales", filters=[NEW], of=paid_at, date="base_dt")
    since = Window(
        column=paid_at,
        anchor=ColumnRef(table="dw.sales", column="base_dt"),
        end_days=7,
    )
    dates = [("dw.sales", c) for c in ("payment_time", "base_dt")]
    for kept in ({"filters": [NEW]}, {"rows_in": [through]}, {"window": since}):
        figure = PAID.model_copy(update=kept)
        assert found(spec(figure), AMOUNT, KIND, *dates) == {"Paid": {AMOUNT}}, kept
    # Nor which of the rows a date is picked from, one of the two a length of time is of.
    first = DatePoint(table="dw.sales", column="payment_time", pick="earliest", filters=[NEW])
    last = DatePoint(table="dw.sales", column="base_dt")
    lasted = Measure(
        table="dw.sales", aggregation="avg", between=Between(start=first, end=last), label="Days"
    )
    assert found(spec(lasted), AMOUNT, KIND, *dates) == {"Days": {*dates}}


def test_a_figure_made_of_others_is_worked_out_of_all_they_are():
    each = made("Per payer", op="ratio", of=0, other=1)
    formula = FigureFormula.model_validate(
        {"op": "/", "left": {"measure": 0}, "right": {"measure": 1}}
    )
    same = made("Formula", op="formula", of=0, formula=formula)
    ranked = made("Rank", op="rank", of=2, lowest=False)
    got = found(spec(PAID, PAYERS, each, same, ranked))
    assert got["Paid"] == {AMOUNT} and got["Payers"] == {WHO}
    assert got["Per payer"] == got["Formula"] == got["Rank"] == {AMOUNT, WHO}


def test_a_metric_is_worked_out_of_the_column_it_counts_and_one_over_another_of_both():
    revenue = Measure(metric="dw.sales.revenue", label="Revenue")
    payers = Measure(metric="dw.sales.payers", label="Payers")
    each = made("Each", op="ratio", of=0, other=1)
    over_payers = Measure(metric="dw.sales.revenue", divide_by="dw.sales.payers", label="Over")
    rows = ("dw.sales", "expt_yn")  # what the metric keeps its rows by is the knowledge's
    got = found(spec(revenue, payers, each, over_payers), AMOUNT, WHO, rows)
    assert got == {
        "Revenue": {AMOUNT},
        "Payers": {WHO},
        "Each": {AMOUNT, WHO},
        "Over": {AMOUNT, WHO},
    }
    # Of a metric whose column is none of those asked of, or of none the knowledge holds, none.
    unknown = Measure(metric="dw.sales.nowhere", label="Unknown")
    assert found(spec(revenue, unknown), WHO) == {"Revenue": set(), "Unknown": set()}


def test_a_figure_labelled_by_comparing_others_is_worked_out_of_them():
    more = MeasureCompare(measure=0, op=">", other=1)
    either = ConditionTree(any_of=[ConditionTree(figure=more), ConditionTree(figure=more)])
    grade = Measure(
        labels=Labels(branches=[LabelBranch(when=either, label="above")]), label="Grade"
    )
    alone = MeasureCompare(measure=0, op=">", value=3)
    size = Measure(
        labels=Labels(branches=[LabelBranch(when=ConditionTree(figure=alone), label="large")]),
        label="Size",
    )
    assert found(spec(PAID, PAYERS, grade, size)) == {
        "Paid": {AMOUNT},
        "Payers": {WHO},
        "Grade": {AMOUNT, WHO},
        "Size": {AMOUNT},
    }


def over(column: str) -> Expression:
    return Expression(column=ColumnRef(table="over", column=column))


def test_what_a_query_reads_of_the_one_inside_it_is_what_that_was_worked_out_of():
    each = made("Each", op="ratio", of=0, other=1)
    inside = InnerQuery(measures=[PAID, PAYERS, each], dimensions=[BY_KIND])
    outer = spec(
        Measure(table="over", aggregation="avg", column="m0", label="Mean paid"),
        Measure(table="over", aggregation="avg", column="m2", label="Mean each"),
        Measure(
            table="over",
            aggregation="sum",
            expression=Expression(op="-", left=over("m0"), right=over("m1")),
            label="Gap",
        ),
        Measure(table="over", aggregation="count_distinct", column="d0", label="Kinds"),
        dimensions=[Dimension(table="over", column="d0", label="By kind")],
        over=inside,
    )
    # Only the answer's own are named: the figures inside are worked out, never shown.
    assert found(outer) == {
        "Mean paid": {AMOUNT},
        "Mean each": {AMOUNT, WHO},
        "Gap": {AMOUNT, WHO},
        "Kinds": {KIND},
    }
    # What it reads of no column asked of is worked out of none.
    assert not any(found(outer, SERVER).values())


def test_a_figure_made_of_a_place_that_holds_none_is_worked_out_of_what_there_is():
    """A spec is read as its writer sent it, before anything holds its places to its figures."""
    assert found(spec(PAID, made("Off", op="ratio", of=0, other=7))) == {
        "Paid": {AMOUNT},
        "Off": {AMOUNT},
    }
