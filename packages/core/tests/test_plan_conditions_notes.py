"""What the answer says of a condition tree, a case and labels (COMPILER-DESIGN.md definition
table cond.tree, expression.case, dim.labels, measure.labels), word for word: each group
joined by its own word and bracketed only inside another, a row of no value said where a
`none_of` holds it, each case numbered in order and said apart, each label's condition in
order with what is left; and the explain tree's text of the same. Made-up schemas
(test_plan_conditions, test_plan_code_set)."""

import sys
from datetime import date
from pathlib import Path
from typing import Any

from core.query.plan import compile_plan
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_code_set import KNOWN as CODED
from test_plan_code_set import SET
from test_plan_conditions import BY_SITE, KNOWN, SCORE, T, col, cond, count, num, op, spec

TREE_NULL = "값이 없는 행은 그 값의 조건을 만족하지 않는 것으로 보아, '아님' 조건에는 듭니다."


def null_kept(column: str, o: str, value: str) -> str:
    return (
        f"{column} {o} {value}: {column} 값이 없는 행이 있다면 그 값이 아니므로 남겼습니다. "
        f"빼려면 {column} 값이 있는 행만 보라고 해 주세요."
    )


def said(s: QuerySpec, known: Any = KNOWN, today: date = T) -> list[str]:
    return [n.text for n in compile_plan(known, s, today_is=today).notes]


def explained(s: QuerySpec) -> dict[str, Any]:
    return compile_plan(KNOWN, s, today_is=T).explain_json


def nodes(tree: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    """Every node of the explain tree of this kind, from the top down."""
    found = [tree] if tree["node"] == kind else []
    for key in ("input", "inner", "query", "other"):
        if isinstance(tree.get(key), dict):
            found += nodes(tree[key], kind)
    return found


def case(branches: list[tuple[dict, dict]], otherwise: dict | None = None) -> dict:
    c: dict[str, Any] = {"branches": [{"when": w, "then": t} for w, t in branches]}
    if otherwise is not None:
        c["otherwise"] = otherwise
    return {"case": c}


def summed(expression: dict, label: str = "w") -> dict:
    return {"table": "lab.samples", "aggregation": "sum", "label": label, "expression": expression}


def figure(measure: int, o: str, value: float | None = None, other: int | None = None) -> dict:
    compared: dict[str, Any] = {"measure": measure, "op": o}
    if other is not None:
        compared["other"] = other
    else:
        compared["value"] = value
    return {"figure": compared}


HOURS = {"table": "lab.samples", "aggregation": "sum", "column": "hours", "label": "h"}


# ---- trees of the question's rows and of a figure's own -----------------------------------


def test_an_alternative_at_the_top_is_said_unbracketed_and_holds_no_row_of_no_value():
    s = spec(
        measures=[count()],
        filters=[{"any_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]}],
    )
    # No none_of anywhere: nothing said of rows of no value.
    assert said(s) == ["samples.kind = B 또는 samples.hours < 10인 행만 셌습니다."]
    [kept] = [f["predicate"] for f in nodes(explained(s), "Filter") if f["scope"] == "row"]
    # Joined by its word (or), not by the field's name (any).
    assert kept == "(lab.samples.kind = B or lab.samples.hours < 10)"


def test_numbers_compared_alone_hold_no_row_of_no_value_either():
    s = spec(
        measures=[count()],
        filters=[{"compared": {"expression": col("dose"), "op": ">", "value": 50}}],
    )
    assert said(s) == ["samples.dose > 50인 행만 셌습니다."]


def test_a_group_inside_another_is_bracketed_and_each_is_joined_by_its_own_word():
    s = spec(
        measures=[count()],
        filters=[
            {
                "any_of": [
                    {"all_of": [cond("kind", "=", "B"), cond("hours", "<", "10")]},
                    cond("kind", "=", "C"),
                    {"none_of": [cond("kind", "!=", "A")]},
                ]
            }
        ],
    )
    assert said(s) == [
        "(samples.kind = B 그리고 samples.hours < 10) 또는 samples.kind = C "
        "또는 samples.kind != A이(가) 아님인 행만 셌습니다.",
        # A none_of inside the alternative: a row of no kind is in it.
        TREE_NULL,
        # Its leaf of != keeps the rows of no kind, said as one alone is.
        null_kept("samples.kind", "!=", "A"),
    ]
    # The explain tree's text: each group joined by its own word (and, or, not) and
    # bracketed.
    [kept] = [f["predicate"] for f in nodes(explained(s), "Filter") if f["scope"] == "row"]
    assert kept == (
        "((lab.samples.kind = B and lab.samples.hours < 10) or lab.samples.kind = C"
        " or not (lab.samples.kind != A))"
    )


def test_none_of_several_is_bracketed_and_of_one_is_not():
    two = spec(
        measures=[count()],
        filters=[{"none_of": [cond("kind", "=", "A"), cond("hours", ">", "35")]}],
    )
    assert said(two) == [
        "(samples.kind = A 또는 samples.hours > 35)이(가) 아님인 행만 셌습니다.",
        TREE_NULL,
    ]
    [kept] = [f["predicate"] for f in nodes(explained(two), "Filter") if f["scope"] == "row"]
    assert kept == "not (lab.samples.kind = A or lab.samples.hours > 35)"
    one = spec(measures=[count()], filters=[{"none_of": [cond("kind", "=", "A")]}])
    assert said(one) == ["samples.kind = A이(가) 아님인 행만 셌습니다.", TREE_NULL]
    [kept] = [f["predicate"] for f in nodes(explained(one), "Filter") if f["scope"] == "row"]
    assert kept == "not (lab.samples.kind = A)"


def test_a_figure_s_own_tree_is_said_by_the_figure_with_its_rows_of_no_value():
    s = spec(
        measures=[
            count("all"),
            count(
                "either",
                filters=[{"any_of": [cond("kind", "!=", "C"), cond("hours", ">", "35")]}],
            ),
        ],
    )
    assert said(s) == [
        "either: samples.kind != C 또는 samples.hours > 35인 행만 셌습니다.",
        null_kept("samples.kind", "!=", "C"),
    ]


def test_a_code_set_in_a_tree_is_said_by_the_set():
    s = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": "dw.users",
                    "column": "account_ref",
                    "aggregation": "count_distinct",
                    "label": "users",
                }
            ],
            "filters": [
                {
                    "any_of": [
                        {
                            "table": "dw.users",
                            "column": "country_cd",
                            "op": "in",
                            "code_set": SET.id,
                        },
                        {"table": "dw.users", "column": "country_cd", "op": "=", "value": "VN"},
                    ]
                }
            ],
            "period": {"start": "2026-06-17", "end": "2026-06-18"},
        }
    )
    [tree] = [t for t in said(s, CODED, date(2026, 6, 19)) if t.endswith("인 행만 셌습니다.")]
    first, second = tree.removesuffix("인 행만 셌습니다.").split(" 또는 ")
    # The set named (by its id or its name), never a value of no set.
    assert first.startswith("users.country_cd in ") and (SET.id in first or SET.name in first)
    assert second == "users.country_cd = VN"


# ---- labels of each row -------------------------------------------------------------------


BAND = {
    "table": "lab.samples",
    "label": "band",
    "labels": {
        "branches": [
            {
                "when": {"compared": {"expression": SCORE, "op": ">", "value": 0.5}},
                "label": "high",
            },
            {"when": {"none_of": [cond("kind", "=", "B")]}, "label": "mid"},
            {"when": cond("kind", "!=", "C"), "label": "rare"},
        ],
        "otherwise": "low",
    },
}


def test_each_row_s_label_is_said_by_its_conditions_in_order_and_what_is_left():
    s = spec(measures=[count()], dimensions=[BAND])
    assert said(s) == [
        "band: 행마다 처음 맞는 조건의 이름표로 나눴습니다: "
        "(1 - (samples.dose / 180)) * (1 - samples.ratio) > 0.5이면 'high', "
        "samples.kind = B이(가) 아님이면 'mid', samples.kind != C이면 'rare', "
        "그 밖에는 'low'.",
        TREE_NULL,
        null_kept("samples.kind", "!=", "C"),
    ]
    [key] = [k for a in nodes(explained(s), "Aggregate") for k in a["grain"]]
    assert key["labels"] == [
        "(1 - (samples.dose / 180)) * (1 - samples.ratio) > 0.5 -> high",
        "not (lab.samples.kind = B) -> mid",
        "lab.samples.kind != C -> rare",
        "else low",
    ]


def test_a_row_of_no_label_is_said_and_the_question_s_tree_after_the_labels_too():
    band = {
        "table": "lab.samples",
        "label": "band",
        "labels": {"branches": [{"when": cond("kind", "=", "A"), "label": "a"}]},
    }
    s = spec(
        measures=[count()],
        dimensions=[band],
        filters=[{"any_of": [cond("kind", "=", "C"), cond("hours", ">", "35")]}],
    )
    assert said(s) == [
        "band: 행마다 처음 맞는 조건의 이름표로 나눴습니다: samples.kind = A이면 'a', "
        "그 밖에는 이름표 없음.",
        "samples.kind = C 또는 samples.hours > 35인 행만 셌습니다.",
    ]
    [key] = [k for a in nodes(explained(s), "Aggregate") for k in a["grain"]]
    assert key["labels"] == ["lab.samples.kind = A -> a"]
    # Rows in the labels' order (its place among them), then by the label itself.
    [order] = nodes(explained(s), "Sort")
    assert order["keys"] == ["d0 among (a) asc nulls last", "d0 asc nulls last"]
    two = {
        **band,
        "labels": {
            "branches": [
                *band["labels"]["branches"],
                {"when": cond("kind", "=", "B"), "label": "b"},
            ]
        },
    }
    [order] = nodes(explained(spec(measures=[count()], dimensions=[two])), "Sort")
    assert order["keys"] == ["d0 among (a, b) asc nulls last", "d0 asc nulls last"]


def test_a_case_in_a_row_s_label_is_numbered_and_said_apart_by_the_breakdown():
    graded = {
        "table": "lab.samples",
        "label": "grade",
        "labels": {
            "branches": [
                {
                    "when": {
                        "compared": {
                            "expression": case([(cond("kind", "=", "A"), num(2))], num(0)),
                            "op": ">",
                            "value": 1,
                        }
                    },
                    "label": "top",
                }
            ],
            "otherwise": "rest",
        },
    }
    assert said(spec(measures=[count()], dimensions=[graded])) == [
        "grade: 행마다 처음 맞는 조건의 이름표로 나눴습니다: [1] > 1이면 'top', 그 밖에는 'rest'.",
        "grade: [1]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 2, 그 밖에는 0.",
    ]


def test_a_breakdown_of_no_labels_says_none():
    s = spec(
        measures=[count()], dimensions=[{"table": "lab.samples", "column": "kind", "label": "k"}]
    )
    assert said(s) == []
    [key] = [k for a in nodes(explained(s), "Aggregate") for k in a["grain"]]
    assert "labels" not in key


# ---- labels of each group by its figures --------------------------------------------------


def test_each_group_s_label_is_said_by_its_figures_by_their_labels():
    status = {
        "label": "status",
        "labels": {
            "branches": [
                {
                    "when": {"any_of": [figure(0, ">=", 2), figure(1, ">", other=0)]},
                    "label": "HIGH",
                },
                {"when": {"all_of": [figure(0, "=", 1), figure(1, "<=", 20)]}, "label": "LOW"},
                {"when": {"none_of": [figure(1, "<", 30.5)]}, "label": "MID"},
            ],
            "otherwise": "NORMAL",
        },
    }
    s = spec(measures=[count(), HOURS, status], dimensions=BY_SITE)
    assert said(s) == [
        "status: 그룹마다 수치가 처음 맞는 조건의 이름표입니다: "
        "n >= 2 또는 h > n이면 'HIGH', n = 1 그리고 h <= 20이면 'LOW', "
        "h < 30.5이(가) 아님이면 'MID', 그 밖에는 'NORMAL'."
    ]
    # The explain tree's text: each group of figures joined by its own word, bracketed.
    [labelled] = nodes(explained(s), "Labelled")
    assert labelled["labels"] == {
        "m2": [
            "(m0 >= 2 or m1 > m0) -> HIGH",
            "(m0 = 1 and m1 <= 20) -> LOW",
            "not (m1 < 30.5) -> MID",
            "else NORMAL",
        ]
    }


def test_a_group_of_no_label_is_said_and_the_explain_tree_lists_the_branches():
    status = {
        "label": "status",
        "labels": {
            "branches": [
                {"when": figure(0, ">=", 2), "label": "HIGH"},
                {"when": figure(1, ">", other=0), "label": "MID"},
            ]
        },
    }
    s = spec(measures=[count(), HOURS, status], dimensions=BY_SITE)
    assert said(s) == [
        "status: 그룹마다 수치가 처음 맞는 조건의 이름표입니다: "
        "n >= 2이면 'HIGH', h > n이면 'MID', 그 밖에는 이름표 없음."
    ]
    [labelled] = nodes(explained(s), "Labelled")
    assert labelled["labels"] == {"m2": ["m0 >= 2 -> HIGH", "m1 > m0 -> MID"]}
    otherwise = {**status, "labels": {**status["labels"], "otherwise": "NORMAL"}}
    s = spec(measures=[count(), HOURS, otherwise], dimensions=BY_SITE)
    [labelled] = nodes(explained(s), "Labelled")
    assert labelled["labels"] == {"m2": ["m0 >= 2 -> HIGH", "m1 > m0 -> MID", "else NORMAL"]}


# ---- a case in a number computed on each row ----------------------------------------------


def test_each_case_is_numbered_in_order_and_said_apart_a_case_in_a_case_after_it():
    inner = case([(cond("kind", "=", "C"), num(3))], num(4))
    weight = op(
        "*",
        case(
            [(cond("kind", "=", "A"), num(2)), ({"none_of": [cond("kind", "=", "B")]}, inner)],
            case([(cond("hours", ">", "15"), num(7))]),
        ),
        col("hours"),
    )
    s = spec(measures=[summed(weight)])
    assert said(s) == [
        "w: 행마다 [1] * samples.hours을(를) 계산해 집계했습니다.",
        "w: [1]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 2, "
        "samples.kind = B이(가) 아님이면 [3], 그 밖에는 [2].",
        TREE_NULL,
        "w: [2]은(는) 행마다 처음 맞는 조건의 값입니다: samples.hours > 15이면 7, "
        "그 밖에는 값 없음.",
        "w: [3]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = C이면 3, 그 밖에는 4.",
    ]
    # The explain tree writes each case where it stands.
    [aggregate] = nodes(explained(s), "Aggregate")
    assert aggregate["measures"][0]["target"] == (
        "case(lab.samples.kind = A -> 2; not (lab.samples.kind = B) -> "
        "case(lab.samples.kind = C -> 3; else 4); "
        "else case(lab.samples.hours > 15 -> 7; else null)) * samples.hours"
    )


def test_a_case_on_either_side_of_a_formula_is_numbered_where_it_stands():
    a = case([(cond("kind", "=", "A"), num(2))], num(1))
    b = case([(cond("kind", "=", "B"), num(3))], num(1))
    s = spec(measures=[summed(op("+", op("*", a, col("hours")), op("*", col("hours"), b)))])
    assert said(s) == [
        "w: 행마다 ([1] * samples.hours) + (samples.hours * [2])을(를) 계산해 집계했습니다.",
        "w: [1]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 2, 그 밖에는 1.",
        "w: [2]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = B이면 3, 그 밖에는 1.",
    ]


def test_a_case_in_numbers_a_case_compares_is_numbered_on_either_side():
    one = case([(cond("kind", "=", "A"), num(1))], num(0))
    left = case(
        [({"compared": {"expression": one, "op": "=", "value": 1}}, num(5))],
        num(6),
    )
    assert said(spec(measures=[summed(left)])) == [
        "w: 행마다 [1]을(를) 계산해 집계했습니다.",
        "w: [1]은(는) 행마다 처음 맞는 조건의 값입니다: [2] = 1이면 5, 그 밖에는 6.",
        "w: [2]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 1, 그 밖에는 0.",
    ]
    right = case(
        [({"compared": {"expression": col("hours"), "op": ">", "other": one}}, num(5))],
        num(6),
    )
    assert said(spec(measures=[summed(right)])) == [
        "w: 행마다 [1]을(를) 계산해 집계했습니다.",
        "w: [1]은(는) 행마다 처음 맞는 조건의 값입니다: samples.hours > [2]이면 5, 그 밖에는 6.",
        "w: [2]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 1, 그 밖에는 0.",
    ]


def test_a_case_s_group_inside_another_is_bracketed():
    weight = case(
        [
            (
                {
                    "all_of": [
                        {"any_of": [cond("kind", "=", "A"), cond("kind", "=", "B")]},
                        cond("hours", ">", "15"),
                    ]
                },
                num(2),
            )
        ],
        num(1),
    )
    assert said(spec(measures=[summed(weight)])) == [
        "w: 행마다 [1]을(를) 계산해 집계했습니다.",
        "w: [1]은(는) 행마다 처음 맞는 조건의 값입니다: "
        "(samples.kind = A 또는 samples.kind = B) 그리고 samples.hours > 15이면 2, 그 밖에는 1.",
    ]
    # A case in numbers compared inside the group: numbered too, said after.
    one = case([(cond("kind", "=", "A"), num(1))], num(0))
    weight = case(
        [
            (
                {
                    "all_of": [
                        {"compared": {"expression": one, "op": "=", "value": 1}},
                        cond("hours", ">", "15"),
                    ]
                },
                num(2),
            )
        ],
        num(1),
    )
    assert said(spec(measures=[summed(weight)])) == [
        "w: 행마다 [1]을(를) 계산해 집계했습니다.",
        "w: [1]은(는) 행마다 처음 맞는 조건의 값입니다: "
        "[2] = 1 그리고 samples.hours > 15이면 2, 그 밖에는 1.",
        "w: [2]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 1, 그 밖에는 0.",
    ]


def test_a_case_in_numbers_compared_is_numbered_and_said_apart_for_the_question_or_a_figure():
    # The question's: said apart with no figure's name (filter.case), never in the explain
    # tree's own text (its table ids).
    asked = {
        "compared": {
            "expression": case([(cond("kind", "=", "A"), num(1))], num(0)),
            "op": "=",
            "other": col("hours"),
        }
    }
    assert said(spec(measures=[count()], filters=[asked])) == [
        "[1] = samples.hours인 행만 셌습니다.",
        "[1]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 1, 그 밖에는 0.",
    ]
    # A figure's own: said of the figure; a case with no otherwise is of no value there.
    own = {
        "compared": {
            "expression": case([(cond("kind", "=", "A"), num(1))]),
            "op": "<",
            "value": 1,
        }
    }
    assert said(spec(measures=[count(filters=[own])])) == [
        "n: [1] < 1인 행만 셌습니다.",
        "n: [1]은(는) 행마다 처음 맞는 조건의 값입니다: samples.kind = A이면 1, 그 밖에는 값 없음.",
    ]


def test_a_code_set_in_a_tree_is_named_by_its_id_in_the_explain_tree():
    coded = {"table": "dw.users", "column": "country_cd", "op": "in", "code_set": SET.id}
    s = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": "dw.users",
                    "column": "account_ref",
                    "aggregation": "count_distinct",
                    "label": "users",
                }
            ],
            "filters": [
                {
                    "any_of": [
                        coded,
                        {"table": "dw.users", "column": "country_cd", "op": "=", "value": "VN"},
                    ]
                }
            ],
            "period": {"start": "2026-06-17", "end": "2026-06-18"},
        }
    )
    tree = compile_plan(CODED, s, today_is=date(2026, 6, 19)).explain_json
    kept = [f["predicate"] for f in nodes(tree, "Filter") if f["scope"] == "row"]
    assert f"(dw.users.country_cd in {SET.id} or dw.users.country_cd = VN)" in kept
