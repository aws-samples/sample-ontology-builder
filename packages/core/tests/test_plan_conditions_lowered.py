"""A condition tree, a case and labels as they are bound and lowered (COMPILER-DESIGN.md
definition table cond.tree, expression.case, measure.labels): what each refusal names (the
field and the measure a person is told), the type a case's numbers take together, the joins
a case's columns need, the notes a case's conditions bring, and the SQL a tree of a group's
figures and a tree on the rows are; and a membership breakdown, which plans no tree yet,
saying which part of the question it does not read."""

import sys
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.bound import BoundFigureTree
from core.query.plan.errors import PlanBug
from core.query.plan.lower_rows import _Query, condition
from core.query.spec import Condition, ConditionTree, Dimension, Measure, MembershipBridge
from core.sqltree import Names

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_conditions import (
    BY_SITE,
    KNOWN,
    T,
    answered,
    col,
    cond,
    count,
    num,
    op,
    spec,
)
from test_plan_membership import J_BC, B, C, F, asked, changed_table, membership, ran, world

KIND_A = cond("kind", "=", "A")
# A column of another table, through a relationship that is not one.
UNREACHED = {"column": {"table": "lab.sites", "column": "capacity", "via": ["no.such.join"]}}
UNREACHED_ON = {**cond("region", "=", "north", "lab.sites"), "via": ["no.such.join"]}


def summed(expression: dict, label: str = "w") -> dict:
    return {"table": "lab.samples", "aggregation": "sum", "label": label, "expression": expression}


def case(when: dict, then: dict | None = None, otherwise: dict | None = None) -> dict:
    chosen: dict = {"branches": [{"when": when, "then": then if then is not None else num(1)}]}
    if otherwise is not None:
        chosen["otherwise"] = otherwise
    return {"case": chosen}


def compared(expression: dict, o: str = ">", **right: object) -> dict:
    return {"compared": {"expression": expression, "op": o, **right}}


def refusal(s) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as found:
        compile_plan(KNOWN, s, today_is=T)
    return found.value.code, found.value.params


def sql_of(*measures: dict, **fields: object) -> str:
    return compile_plan(KNOWN, spec(measures=list(measures), **fields), today_is=T).sql


# ======================================================================================
# A refusal inside a case or a tree names the field it is in and the measure it is of.
# ======================================================================================

AT = "measures[0].expression.case"


@pytest.mark.parametrize(
    ("expression", "field"),
    [
        (case(KIND_A, UNREACHED), f"{AT}.0.then"),
        (case(UNREACHED_ON), f"{AT}.0.when"),
        (case(KIND_A, num(1), UNREACHED), f"{AT}.else"),
        (case(compared(UNREACHED, value=1)), f"{AT}.0.when.compared"),
        (case(compared(col("hours"), other=UNREACHED)), f"{AT}.0.when.compared.other"),
        (case({"any_of": [KIND_A, UNREACHED_ON]}), f"{AT}.0.when.any_of.1"),
    ],
)
def test_a_path_not_followed_in_a_case_is_named_by_the_field_it_is_in(expression, field):
    code, params = refusal(spec(measures=[summed(expression)]))
    assert code == "path.invalid"
    assert params["field"] == field


@pytest.mark.parametrize(
    "expression",
    [
        case(KIND_A, col("kind")),
        case(KIND_A, num(1), col("kind")),
        case(compared(col("kind"), value=1)),
        case(compared(col("hours"), other=col("kind"))),
        case({"any_of": [KIND_A, compared(col("kind"), value=1)]}),
    ],
)
def test_a_column_of_no_number_in_a_case_is_refused_for_its_measure(expression):
    assert refusal(spec(measures=[summed(expression, "weight")])) == (
        "expression.not_number",
        {"measure": "weight", "column": "kind", "column_label": "kind"},
    )


def test_a_group_s_figure_in_a_case_s_condition_is_named_by_its_field():
    figure = {"figure": {"measure": 0, "op": ">", "value": 1}}
    assert refusal(spec(measures=[summed(case(figure))])) == (
        "condition.grain",
        {"field": f"{AT}.0.when"},
    )
    assert refusal(spec(measures=[summed(case({"any_of": [KIND_A, figure]}))])) == (
        "condition.grain",
        {"field": f"{AT}.0.when.any_of.1"},
    )


def test_a_case_s_condition_past_its_depth_or_nodes_is_named_by_its_field_and_limit():
    deep: dict = KIND_A
    for kind in ("any_of", "all_of", "any_of", "all_of"):
        deep = {kind: [deep, cond("hours", ">", "1")]}
    assert refusal(spec(measures=[summed(case({"none_of": [deep]}))])) == (
        "condition.too_deep",
        {"field": f"{AT}.0.when", "depth": 4},
    )
    many = {"any_of": [cond("hours", "=", str(i)) for i in range(40)]}
    assert refusal(spec(measures=[summed(case(many))])) == (
        "condition.too_many",
        {"field": f"{AT}.0.when", "nodes": 32},
    )


@pytest.mark.parametrize(
    "asked",
    [
        # A number compared past what a decimal holds, on either side, of a figure's own.
        count("n", filters=[compared(col("hours"), value=1e40)]),
        count("n", filters=[compared(num(1e40), value=1)]),
        # A case's number past it, chosen or otherwise.
        summed(case(KIND_A, num(1e40)), "n"),
        summed(case(KIND_A, num(1), num(1e40)), "n"),
    ],
)
def test_a_number_past_what_a_decimal_holds_is_refused_for_its_measure(asked):
    assert refusal(spec(measures=[asked])) == (
        "expression.too_precise",
        {"measure": "n", "scale": "38"},
    )


# ======================================================================================
# A case's numbers typed together, as Trino types a CASE's results.
# ======================================================================================


def test_a_case_of_integers_is_a_bigint_and_stays_one_times_a_decimal():
    whole = case(KIND_A, num(2), num(0))
    assert "AS BIGINT)" in sql_of(summed(whole))
    assert "DECIMAL" not in sql_of(summed(whole))
    # Integers times a column of 2 places: 2 places (an integer adds none).
    times = sql_of(summed(op("*", whole, col("dose"))))
    assert "AS DECIMAL(38, 2))" in times
    assert "DECIMAL(38, 3)" not in times


def test_a_case_of_decimals_is_a_decimal_of_their_most_places():
    sql = sql_of(summed(case(KIND_A, num(0.5), num(0.25))))
    assert sql.endswith(
        'AS DECIMAL(38, 2)) AS "m0" FROM "lab"."samples" AS t0 ORDER BY 1 DESC LIMIT 1001'
    )


def test_a_case_s_otherwise_is_typed_with_its_branches():
    sql = sql_of(summed(case(KIND_A, num(2), num(0.5))))
    assert "THEN CAST(2 AS DECIMAL(38, 1))" in sql
    assert "AS BIGINT" not in sql
    _, rows = answered(spec(measures=[summed(case(KIND_A, num(2), num(0.5)))]))
    assert [str(rows[0][0])] == ["5.5"]  # 2 + 2 for A, 0.5 for each of the other three


def test_a_case_chosen_by_numbers_compared_counts_each_row_by_them():
    s = spec(measures=[summed(case(compared(col("hours"), value=15), num(1), num(0)))])
    planned, rows = answered(s)
    assert rows == [(3,)]  # 30, 40, 20 hours
    assert 'COALESCE(t0."hours" > 15, FALSE)' in planned.sql
    other = spec(
        measures=[summed(case(compared(col("hours"), "<", other=col("dose")), num(1), num(0)))]
    )
    assert answered(other)[1] == [(4,)]  # x3 has no dose: no number compared, none


# ======================================================================================
# The columns a case reads are reached: their joins are planned.
# ======================================================================================

SITE_CAPACITY = {"column": {"table": "lab.sites", "column": "capacity"}}
NORTH = cond("region", "=", "north", "lab.sites")


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        # x1 x2 x5 are north (sites s1, s3): 3.
        (case(NORTH, num(1), num(0)), 3),
        # Each row's site's capacity: 10 + 10 + 3 + 3 + 7.
        (case(KIND_A, SITE_CAPACITY, SITE_CAPACITY), 33),
        (case(KIND_A, num(0), SITE_CAPACITY), 16),
        (case({"any_of": [NORTH, KIND_A]}, num(1), num(0)), 3),
        (case(compared(SITE_CAPACITY, ">", value=5), num(1), num(0)), 3),
        (case(compared(col("hours"), ">", other=SITE_CAPACITY), num(1), num(0)), 5),
    ],
)
def test_a_case_reading_another_table_s_columns_joins_it(expression, expected):
    planned, rows = answered(spec(measures=[summed(expression)]))
    assert rows == [(expected,)]
    assert "JOIN" in planned.sql


# ======================================================================================
# What a case's conditions and numbers bring to the notes.
# ======================================================================================


def codes(s) -> list[str]:
    return [n.code for n in compile_plan(KNOWN, s, today_is=T).notes]


def test_a_quotient_a_case_compares_or_falls_back_to_is_said_divided():
    divided = op("/", col("dose"), col("hours"))
    assert "expression.divided" in codes(
        spec(measures=[summed(case(compared(divided, value=1), num(1), num(0)))])
    )
    assert "expression.divided" in codes(spec(measures=[summed(case(KIND_A, num(1), divided))]))
    assert "expression.divided" not in codes(spec(measures=[summed(case(KIND_A, num(1), num(0)))]))


def test_a_column_s_condition_keeping_no_value_rows_out_is_said_wherever_a_tree_holds_it():
    """`kind != 'A'` keeps no row of no kind (x3): said as a filter of it alone is, inside an
    alternative, and inside a case a number compared chooses by."""
    not_a = cond("kind", "!=", "A")
    chosen = case(not_a, num(1), num(0))
    for filters in (
        [{"any_of": [not_a, cond("hours", ">", "35")]}],
        [compared(chosen, value=0)],
        [compared(op("+", chosen, num(0)), value=0)],
    ):
        assert "filter.null_kept" in codes(spec(measures=[count()], filters=filters))
    assert "filter.null_kept" not in codes(
        spec(measures=[count()], filters=[compared(case(KIND_A, num(1), num(0)), value=0)])
    )


# ======================================================================================
# A tree on the rows, lowered.
# ======================================================================================


def test_a_case_inside_numbers_compared_on_the_rows_is_lowered_with_its_conditions():
    # Weight 2 for A, else 1 (a row of no kind too), under hours / 10: x1 2 < 3, x2 1 < 1.2,
    # x3 1 < 4; not x4 (1 > 0.5) nor x5 (2 = 2).
    weight = case(KIND_A, num(2), num(1))
    s = spec(
        measures=[count()], filters=[compared(op("/", col("hours"), num(10)), ">", other=weight)]
    )
    planned, rows = answered(s)
    assert rows == [(3,)]
    assert "CASE WHEN COALESCE(t0.\"kind\" = 'A', FALSE)" in planned.sql
    flipped = spec(
        measures=[count()], filters=[compared(weight, "<", other=op("/", col("hours"), num(10)))]
    )
    assert answered(flipped)[1] == [(3,)]


def test_every_one_of_a_group_inside_an_alternative_is_all_held_by_one_row():
    # (A and over 25 hours) or C: x1, x4.
    s = spec(
        measures=[count()],
        filters=[
            {"any_of": [{"all_of": [KIND_A, cond("hours", ">", "25")]}, cond("kind", "=", "C")]}
        ],
    )
    planned, rows = answered(s)
    assert rows == [(2,)]
    assert " AND " in planned.sql


def test_a_group_s_condition_on_a_row_is_a_plan_bug_not_sql():
    with pytest.raises(PlanBug) as found:
        condition(_Query(names=Names()), BoundFigureTree("any_of", ()))
    assert found.value.code == "bug.node"
    assert found.value.params == {"node": "condition", "detail": "a BoundFigureTree on a row"}


# ======================================================================================
# A tree of a group's figures, lowered (measure.labels): s1 2 rows 42 hours, s2 2 45,
# s3 1 20.
# ======================================================================================


def group_labels(when: dict) -> list[tuple]:
    status = {
        "label": "status",
        "labels": {"branches": [{"when": when, "label": "YES"}], "otherwise": "NO"},
    }
    hours = {"table": "lab.samples", "aggregation": "sum", "column": "hours", "label": "h"}
    s = spec(measures=[count(), hours, status], dimensions=BY_SITE)
    _, rows = answered(s)
    return [(r[0], r[-1]) for r in rows]


def figure(measure: int, o: str, value: float) -> dict:
    return {"figure": {"measure": measure, "op": o, "value": value}}


def test_any_of_a_group_s_figures_labels_the_groups_one_of_them_holds():
    # Two rows, or under 25 hours: s1 and s2 by their rows, s3 by its hours.
    assert group_labels({"any_of": [figure(0, ">", 1), figure(1, "<", 25)]}) == [
        ("s1", "YES"),
        ("s2", "YES"),
        ("s3", "YES"),
    ]
    # Over 44 hours, or under 2 rows: s2 by its hours, s3 by its rows.
    assert group_labels({"any_of": [figure(1, ">", 44), figure(0, "<", 2)]}) == [
        ("s1", "NO"),
        ("s2", "YES"),
        ("s3", "YES"),
    ]


def test_none_of_a_group_s_figures_labels_the_groups_none_of_them_holds():
    assert group_labels({"none_of": [figure(0, ">", 1)]}) == [
        ("s1", "NO"),
        ("s2", "NO"),
        ("s3", "YES"),
    ]
    assert group_labels({"none_of": [{"any_of": [figure(1, ">", 44), figure(0, "<", 2)]}]}) == [
        ("s1", "YES"),
        ("s2", "NO"),
        ("s3", "NO"),
    ]


def test_every_one_of_a_group_s_figures_nested_in_an_alternative():
    # (two rows and over 44 hours) or under 25 hours: s2, s3.
    when = {"any_of": [{"all_of": [figure(0, ">", 1), figure(1, ">", 44)]}, figure(1, "<", 25)]}
    assert group_labels(when) == [("s1", "NO"), ("s2", "YES"), ("s3", "YES")]


def test_a_none_of_a_group_s_figures_is_coalesced_to_false_in_its_sql():
    status = {
        "label": "status",
        "labels": {"branches": [{"when": {"none_of": [figure(0, ">", 1)]}, "label": "YES"}]},
    }
    sql = sql_of(count(), status, dimensions=BY_SITE)
    assert "NOT COALESCE((" in sql
    assert ", FALSE)" in sql


# ======================================================================================
# A membership breakdown says which part of the question it does not read.
# ======================================================================================


def unsupported_detail(spec_asked, known=None) -> str:
    with pytest.raises(PlanRefusal) as caught:
        ran(known, spec_asked)
    assert caught.value.code == "membership.unsupported"
    return caught.value.params["detail"]


def unverified_reason(spec_asked, known=None) -> tuple[str, str]:
    with pytest.raises(PlanRefusal) as caught:
        ran(known, spec_asked)
    assert caught.value.code == "membership.unverified"
    return caught.value.params["table"], caught.value.params["reason"]


EXCLUDED_N = Condition(table=F, column="excluded", op="=", value="N")
TREE = ConditionTree(any_of=[EXCLUDED_N, Condition(table=F, column="eligible", op="=", value="Y")])


def test_a_tree_beside_a_membership_breakdown_is_refused_as_a_tree():
    assert unsupported_detail(asked(filters=[TREE])) == "condition trees"
    own = Measure(
        table=F, column="fact_id", aggregation="count_distinct", label="facts", filters=[TREE]
    )
    assert unsupported_detail(asked(measures=[own])) == "condition trees"
    # Column conditions beside it are read (a tree is what is refused).
    assert ran(spec=asked(filters=[EXCLUDED_N]))[1]


@pytest.mark.parametrize(
    ("changes", "detail"),
    [
        ({"answerable": False}, "one measure and one membership dimension are required"),
        (
            {"measures": [Measure(table=F, column="fact_id", aggregation="sum", label="n")]},
            "only a distinct canonical fact count is supported",
        ),
        (
            {
                "measures": [
                    Measure(
                        table=F,
                        column="fact_id",
                        aggregation="count_distinct",
                        label="n",
                        derive=None,
                        divide_by="facts",
                    )
                ]
            },
            "measure modifiers",
        ),
        (
            {"filters": [Condition(table=C, column="name", op="=", value="Alpha", via=[J_BC])]},
            "category conditions read through a join or a code set",
        ),
        (
            {"filters": [Condition(table=B, column="excluded", op="=", value="N")]},
            "membership table conditions",
        ),
    ],
)
def test_what_a_membership_breakdown_does_not_read_is_named(changes, detail):
    assert unsupported_detail(asked(**changes)) == detail


def test_a_membership_category_by_labels_is_a_dimension_modifier():
    labelled = Dimension(
        table=C,
        label="category",
        membership=membership(),
        labels={
            "branches": [
                {"when": Condition(table=C, column="family", op="=", value="x"), "label": "a"}
            ]
        },
    )
    assert unsupported_detail(asked(dimensions=[labelled])) == "dimension modifiers"


def test_what_a_membership_breakdown_cannot_verify_is_named_with_its_table():
    assert unverified_reason(asked(), changed_table(world(), F, source_id="")) == (
        F,
        "fact identity is not local to one SQL source",
    )
    crossed = membership(bridge=MembershipBridge(table=B, entity_join=J_BC, category_join=J_BC))
    assert unverified_reason(asked(member=crossed)) == (
        B,
        "membership relationship endpoints differ",
    )
