"""Conditions as a tree, a case in a number computed on each row, and labels
(compiler_semantics.ko.txt, cond.tree, expression.case, dim.labels, measure.labels): their SQL
run on
DuckDB as Trino runs it, their refusals by code, and what the answer says of them."""

import sys
from collections.abc import Callable
from dataclasses import fields, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError, create_model

from core.query.condition_coverage import dropped
from core.query.contradiction import contradiction
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.bound import (
    BoundCase,
    BoundCompare,
    BoundFigureTree,
    BoundGroupLabel,
    BoundTree,
)
from core.query.plan.check import check_i1
from core.query.plan.derived import made_after, plan_derived
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import (
    Beside,
    Compared,
    FigureTree,
    Filter,
    GrainKey,
    GroupLabels,
    Labelled,
    Part,
    TimedAgg,
    TimelessAgg,
    Trim,
    read_paths,
    walk,
)
from core.query.plan.resolve import resolve
from core.query.plan.single import plan_single
from core.query.spec import (
    CONDITION_DEPTH,
    CONDITION_NODES,
    ColumnRef,
    ConditionTree,
    QuerySpec,
    column_leaves,
    required,
    tree_shape,
    with_columns,
)

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
SAMPLES = table(
    "lab.samples",
    [
        column("sample_id", "string", "identifier"),
        column("kind", "string", "code", values=["A", "B", "C"]),
        column("hours", "bigint", "measure"),
        column("dose", "decimal(6,2)", "measure"),
        column("ratio", "double", "measure"),
        column("site_id", "string", "identifier"),
    ],
    key_columns=["sample_id"],
    key_verified=True,
)
SITES = table(
    "lab.sites",
    [
        column("site_id", "string", "identifier"),
        column("region", "string", "code", values=["north", "south"]),
        column("capacity", "bigint", "measure"),
    ],
    role="dimension",
    key_columns=["site_id"],
    key_verified=True,
)
KNOWN = snapshot([SAMPLES, SITES], [join("lab.samples", "lab.sites", ("site_id", "site_id"))])
ROWS = {
    "lab.samples": [
        ("x1", "A", 30, Decimal("90.00"), 0.1, "s1"),
        ("x2", "B", 12, Decimal("18.00"), 0.5, "s1"),
        ("x3", None, 40, None, None, "s2"),
        ("x4", "C", 5, Decimal("150.00"), 0.0, "s2"),
        ("x5", "A", 20, Decimal("36.00"), 0.2, "s3"),
    ],
    "lab.sites": [("s1", "north", 10), ("s2", "south", 3), ("s3", "north", 7)],
}


def cond(column: str, op: str, value: object = "", table_id: str = "lab.samples") -> dict:
    return {"table": table_id, "column": column, "op": op, "value": value}


def col(name: str) -> dict:
    return {"column": {"table": "lab.samples", "column": name}}


def num(value: float) -> dict:
    return {"number": value}


def op(o: str, left: dict, right: dict) -> dict:
    return {"op": o, "left": left, "right": right}


def count(label: str = "n", **extra: object) -> dict:
    return {"table": "lab.samples", "aggregation": "count", "label": label, **extra}


def spec(**fields: object) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, **fields})


def answered(s: QuerySpec, rows: dict = ROWS):
    """The answer, and that the interpreter (tests/oracle) counts it alike from the spec."""
    planned = compile_plan(KNOWN, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, rows), planned.sql))
    counted = differ(KNOWN, s, rows)
    assert counted.kind == "match", (counted.kind, counted.detail)
    return planned, [tuple(r) for r in got]


def refused(s: QuerySpec) -> str:
    with pytest.raises(PlanRefusal) as found:
        compile_plan(KNOWN, s, today_is=T)
    return found.value.code


# (1 - dose / 180) * (1 - ratio): x1 0.45, x2 0.45, x3 none, x4 0.1666…, x5 0.64.
SCORE = op("*", op("-", num(1), op("/", col("dose"), num(180))), op("-", num(1), col("ratio")))


def test_an_alternative_across_two_columns_keeps_the_rows_either_holds():
    s = spec(
        measures=[count()],
        filters=[{"any_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]}],
    )
    planned, rows = answered(s)
    assert rows == [(2,)]  # x2 (B) and x4 (5 hours)
    assert " OR " in planned.sql
    assert any("또는" in n.text for n in planned.notes)


def test_an_alternative_beside_a_condition_is_both_kept_by_every_row():
    s = spec(
        measures=[count()],
        filters=[
            {"any_of": [cond("kind", "=", "B"), cond("hours", "<", "25")]},
            cond("region", "=", "north", "lab.sites"),
        ],
    )
    assert answered(s)[1] == [(2,)]  # x2, x5 (north); x4 is south


def test_a_number_computed_on_each_row_compared_counts_the_rows_above_it():
    s = spec(
        measures=[count()],
        filters=[{"compared": {"expression": SCORE, "op": ">", "value": 0.5}}],
    )
    assert answered(s)[1] == [(1,)]  # x5 only; x3 has no number and is no row of it


def test_numbers_compared_with_not_equal_keep_no_row_of_no_number():
    s = spec(
        measures=[count()],
        filters=[{"compared": {"expression": col("dose"), "op": "!=", "value": 90}}],
    )
    assert answered(s)[1] == [(3,)]  # x2, x4, x5: x3 has no dose


def test_two_numbers_computed_on_each_row_compared():
    s = spec(
        measures=[count()],
        filters=[
            {
                "compared": {
                    "expression": col("hours"),
                    "op": ">",
                    "other": op("*", col("ratio"), num(100)),
                }
            }
        ],
    )
    assert answered(s)[1] == [(2,)]  # x1 30>10, x4 5>0; x5 20=20, x2 12<50, x3 none


def test_none_of_is_the_complement_its_rows_of_no_value_in():
    s = spec(measures=[count()], filters=[{"none_of": [cond("kind", "=", "A")]}])
    assert answered(s)[1] == [(3,)]  # x2, x3 (no kind), x4
    both = spec(
        measures=[count()],
        filters=[{"none_of": [cond("kind", "=", "A"), cond("hours", ">", "35")]}],
    )
    planned, rows = answered(both)
    assert rows == [(2,)]  # x2, x4
    assert any(n.code == "filter.tree_null" for n in planned.notes)


def test_an_all_of_at_the_top_is_its_conditions_each_its_own():
    tree = spec(
        measures=[count()],
        filters=[{"all_of": [cond("kind", "=", "A"), cond("hours", ">", "25")]}],
    )
    flat = spec(measures=[count()], filters=[cond("kind", "=", "A"), cond("hours", ">", "25")])
    assert answered(tree)[1] == answered(flat)[1] == [(1,)]
    assert compile_plan(KNOWN, tree, today_is=T).sql == compile_plan(KNOWN, flat, today_is=T).sql


def test_a_figure_s_own_tree_stays_inside_its_aggregate():
    s = spec(
        measures=[
            count("all"),
            count(
                "either", filters=[{"any_of": [cond("kind", "=", "C"), cond("hours", ">", "35")]}]
            ),
        ],
    )
    planned, rows = answered(s)
    assert rows == [(5, 2)]  # x3 (40 hours), x4 (C)
    assert any(n.code == "measure.filter_tree" for n in planned.notes)


def test_a_case_chooses_each_row_s_number_by_its_conditions_in_order():
    weight = {
        "case": {
            "branches": [
                {
                    "when": {"any_of": [cond("hours", ">", "25"), cond("kind", "=", "C")]},
                    "then": num(0.5),
                },
                {"when": cond("kind", "=", "B"), "then": num(0.8)},
            ],
            "otherwise": num(1),
        }
    }
    s = spec(
        measures=[
            {"table": "lab.samples", "aggregation": "sum", "label": "w", "expression": weight}
        ]
    )
    planned, rows = answered(s)
    # x1 0.5, x2 0.8, x3 0.5 (40 hours), x4 0.5 (C), x5 1: 3.3, exact.
    assert rows == [(Decimal("3.3"),)]
    assert "DECIMAL(38, 1)" in planned.sql
    assert any(n.code == "expression.case" for n in planned.notes)


def test_a_case_of_integers_stays_whole_and_one_of_a_double_is_a_double():
    whole = {
        "case": {
            "branches": [{"when": cond("kind", "=", "A"), "then": num(2)}],
            "otherwise": num(0),
        }
    }
    s = spec(
        measures=[{"table": "lab.samples", "aggregation": "sum", "label": "w", "expression": whole}]
    )
    assert answered(s)[1] == [(4,)]
    double = {"case": {"branches": [{"when": cond("kind", "=", "A"), "then": col("ratio")}]}}
    s = spec(
        measures=[
            {"table": "lab.samples", "aggregation": "sum", "label": "w", "expression": double}
        ]
    )
    planned, rows = answered(s)
    assert rows[0][0] == pytest.approx(0.3)
    assert "AS DOUBLE" in planned.sql


def test_a_case_s_condition_is_no_figure_condition_of_its_aggregate():
    # Its branch reads kind = 'A' beside a question's kind = 'B': a choice of a number,
    # not two values required of one column (I17).
    weight = {
        "case": {
            "branches": [{"when": cond("kind", "=", "A"), "then": num(1)}],
            "otherwise": num(0),
        }
    }
    s = spec(
        measures=[
            {"table": "lab.samples", "aggregation": "sum", "label": "w", "expression": weight}
        ],
        filters=[cond("kind", "=", "B")],
    )
    planned, rows = answered(s)
    assert rows == [(0,)]
    assert contradiction(planned.sql) is None


def test_rows_grouped_by_their_labels_in_the_order_written():
    band = {
        "table": "lab.samples",
        "label": "band",
        "labels": {
            "branches": [
                {
                    "when": {"compared": {"expression": SCORE, "op": ">", "value": 0.5}},
                    "label": "high",
                },
                {
                    "when": {"any_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]},
                    "label": "mid",
                },
            ],
            "otherwise": "low",
        },
    }
    planned, rows = answered(spec(measures=[count()], dimensions=[band]))
    assert rows == [("high", 1), ("mid", 2), ("low", 2)]
    assert any(n.code == "groups.labels" for n in planned.notes)


def test_a_row_of_no_label_is_a_group_of_none():
    band = {
        "table": "lab.samples",
        "label": "band",
        "labels": {"branches": [{"when": cond("kind", "=", "A"), "label": "first"}]},
    }
    assert answered(spec(measures=[count()], dimensions=[band]))[1] == [("first", 2), (None, 3)]


def test_each_group_labelled_by_its_figures():
    by_site = [{"table": "lab.samples", "column": "site_id", "label": "site"}]
    status = {
        "label": "status",
        "labels": {
            "branches": [
                {
                    "when": {
                        "all_of": [
                            {"figure": {"measure": 0, "op": ">=", "value": 2}},
                            {"figure": {"measure": 1, "op": ">", "value": 30}},
                        ]
                    },
                    "label": "HIGH",
                }
            ],
            "otherwise": "NORMAL",
        },
    }
    s = spec(
        measures=[
            count(),
            {"table": "lab.samples", "aggregation": "sum", "column": "hours", "label": "h"},
            status,
        ],
        dimensions=by_site,
    )
    planned, rows = answered(s)
    assert rows == [("s1", 2, 42, "HIGH"), ("s2", 2, 45, "HIGH"), ("s3", 1, 20, "NORMAL")]
    assert 'CAST("m2" AS VARCHAR) AS "m2"' in planned.sql
    assert any(n.code == "measure.labels" for n in planned.notes)


BY_SITE = [{"table": "lab.samples", "column": "site_id", "label": "site"}]


def labels_of(when: dict, **extra: object) -> dict:
    return {"label": "s", "labels": {"branches": [{"when": when, "label": "x"}]}, **extra}


def above(measure: int, value: float = 1) -> dict:
    return {"figure": {"measure": measure, "op": ">", "value": value}}


def _nested(depth: int) -> dict:
    tree: dict = cond("kind", "=", "A")
    for i in range(depth):
        tree = {("any_of" if i % 2 else "all_of"): [tree, cond("hours", ">", str(i))]}
    return {"none_of": [tree]}


REFUSED: list[tuple[dict, str]] = [
    # A label is no figure: nothing is ranked, compared or derived by it.
    (
        dict(
            measures=[count(), labels_of(above(0))], dimensions=BY_SITE, top={"n": 1, "measure": 1}
        ),
        "labels.as_figure",
    ),
    # A label of each group is chosen by its figures, not by a row's column.
    (
        dict(measures=[count(), labels_of(cond("kind", "=", "A"))], dimensions=BY_SITE),
        "labels.row_on_group",
    ),
    # A label of each row is chosen by the row, not by a group's figures.
    (
        dict(measures=[count()], dimensions=[{"table": "lab.samples", **labels_of(above(0))}]),
        "labels.figure_on_row",
    ),
    # Labels are the value: no aggregation, no column of their own.
    (
        dict(measures=[count(), labels_of(above(0), aggregation="count", table="lab.samples")]),
        "labels.fields",
    ),
    (
        dict(
            measures=[count()],
            dimensions=[
                {"table": "lab.samples", "column": "kind", **labels_of(cond("kind", "=", "A"))}
            ],
        ),
        "labels.fields",
    ),
    # A group's figure compared where rows are chosen.
    (
        dict(measures=[count()], filters=[{"any_of": [above(0), cond("kind", "=", "A")]}]),
        "condition.grain",
    ),
    # Past the depth and the nodes a tree holds.
    (dict(measures=[count()], filters=[_nested(CONDITION_DEPTH)]), "condition.too_deep"),
    (
        dict(
            measures=[count()],
            filters=[{"any_of": [cond("hours", "=", str(i)) for i in range(CONDITION_NODES)]}],
        ),
        "condition.too_many",
    ),
]


def conditions_refused() -> list[tuple[QuerySpec, object]]:
    """Each refusal of trees and labels made by a spec (test_plan_check)."""
    return [(spec(**asked), KNOWN) for asked, _ in REFUSED]


@pytest.mark.parametrize(("asked", "code"), REFUSED)
def test_what_a_tree_or_labels_cannot_be_is_refused_by_its_code(asked, code):
    assert refused(spec(**asked)) == code


def test_a_tree_past_its_depth_or_its_nodes_is_refused():
    deep = ConditionTree.model_validate(_nested(CONDITION_DEPTH))
    assert tree_shape(deep)[1] == CONDITION_DEPTH + 1
    assert compile_plan(
        KNOWN, spec(measures=[count()], filters=[_nested(CONDITION_DEPTH - 1)]), today_is=T
    )
    many = {"any_of": [cond("hours", "=", str(i)) for i in range(CONDITION_NODES)]}
    assert tree_shape(ConditionTree.model_validate(many))[0] == CONDITION_NODES + 1
    fewer = {"any_of": [cond("hours", "=", str(i)) for i in range(CONDITION_NODES - 1)]}
    assert compile_plan(KNOWN, spec(measures=[count()], filters=[fewer]), today_is=T)


def test_a_tree_of_an_inner_figure_keeps_the_rows_and_the_subjects_it_counts():
    def averaged(*filters: dict) -> list[tuple]:
        inner = {
            "measures": [count(filters=list(filters))],
            "dimensions": [{"table": "lab.samples", "column": "site_id", "label": "site"}],
        }
        shown = {"table": "over", "aggregation": "avg", "column": "m0", "label": "a"}
        each = {"table": "over", "aggregation": "count", "label": "sites"}
        return answered(spec(over=inner, measures=[shown, each]))[1]

    # Every sample is of kind A or of over an hour: 2, 2 and 1 of the three sites.
    either = {"any_of": [cond("kind", "=", "A"), cond("hours", ">", "1")]}
    assert averaged(either) == [(5 / 3, 3)]
    # Of kind A, or of no kind and over 35 hours: one of each site.
    some = {"any_of": [cond("kind", "=", "A"), cond("hours", ">", "35")]}
    assert averaged(some) == [(1.0, 3)]
    # Neither: x2 of the first site, x4 of the second; the third is no subject.
    assert averaged({"none_of": [some]}) == [(1.0, 2)]


def test_the_conditions_a_list_requires_are_never_its_alternatives():
    tree = ConditionTree.model_validate(
        {
            "all_of": [
                cond("kind", "=", "A"),
                {"any_of": [cond("hours", ">", "1"), cond("dose", "<", "2")]},
            ]
        }
    )
    assert [(c.column, c.op) for c in required([tree])] == [("kind", "=")]
    assert [c.column for c in column_leaves([tree])] == ["kind", "hours", "dose"]


# ======================================================================================
# The contracts each reading of a tree keeps, each shown by data a one-word change of the
# question answers apart (compiler_semantics.ko.txt D36-D39).
# ======================================================================================


def test_not_of_a_condition_keeps_the_rows_its_complement_keeps_its_null_rows_in():
    # D36: two-valued, each leaf as it reads alone. kind = 'A' holds on no NULL row, so
    # its complement holds there: none_of [kind = A] is kind != A (x3, of no kind, in).
    def counted(*filters: dict) -> list[tuple]:
        return answered(spec(measures=[count()], filters=list(filters)))[1]

    assert counted({"none_of": [cond("kind", "=", "A")]}) == counted(cond("kind", "!=", "A"))
    assert counted(cond("kind", "!=", "A")) == [(3,)]
    # kind != A holds on the NULL row (§2.3): none_of it is kind = A, the NULL row out.
    assert counted({"none_of": [cond("kind", "!=", "A")]}) == counted(cond("kind", "=", "A"))
    assert counted(cond("kind", "=", "A")) == [(2,)]
    # A row of no number holds no comparison of it, so a complement of one keeps it.
    no_dose = {"compared": {"expression": col("dose"), "op": ">", "value": 50}}
    assert counted(no_dose) == [(2,)]  # x1 90, x4 150
    assert counted({"none_of": [no_dose]}) == [(3,)]  # x2, x3 (no dose), x5
    # A NULL leaf beside another in an alternative: the other decides (x3: 40 hours).
    assert counted({"any_of": [cond("kind", "=", "A"), cond("hours", ">", "35")]}) == [(3,)]


def test_over_and_at_least_are_answered_apart_at_the_bound():
    def counted(o: str) -> list[tuple]:
        compared = {"compared": {"expression": op("*", col("hours"), num(1)), "op": o, "value": 20}}
        return answered(
            spec(measures=[count()], filters=[{"any_of": [compared, cond("kind", "=", "C")]}])
        )[1]

    assert counted(">") == [(3,)]  # x1 30, x3 40, x4 (C); x2 12 under, x5 20 at it
    assert counted(">=") == [(4,)]  # and x5 at 20


def test_a_row_counted_and_a_subject_counted_are_answered_apart():
    either = {"any_of": [cond("kind", "=", "B"), cond("hours", ">", "25")]}
    rows = answered(spec(measures=[count()], filters=[either]))[1]
    sites = answered(
        spec(
            measures=[
                {
                    "table": "lab.samples",
                    "aggregation": "count_distinct",
                    "column": "site_id",
                    "label": "n",
                }
            ],
            filters=[either],
        )
    )[1]
    assert rows == [(3,)]  # x1, x2, x3
    assert sites == [(2,)]  # s1 (x1, x2), s2 (x3)


# A sample of each kind at a site, and one of both at another: kind A and 40 hours at s1
# apart, in one row at s2.
SCOPED = {
    "lab.samples": [
        ("y1", "A", 10, Decimal("1.00"), 0.1, "s1"),
        ("y2", "B", 40, Decimal("1.00"), 0.1, "s1"),
        ("y3", "A", 40, Decimal("1.00"), 0.1, "s2"),
    ],
    "lab.sites": [("s1", "north", 10), ("s2", "south", 3), ("s3", "north", 7)],
}
SITES_COUNTED = {"table": "lab.sites", "aggregation": "count", "label": "sites"}


def test_one_row_holding_both_and_each_held_by_some_row_are_answered_apart():
    # D36: one rows_in's conditions are one related row's (the same sample holds both);
    # two rows_in are two rows, never merged for reading the same table.
    one = spec(
        measures=[SITES_COUNTED],
        rows_in=[
            {"table": "lab.samples", "filters": [cond("kind", "=", "A"), cond("hours", ">", "25")]}
        ],
    )
    two = spec(
        measures=[SITES_COUNTED],
        rows_in=[
            {"table": "lab.samples", "filters": [cond("kind", "=", "A")]},
            {"table": "lab.samples", "filters": [cond("hours", ">", "25")]},
        ],
    )
    assert answered(one, SCOPED)[1] == [(1,)]  # s2
    assert answered(two, SCOPED)[1] == [(2,)]  # s1 and s2
    # A tree of the counted rows is each row's own: an all_of is one sample holding both.
    both = {"all_of": [cond("kind", "=", "A"), cond("hours", ">", "25")]}
    assert answered(spec(measures=[count()], filters=[both]), SCOPED)[1] == [(1,)]  # y3


def test_ranking_the_rows_kept_and_ranking_every_row_are_answered_apart():
    # Hours by site: s1 42, s2 45, s3 20; of the rows of kind A or under 10 hours: s1 30,
    # s2 5, s3 20. A tree of the question's keeps the rows before the groups are ranked; a
    # figure's own counts inside its aggregate, every row ranked by the other figure.
    either = {"any_of": [cond("kind", "=", "A"), cond("hours", "<", "10")]}
    hours = {"table": "lab.samples", "aggregation": "sum", "column": "hours", "label": "h"}
    kept = spec(measures=[hours], dimensions=BY_SITE, filters=[either], top={"n": 1, "measure": 0})
    every = spec(
        measures=[hours, {**hours, "label": "of them", "filters": [either]}],
        dimensions=BY_SITE,
        top={"n": 1, "measure": 0},
    )
    assert answered(kept)[1] == [("s1", 30)]
    assert answered(every)[1] == [("s2", 45, 5)]


def test_a_case_s_first_branch_that_holds_wins_and_no_otherwise_is_no_number():
    first = {
        "case": {
            "branches": [
                {"when": cond("kind", "in", ["A", "B"]), "then": num(1)},
                {"when": cond("hours", ">", "10"), "then": num(2)},
            ],
            "otherwise": num(0),
        }
    }
    summed = spec(
        measures=[{"table": "lab.samples", "aggregation": "sum", "label": "w", "expression": first}]
    )
    # x1, x2, x5 hold both branches: the first's 1 (2 had the last won); x3 2, x4 0.
    assert answered(summed)[1] == [(5,)]

    def averaged(otherwise: dict | None) -> list[tuple]:
        case = {
            "branches": [{"when": cond("kind", "=", "A"), "then": num(1)}],
            "otherwise": otherwise,
        }
        m = {
            "table": "lab.samples",
            "aggregation": "avg",
            "label": "w",
            "expression": {"case": case},
        }
        planned, rows = answered(spec(measures=[count(), m]))
        assert " WHERE " not in planned.sql  # its condition keeps no row from the count
        return rows

    # Every row (0 where no branch holds) and the rows a branch holds (else none) apart.
    assert averaged(num(0)) == [(5, pytest.approx(0.4))]
    assert averaged(None) == [(5, pytest.approx(1.0))]


def test_a_case_s_numbers_are_numbers_a_label_is_text():
    # A case chooses a number (an Expression); words are a breakdown's or a measure's labels.
    with pytest.raises(ValidationError):
        QuerySpec.model_validate(
            {
                "answerable": True,
                "measures": [
                    {
                        "table": "lab.samples",
                        "aggregation": "sum",
                        "label": "w",
                        "expression": {
                            "case": {"branches": [{"when": cond("kind", "=", "A"), "then": "high"}]}
                        },
                    }
                ],
            }
        )


def test_a_number_a_tree_or_a_case_compares_is_a_number_the_spec_holds():
    # condition_coverage reads the whole spec: a number stated in the question and held by
    # a compared leaf or a case's branch is not dropped; one held nowhere is.
    stated = [{"kind": "number", "quote": "0.5 넘는", "value": 0.5, "op": ">"}]
    asked = "점수가 0.5 넘는 표본 수"
    held = spec(
        measures=[count()],
        filters=[{"compared": {"expression": SCORE, "op": ">", "value": 0.5}}],
        stated=stated,
    )
    assert dropped(asked, held) == []
    lost = spec(measures=[count()], filters=[cond("kind", "=", "A")], stated=stated)
    assert dropped(asked, lost) == ["0.5 넘는"]


# ======================================================================================
# I1 of a tree: each branch is read by the node that holds it, never by the field holding
# the tree. A plan that leaves one out is a plan bug.
# ======================================================================================


def _plan(s: QuerySpec):
    bound = resolve(KNOWN, s, today=T)
    return bound, plan_derived(bound) if made_after(bound) else plan_single(bound)


def _rebuilt(node: Part, f: Callable[[Part], Part | None]) -> Part:
    """The plan with the first node `f` changes changed."""
    found = f(node)
    if found is not None:
        return found
    changes = {}
    for x in fields(node):
        value = getattr(node, x.name)
        if isinstance(value, Part):
            changes[x.name] = _rebuilt(value, f)
        elif isinstance(value, tuple) and any(isinstance(v, Part) for v in value):
            changes[x.name] = tuple(_rebuilt(v, f) if isinstance(v, Part) else v for v in value)
    return replace(node, **changes) if changes else node


def _last_arm(n: Part) -> Part | None:
    if isinstance(n, Filter) and isinstance(n.predicate, BoundTree):
        return replace(n, predicate=replace(n.predicate, items=n.predicate.items[:-1]))
    return None


def _last_own_arm(n: Part) -> Part | None:
    if isinstance(n, TimedAgg | TimelessAgg) and any(isinstance(c, BoundTree) for c in n.own):
        own = tuple(
            replace(c, items=c.items[:-1]) if isinstance(c, BoundTree) else c for c in n.own
        )
        return replace(n, own=own)
    return None


def _case_cut(cut: Callable[[BoundCase], BoundCase]) -> Callable[[Part], Part | None]:
    def changed(n: Part) -> Part | None:
        if isinstance(n, TimedAgg | TimelessAgg) and isinstance(n.measure.expression, BoundCase):
            return replace(n, measure=replace(n.measure, expression=cut(n.measure.expression)))
        return None

    return changed


def _last_label(n: Part) -> Part | None:
    if isinstance(n, GrainKey) and n.labels is not None:
        return replace(n, labels=replace(n.labels, branches=n.labels.branches[:-1]))
    return None


def _last_figure(n: Part) -> Part | None:
    if isinstance(n, Labelled):
        [g] = n.labels
        [(tree, label)] = g.branches
        assert isinstance(tree, FigureTree)
        cut = replace(tree, items=tree.items[:-1])
        return replace(n, labels=(replace(g, branches=((cut, label),)),))
    return None


WEIGHT = {
    "case": {
        "branches": [
            {"when": cond("kind", "=", "A"), "then": num(1)},
            {
                "when": {"any_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]},
                "then": num(2),
            },
        ],
        "otherwise": num(0),
    }
}
TREE_READ = [
    (
        spec(
            measures=[count()],
            filters=[{"any_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]}],
        ),
        _last_arm,
        "filters[0].any_of[1]",
    ),
    (
        spec(
            measures=[
                count(),
                count(
                    "own",
                    filters=[
                        {
                            "none_of": [
                                cond("kind", "=", "B"),
                                {"compared": {"expression": SCORE, "op": ">", "value": 0.5}},
                            ]
                        }
                    ],
                ),
            ]
        ),
        _last_own_arm,
        "measures[1].filters[0].none_of[1].compared",
    ),
    (
        spec(
            measures=[
                {"table": "lab.samples", "aggregation": "sum", "label": "w", "expression": WEIGHT}
            ]
        ),
        _case_cut(lambda e: replace(e, branches=e.branches[:-1])),
        "measures[0].expression.case.branches[1]",
    ),
    (
        spec(
            measures=[
                {"table": "lab.samples", "aggregation": "sum", "label": "w", "expression": WEIGHT}
            ]
        ),
        _case_cut(lambda e: replace(e, otherwise=None)),
        "measures[0].expression.case.otherwise",
    ),
    (
        spec(
            measures=[count()],
            dimensions=[
                {
                    "table": "lab.samples",
                    "label": "band",
                    "labels": {
                        "branches": [
                            {"when": cond("kind", "=", "A"), "label": "a"},
                            {
                                "when": {
                                    "any_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]
                                },
                                "label": "b",
                            },
                        ]
                    },
                }
            ],
        ),
        _last_label,
        "dimensions[0].labels.branches[1]",
    ),
    (
        spec(
            measures=[
                count(),
                {"table": "lab.samples", "aggregation": "sum", "column": "hours", "label": "h"},
                {
                    "label": "s",
                    "labels": {
                        "branches": [{"when": {"all_of": [above(0), above(1, 30)]}, "label": "x"}]
                    },
                },
            ],
            dimensions=BY_SITE,
        ),
        _last_figure,
        "measures[2].labels.branches[0].when.all_of[1]",
    ),
]


@pytest.mark.parametrize(("asked", "cut", "lost"), TREE_READ)
def test_a_plan_that_leaves_out_a_branch_has_not_read_it(asked, cut, lost):
    bound, plan = _plan(asked)
    check_i1(plan, bound)  # the plan made reads every branch
    with pytest.raises(PlanBug) as found:
        check_i1(_rebuilt(plan, cut), bound)
    assert found.value.code == "bug.unconsumed"
    assert all(path.startswith(lost) for path in found.value.params["fields"].split(", "))


# ======================================================================================
# What each refusal of a tree or of labels names, and the labels of each group by
# alternatives and complements of its figures.
# ======================================================================================


def refusal(s: QuerySpec, known=KNOWN) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as found:
        compile_plan(known, s, today_is=T)
    return found.value.code, found.value.params


HOURS = {"table": "lab.samples", "aggregation": "sum", "column": "hours", "label": "h"}


def test_each_group_labelled_by_alternatives_and_complements_of_its_figures():
    # By site: s1 2 samples 42 hours, s2 2 and 45, s3 1 and 20.
    status = {
        "label": "status",
        "labels": {
            "branches": [
                # One figure alone, then an alternative, then a complement: in order.
                {"when": above(1, 44), "label": "long"},
                {"when": {"any_of": [above(0, 2), above(1, 41)]}, "label": "busy"},
                {"when": {"none_of": [above(0, 1), above(1, 30)]}, "label": "quiet"},
            ],
            "otherwise": "other",
        },
    }
    s = spec(measures=[count(), HOURS, status], dimensions=BY_SITE)
    _, rows = answered(s)
    assert rows == [("s1", 2, 42, "busy"), ("s2", 2, 45, "long"), ("s3", 1, 20, "quiet")]
    bound = resolve(KNOWN, s, today=T)
    at = "measures[2].labels"
    assert bound.labels == (
        BoundGroupLabel(
            index=2,
            label="status",
            branches=(
                (BoundCompare(1, ">", None, 44.0, at), "long"),
                (
                    BoundFigureTree(
                        "any_of",
                        (BoundCompare(0, ">", None, 2.0, at), BoundCompare(1, ">", None, 41.0, at)),
                    ),
                    "busy",
                ),
                (
                    BoundFigureTree(
                        "none_of",
                        (BoundCompare(0, ">", None, 1.0, at), BoundCompare(1, ">", None, 30.0, at)),
                    ),
                    "quiet",
                ),
            ),
            otherwise="other",
            source="measures[2]",
        ),
    )


def test_a_label_of_groups_by_a_row_s_condition_names_its_measure_however_deep():
    alone = spec(measures=[count(), labels_of(cond("kind", "=", "A"))], dimensions=BY_SITE)
    assert refusal(alone) == ("labels.row_on_group", {"measure": "s"})
    inside = spec(
        measures=[count(), labels_of({"any_of": [above(0), cond("kind", "=", "A")]})],
        dimensions=BY_SITE,
    )
    assert refusal(inside) == ("labels.row_on_group", {"measure": "s"})
    compared = {"compared": {"expression": col("hours"), "op": ">", "value": 1}}
    inside = spec(
        measures=[count(), labels_of({"none_of": [above(0), compared]})], dimensions=BY_SITE
    )
    assert refusal(inside) == ("labels.row_on_group", {"measure": "s"})


def test_a_label_of_rows_by_a_group_s_figure_names_its_breakdown():
    band = {"table": "lab.samples", **labels_of(above(0)), "label": "band"}
    assert refusal(spec(measures=[count()], dimensions=[band])) == (
        "labels.figure_on_row",
        {"dimension": "band"},
    )


def _figures_nested(depth: int) -> dict:
    tree: dict = above(0)
    for i in range(depth):
        tree = {("any_of" if i % 2 else "all_of"): [tree, above(0, i)]}
    return tree


def test_a_label_s_tree_of_figures_is_held_to_the_depth_and_the_nodes_of_any_tree():
    def labelled(when: dict) -> QuerySpec:
        return spec(measures=[count(), labels_of(when)], dimensions=BY_SITE)

    field = "measures.1.labels.0.when"
    assert compile_plan(KNOWN, labelled(_figures_nested(CONDITION_DEPTH)), today_is=T)
    assert refusal(labelled(_figures_nested(CONDITION_DEPTH + 1))) == (
        "condition.too_deep",
        {"field": field, "depth": CONDITION_DEPTH},
    )
    fewest = {"any_of": [above(0, i) for i in range(CONDITION_NODES - 1)]}
    assert tree_shape(ConditionTree.model_validate(fewest))[0] == CONDITION_NODES
    assert compile_plan(KNOWN, labelled(fewest), today_is=T)
    many = {"any_of": [above(0, i) for i in range(CONDITION_NODES)]}
    assert refusal(labelled(many)) == (
        "condition.too_many",
        {"field": field, "nodes": CONDITION_NODES},
    )


def test_a_tree_of_a_breakdown_s_labels_or_a_figure_s_own_names_where_it_is():
    deep = {"table": "lab.samples", **labels_of(_nested(CONDITION_DEPTH)), "label": "band"}
    assert refusal(spec(measures=[count()], dimensions=[deep])) == (
        "condition.too_deep",
        {"field": "dimensions.0.labels.0.when", "depth": CONDITION_DEPTH},
    )
    # A number of a column that holds words: named by the figure or the breakdown reading it.
    words = {"compared": {"expression": col("kind"), "op": ">", "value": 1}}
    own = spec(measures=[count("own", filters=[{"any_of": [words, cond("hours", ">", "1")]}])])
    code, params = refusal(own)
    assert (code, params["measure"], params["column"]) == ("expression.not_number", "own", "kind")
    band = {"table": "lab.samples", **labels_of(words), "label": "band"}
    code, params = refusal(spec(measures=[count()], dimensions=[band]))
    assert (code, params["measure"], params["column"]) == ("expression.not_number", "band", "kind")


def test_what_labels_hold_besides_their_branches_is_named_field_by_field():
    group = labels_of(above(0), aggregation="count", table="lab.samples")
    assert refusal(spec(measures=[count(), group], dimensions=BY_SITE)) == (
        "labels.fields",
        {"label": "s", "fields": "aggregation, table"},
    )
    row = {
        "table": "lab.samples",
        "column": "kind",
        "time_grain": "day",
        **labels_of(cond("kind", "=", "A")),
        "label": "band",
    }
    assert refusal(spec(measures=[count()], dimensions=[row])) == (
        "labels.fields",
        {"label": "band", "fields": "column, time_grain"},
    )


LABELLED_AS_FIGURE = [
    dict(top={"n": 1, "measure": 1}),
    dict(top={"n": 1, "measure": 1}, sort={"measure": 1}),
    dict(top_per_group={"dimension": 0, "n": 1, "measure": 1}),
    dict(compare=[{"measure": 0, "op": ">", "other": 1}]),
    dict(compare=[{"measure": 1, "op": ">", "value": 1}]),
    dict(extra=[{"label": "d", "derive": {"op": "difference", "of": 0, "other": 1}}]),
    dict(extra=[{"label": "d", "derive": {"op": "difference", "of": 1, "other": 0}}]),
    dict(extra=[labels_of({"figure": {"measure": 0, "op": ">", "other": 1}})]),
    dict(extra=[labels_of({"figure": {"measure": 1, "op": ">", "value": 1}})]),
]


@pytest.mark.parametrize("used", LABELLED_AS_FIGURE)
def test_a_label_of_groups_is_never_ranked_compared_derived_or_labelled_by(used):
    used = dict(used)
    extra = used.pop("extra", [])
    labelled = {**labels_of(above(0)), "label": "status"}
    s = spec(measures=[count(), labelled, *extra], dimensions=BY_SITE, **used)
    assert refusal(s) == ("labels.as_figure", {"measure": "status"})


def test_a_label_s_figure_compared_names_the_measure_it_is_and_the_kind_it_is_not():
    first = {"table": "lab.samples", "aggregation": "max", "column": "kind", "label": "first"}

    def labelled(figure: dict) -> QuerySpec:
        return spec(measures=[count(), first, labels_of({"figure": figure})], dimensions=BY_SITE)

    code, params = refusal(labelled({"measure": 0, "op": ">", "other": 1}))
    assert (code, params["measure"], params["other"]) == ("compare.unlike", "n", "first")
    code, params = refusal(labelled({"measure": 1, "op": ">", "value": 2}))
    assert (code, params["measure"], params["other"]) == ("compare.unlike", "first", "2")
    # Past the last measure: none of them.
    assert refusal(labelled({"measure": 3, "op": ">", "value": 2})) == (
        "compare.index",
        {"measure": 3},
    )


def test_a_label_s_figure_compared_with_a_derived_figure_is_a_number_beside_a_number():
    difference = {"label": "d", "derive": {"op": "difference", "of": 1, "other": 0}}
    status = labels_of({"figure": {"measure": 0, "op": "<", "other": 2}})
    s = spec(measures=[count(), HOURS, difference, status], dimensions=BY_SITE)
    # n < h - n: s1 2 < 40, s2 2 < 43, s3 1 < 19: every group.
    assert sorted(answered(s)[1]) == [
        ("s1", 2, 42, 40, "x"),
        ("s2", 2, 45, 43, "x"),
        ("s3", 1, 20, 19, "x"),
    ]


def test_entries_in_an_alternative_name_their_column():
    from test_plan_entered import churned, entries_beside, planned
    from test_plan_entered import spec as sticky_spec

    with pytest.raises(PlanRefusal) as found:
        planned(sticky_spec(entries_beside("any_of")))
    assert found.value.code == "condition.entries_alternative"
    assert found.value.params == {"column": churned("entries").column}


def test_a_tree_is_not_planned_yet_where_a_shape_reads_a_column_s_conditions_only():
    from test_plan_resolve import SHOP

    from core.query.spec import Funnel, Step

    either = {
        "any_of": [
            cond("amt", ">", "10", "dw.orders"),
            cond("user_id", "=", "u1", "dw.orders"),
        ]
    }
    funnel = spec(
        funnel=Funnel(
            table="dw.orders",
            subject="user_id",
            time="ordered_on",
            steps=[Step(label="a"), Step(label="b")],
        ).model_dump(),
        filters=[either],
    )
    # Refused for the whole spec where it is written, before the funnel is bound.
    assert refusal(funnel, SHOP) == ("plan.unplanned", {"field": "filters[0]"})


def test_a_shape_reading_a_column_s_conditions_only_takes_no_tree():
    # The guards of the shapes that read conditions on a column only (a funnel's steps, an
    # inner query's rows, a share's ranks): a tree among them is named by the field.
    from core.query.plan.conditions import columns_written, on_columns

    written = spec(
        filters=[
            cond("kind", "=", "A"),
            {"any_of": [cond("kind", "=", "B"), cond("hours", ">", "1")]},
        ]
    ).filters
    assert [c.column for c in columns_written(written[:1], "filters")] == ["kind"]
    with pytest.raises(PlanRefusal) as found:
        columns_written(written, "during")
    assert (found.value.code, found.value.params) == ("plan.unplanned", {"field": "during"})
    bound = resolve(KNOWN, spec(measures=[count()], filters=written), today=T)
    conditions = [c for _, c in bound.filters]
    assert len(on_columns(conditions[:1], "funnel")) == 1
    with pytest.raises(PlanRefusal) as found:
        on_columns(conditions, "top_share")
    assert (found.value.code, found.value.params) == ("plan.unplanned", {"field": "top_share"})


def test_a_top_share_s_figure_of_a_tree_is_refused_where_it_is_written():
    from test_plan_top_share import KNOWN as MEMBERS_KNOWN
    from test_plan_top_share import TOP_BY_DAY

    either = ConditionTree.model_validate(
        {
            "any_of": [
                {"table": "over", "column": "d2", "op": "=", "value": "GET"},
                {"table": "over", "column": "d2", "op": "=", "value": "USE"},
            ]
        }
    )
    first = TOP_BY_DAY.measures[0].model_copy(update={"filters": [either]})
    s = TOP_BY_DAY.model_copy(update={"measures": [first, *TOP_BY_DAY.measures[1:]]})
    with pytest.raises(PlanRefusal) as found:
        compile_plan(MEMBERS_KNOWN, s, today_is=date(2026, 9, 27))
    assert (found.value.code, found.value.params) == (
        "plan.unplanned",
        {"field": "measures[0].filters"},
    )


def test_a_figure_s_partition_condition_only_in_an_alternative_reads_every_partition():
    # Each figure's own condition on a partition key is its period (§2.3 rule 1's
    # exception) only where every row it counts holds it: in an alternative it does not.
    from test_query_semantics import FEB_TO_APR, MONTHLY, PAY, PAY_BY_PLATFORM, PAY_METRICS

    from core.query.plan.nodes import InRanges, walk

    partitioned = PAY.model_copy(
        update={
            "temporal_partition_keys": ["paid_on"],
            "latest_partition": {"paid_on": "2026-04-30"},
        }
    )
    knowing = snapshot([partitioned], metrics=PAY_METRICS)

    def on(day: str) -> dict:
        return cond("paid_on", "=", day, "dw.pay")

    s = spec(
        measures=[
            {"metric": "dw.pay.revenue", "label": "a", "filters": [on("2026-04-10")]},
            {
                "metric": "dw.pay.revenue",
                "label": "b",
                "filters": [{"any_of": [on("2026-02-10"), cond("platform", "=", "ios", "dw.pay")]}],
            },
        ],
        dimensions=[PAY_BY_PLATFORM.model_dump()],
        period=FEB_TO_APR.model_dump(),
    )
    planned = compile_plan(knowing, s, today_is=date(2026, 9, 27))
    kept = [n for n in walk(planned.plan) if isinstance(n, Filter)]
    assert not [n for n in kept if isinstance(n.predicate, InRanges)]
    got = sorted(tuple(r) for r in _ran(loaded(knowing, MONTHLY), planned.sql))
    # ios's 30 on 4/11 is b's by its platform, on a day of neither figure's partition.
    assert got == [("aos", 300.0, 100.0), ("ios", 0.0, 30.0)]


# ======================================================================================
# The nodes that hold trees, cases and labels: what each refuses being made, and the
# branches each reads by their places (I1).
# ======================================================================================


def _node_refused(make: Callable[[], object]) -> dict:
    with pytest.raises(PlanBug) as found:
        make()
    assert found.value.code == "bug.node"
    return found.value.params


def test_labels_of_each_group_hold_a_branch():
    assert _node_refused(lambda: GroupLabels(name="m2", branches=(), otherwise="x")) == {
        "node": "GroupLabels",
        "detail": "labels hold a branch",
    }
    one = ((Compared(measure="m0", op=">", other=None, value=1.0), "x"),)
    assert GroupLabels(name="m2", branches=one, otherwise=None).branches == one


def test_labels_and_figures_beside_read_the_question_s_buckets_only_once_trimmed():
    from test_plan_nodes import _back, _shown

    shown = _shown()
    back = _back(shown)
    one = ((Compared(measure="m0", op=">", other=None, value=1.0), "x"),)
    labels = (GroupLabels(name="m1", branches=one, otherwise=None),)
    detail = "the answer's figures read the question's buckets only (Trim first)"
    assert _node_refused(lambda: Labelled(input=back, labels=labels)) == {
        "node": "Labelled",
        "detail": detail,
    }
    assert _node_refused(lambda: Beside(input=back, other=shown, on=(), figures=())) == {
        "node": "Beside",
        "detail": detail,
    }
    trimmed = Trim(input=back, start=date(2026, 7, 1))
    assert Labelled(input=trimmed, labels=labels).input is trimmed


def test_a_row_is_near_another_within_a_distance_under_a_metre():
    from test_plan_near import counted, degrees_north, homes, near, stores

    rows = {
        "re.homes": homes(("h1", 37.5, 127.0), ("h2", 10.0, 10.0)),
        "re.stores": stores(("s1", "E", 37.5 + degrees_north(0.3), 127.0)),
    }
    assert counted(rows, near(within_m=0.5)) == [(1,)]


def _paths(plan: Part) -> set[str]:
    return {p for node in walk(plan) for p in read_paths(node)}


def test_the_branches_of_cases_in_numbers_compared_are_read_by_their_places():
    def case(then: dict, otherwise: dict | None = None) -> dict:
        return {
            "case": {
                "branches": [{"when": cond("kind", "=", "A"), "then": then}],
                "otherwise": otherwise,
            }
        }

    # The row's number: a case whose number is a case, its otherwise a case; compared with
    # a sum of a case and a number.
    left = case(case(num(2), num(3)), case(num(4)))
    right = op("+", num(1), case(col("hours")))
    s = spec(
        measures=[count()],
        filters=[{"compared": {"expression": left, "op": ">", "other": right}}],
    )
    # x1 (A) 2 > 1 + 30 no; x2 (B) 4 > 1 + no number: none; … no row is A beside a bigger
    # left, so every row's comparison is false or none.
    assert answered(s)[1] == [(0,)]
    _, plan = _plan(s)
    at = "filters[0].compared"
    e = f"{at}.expression.case"
    inner = f"{e}.branches[0].then.case"
    late = f"{e}.otherwise.case"
    other = f"{at}.other.right.case"
    assert _paths(plan) == {
        at,
        f"{e}.branches[0].when",
        f"{e}.branches[0].then",
        f"{inner}.branches[0].when",
        f"{inner}.branches[0].then",
        f"{inner}.otherwise",
        f"{e}.otherwise",
        f"{late}.branches[0].when",
        f"{late}.branches[0].then",
        f"{other}.branches[0].when",
        f"{other}.branches[0].then",
    }
    flipped = spec(
        measures=[count()],
        filters=[
            {"compared": {"expression": op("-", case(num(9)), num(1)), "op": ">", "value": 1}}
        ],
    )
    assert answered(flipped)[1] == [(2,)]  # x1, x5 (A): 9 - 1 > 1
    _, plan = _plan(flipped)
    left_case = "filters[0].compared.expression.left.case"
    assert _paths(plan) == {
        "filters[0].compared",
        f"{left_case}.branches[0].when",
        f"{left_case}.branches[0].then",
    }


def test_the_figures_of_a_label_s_nested_tree_are_read_by_their_places():
    status = labels_of({"all_of": [{"any_of": [above(0, 1), above(1, 44)]}, above(1, 30)]})
    s = spec(measures=[count(), HOURS, status], dimensions=BY_SITE)
    # s1 (2, 42) and s2 (2, 45) hold both; s3 (1, 20) neither.
    assert sorted(answered(s)[1]) == [("s1", 2, 42, "x"), ("s2", 2, 45, "x"), ("s3", 1, 20, None)]
    _, plan = _plan(s)
    when = "measures[2].labels.branches[0].when"
    assert _paths(plan) == {
        "measures[2].labels.branches[0].label",
        f"{when}.all_of[0].any_of[0].figure",
        f"{when}.all_of[0].any_of[1].figure",
        f"{when}.all_of[1].figure",
    }


def test_the_rows_any_figure_counts_are_read_by_each_figure_s_tree():
    # A Filter of the rows any of several figures counts (over.inner) reads the branches of
    # each figure's conditions, as one of a figure alone does.
    from core.query.plan.nodes import AnyFigure

    either = {"any_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]}
    _, plan = _plan(spec(measures=[count()], filters=[either]))
    [kept] = [n for n in walk(plan) if isinstance(n, Filter) and isinstance(n.predicate, BoundTree)]
    tree = kept.predicate
    assert set(read_paths(kept)) == {"filters[0].any_of[0]", "filters[0].any_of[1]"}
    anyone = replace(kept, predicate=AnyFigure(((tree,), ())))
    assert set(read_paths(anyone)) == {"filters[0].any_of[0]", "filters[0].any_of[1]"}


def test_what_a_spec_says_is_read_in_the_order_its_fields_are_declared_in():
    """The first thing refused of a spec is what the person is told. The names of the fields a
    model was given come in an order of their own in every process, never the one they are read
    in."""
    names = [f"column_{n}" for n in range(12)]
    many = create_model("Many", **{n: (ColumnRef | None, None) for n in [*names, "unsaid"]})
    given = many(**{n: ColumnRef(table="t", column=n) for n in reversed(names)})
    told: list[str] = []

    def heard(of: str, name: str, via: list[str]) -> tuple[str, str, list[str]]:
        told.append(name)
        return of, name.upper() if name == "column_3" else name, via

    read = with_columns(given, heard)
    assert told == names
    assert read.column_3.column == "COLUMN_3" and read.column_4.column == "column_4"
    assert "unsaid" not in read.model_fields_set
