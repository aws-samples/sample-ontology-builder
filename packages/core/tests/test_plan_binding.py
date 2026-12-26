"""Where a spec writes each number of a definition held in parts (plan/binding.py)."""

import pytest
from test_plan_held import COUNT, SCORE, SNAP, SOURCE, avg_of, col, num, plus, score, spec, times

from core.query.held import HeldDefinition
from core.query.plan.binding import misbound, repair, said
from core.query.plan.held import minted, parts_of, placed
from core.query.spec import Condition, ConditionTree, Expression, QuerySpec


def parts(
    figure: dict | None = None, condition: dict | None = None, words: str = ""
) -> HeldDefinition:
    """A definition held in parts: its words write one number more than it uses."""
    found = minted(
        SNAP,
        term="t",
        source=SOURCE,
        words=words + " and 99",
        table="bank.risk",
        figure=Expression.model_validate(figure) if figure else None,
        condition=(
            ConditionTree.model_validate(condition)
            if condition and "table" not in condition
            else Condition.model_validate(condition)
            if condition
            else None
        ),
        others={},
    )
    assert found is not None and not found.whole and found.parts
    return found


def threshold(op: str = ">", on: str = "overdue_ratio") -> dict:
    return {"table": "bank.risk", "column": on, "op": op, "value": "0.3"}


HIGH = parts(condition=threshold(), words="overdue ratio over 0.3")
WEIGHTS = parts(
    figure=plus(times(num(0.6), col("behaviour")), times(num(0.4), col("relation"))),
    words="0.6 behaviour 0.4 relation",
)


def test_a_threshold_on_its_column_by_its_op_is_bound():
    assert misbound(spec(measures=COUNT, filters=[threshold()]), [HIGH]) == []
    compared = {"compared": {"expression": col("overdue_ratio"), "op": ">", "value": 0.3}}
    assert misbound(spec(measures=COUNT, filters=[compared]), [HIGH]) == []
    # Under a tree of the question's own.
    tree = {
        "any_of": [
            threshold(),
            {"table": "bank.risk", "column": "segment", "op": "=", "value": "B"},
        ]
    }
    assert misbound(spec(measures=COUNT, filters=[tree]), [HIGH]) == []


@pytest.mark.parametrize(
    "written",
    [
        threshold(on="utilization_ratio"),
        threshold(op=">="),
        {"none_of": [threshold(op="<=")]},
    ],
    ids=["other column", "other op", "complement"],
)
def test_a_threshold_elsewhere_is_misbound_and_said_where(written):
    found = misbound(spec(measures=COUNT, filters=[written]), [HIGH])
    assert [(m.part.number, m.part.role) for m in found] == [("0.3", "threshold")]
    assert "overdue_ratio > 0.3" in found[0].told()
    told = repair(found)
    assert "[told.misbound]" in told and found[0].written in told
    [n] = said(found)
    assert n.code == "told.misbound" and n.params["number"] == "0.3"


def test_a_number_written_nowhere_is_left_to_the_presence_check():
    assert misbound(spec(measures=COUNT), [HIGH]) == []


def test_weights_bound_in_either_order_and_swapped_weights_misbound():
    turned = plus(times(col("relation"), num(0.4)), times(col("behaviour"), num(0.6)))
    assert misbound(spec(measures=[avg_of(turned)]), [WEIGHTS]) == []
    swapped = plus(times(num(0.4), col("behaviour")), times(num(0.6), col("relation")))
    found = misbound(spec(measures=[avg_of(swapped)]), [WEIGHTS])
    assert sorted(m.part.number for m in found) == ["0.4", "0.6"]


def test_a_divisor_an_addend_and_a_mapped_value_are_bound_by_their_shape():
    mapped = {
        "mapped": {
            "table": "bank.risk",
            "column": "segment",
            "numbers": [{"value": "A", "number": 2}, {"value": "B", "number": 1}],
        }
    }
    told = parts(
        figure={"op": "-", "left": {"op": "/", "left": mapped, "right": num(4)}, "right": num(3)},
        words="A is 2, B is 1, divided by 4, less 3",
    )
    same = {"op": "-", "left": {"op": "/", "left": mapped, "right": num(4)}, "right": num(3)}
    assert misbound(spec(measures=[avg_of(same)]), [told]) == []
    turned = {
        "mapped": {
            "table": "bank.risk",
            "column": "segment",
            "numbers": [{"value": "A", "number": 1}, {"value": "B", "number": 2}],
        }
    }
    other = {"op": "-", "left": {"op": "/", "left": num(4), "right": turned}, "right": num(3)}
    found = {m.part.number for m in misbound(spec(measures=[avg_of(other)]), [told])}
    # Its 3 is taken from another figure than the told one: misbound too.
    assert found == {"1", "2", "3", "4"}


def test_the_code_s_own_nodes_and_whole_definitions_are_not_read():
    whole = HIGH.model_copy(update={"whole": True, "id": "d00000001", "term": "w"})
    kept = placed(spec(measures=COUNT, filters=[{"definition": whole.id}]), {whole.id: whole})
    # The code wrote 0.3 on overdue_ratio; the part on utilization is not misbound by it.
    other = HIGH.model_copy(
        update={
            "parts": [
                HIGH.parts[0].model_copy(
                    update={"operand": Expression.model_validate(col("utilization_ratio"))}
                )
            ]
        }
    )
    assert misbound(kept.spec, [other, whole]) == []


def _segment(a: float, b: float) -> dict:
    return {
        "mapped": {
            "table": "bank.risk",
            "column": "segment",
            "numbers": [{"value": "A", "number": a}, {"value": "B", "number": b}],
        }
    }


def _segment_case(a: float, b: float, first: str = "A") -> dict:
    def when(value: str) -> dict:
        return {"table": "bank.risk", "column": "segment", "op": "=", "value": value}

    branches = [
        {"when": when("A"), "then": num(a)},
        {"when": when("B"), "then": num(b)},
    ]
    return {"case": {"branches": branches if first == "A" else branches[::-1]}}


def test_a_mapping_is_bound_by_each_value_s_number_never_by_its_numbers_alone():
    # Told A=1, B=2: a mapping writing A=2, B=1 writes both numbers, none where told.
    told = parts(figure=_segment(1, 2), words="segment A is 1, B is 2")
    assert misbound(spec(measures=[avg_of(_segment(1, 2))]), [told]) == []
    moved = misbound(spec(measures=[avg_of(_segment(2, 1))]), [told])
    assert sorted(m.part.number for m in moved) == ["1", "2"]
    assert {m.written for m in moved} == {"mapped(segment)"}
    assert "segment의 A → 1" in repair(moved)


def test_a_mapping_written_as_a_case_of_its_values_is_bound_by_the_same_pairs():
    told = parts(figure=_segment(1, 2), words="segment A is 1, B is 2")
    assert misbound(spec(measures=[avg_of(_segment_case(1, 2, first="B"))]), [told]) == []
    moved = misbound(spec(measures=[avg_of(_segment_case(2, 1))]), [told])
    assert sorted(m.part.number for m in moved) == ["1", "2"]
    assert {m.written for m in moved} == {"case(segment)"}
    # Told as a CASE, held as its pairs: a mapped writing them is bound, moved is not.
    as_case = parts(figure=_segment_case(1, 2), words="segment A is 1, B is 2")
    assert [p.role for p in as_case.parts] == ["mapped", "mapped"]
    assert misbound(spec(measures=[avg_of(_segment(1, 2))]), [as_case]) == []
    assert len(misbound(spec(measures=[avg_of(_segment(2, 1))]), [as_case])) == 2


WEIGHT = parts(figure=times(num(0.6), col("behaviour")), words="0.6 of behaviour")


def test_an_addend_binds_on_either_side_of_a_plus_and_after_its_figure_for_a_minus():
    added = parts(figure=plus(col("behaviour"), num(3)), words="behaviour plus 3")
    assert misbound(spec(measures=[avg_of(plus(num(3), col("behaviour")))]), [added]) == []
    less = parts(figure={"op": "-", "left": col("behaviour"), "right": num(3)}, words="less 3")
    turned = {"op": "-", "left": num(3), "right": col("behaviour")}
    [m] = misbound(spec(measures=[avg_of(turned)]), [less])
    assert (m.part.role, m.told(), m.written) == ("addend", "behaviour - 3", "(3 - behaviour)")
    # Added where it is taken away, or taken away where it is added, it is another number.
    [m] = misbound(spec(measures=[avg_of(plus(num(3), col("behaviour")))]), [less])
    assert (m.told(), m.written) == ("behaviour - 3", "(3 + behaviour)")
    [m] = misbound(
        spec(measures=[avg_of({"op": "-", "left": col("behaviour"), "right": num(3)})]), [added]
    )
    assert (m.told(), m.written) == ("behaviour + 3", "(behaviour - 3)")


@pytest.mark.parametrize(
    ("written", "where"),
    [
        ({"op": "/", "left": col("behaviour"), "right": num(0.6)}, "(behaviour / 0.6)"),
        ({"op": "-", "left": col("behaviour"), "right": num(0.6)}, "(behaviour - 0.6)"),
        (plus(num(0.6), col("behaviour")), "(0.6 + behaviour)"),
    ],
    ids=["divides", "subtracted", "added"],
)
def test_a_weight_written_by_another_operation_on_its_figure_is_misbound(written, where):
    [m] = misbound(spec(measures=[avg_of(written)]), [WEIGHT])
    assert (m.part.role, m.told(), m.written) == ("weight", "behaviour * 0.6", where)


def test_weights_written_as_told_are_bound_and_swapped_ones_said_where_each_is():
    told = plus(times(num(0.6), col("behaviour")), times(num(0.4), col("relation")))
    assert misbound(spec(measures=[avg_of(told)]), [WEIGHTS]) == []
    # Swapped, each number after its figure.
    swapped = plus(times(col("behaviour"), num(0.4)), times(col("relation"), num(0.6)))
    found = misbound(spec(measures=[avg_of(swapped)]), [WEIGHTS])
    assert [(m.part.number, m.written) for m in found] == [
        ("0.6", "(relation * 0.6)"),
        ("0.4", "(behaviour * 0.4)"),
    ]


@pytest.mark.parametrize(
    ("figure", "op", "where"),
    [
        ("utilization_ratio", ">", "utilization_ratio > 0.3"),
        ("overdue_ratio", ">=", "overdue_ratio >= 0.3"),
    ],
    ids=["other figure", "other op"],
)
def test_a_threshold_compared_elsewhere_is_misbound_and_said_as_compared(figure, op, where):
    compared = {"compared": {"expression": col(figure), "op": op, "value": 0.3}}
    [m] = misbound(spec(measures=COUNT, filters=[compared]), [HIGH])
    assert (m.part.role, m.written) == ("threshold", where)


def test_a_threshold_compared_with_a_list_binds_none():
    listed = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": ["0.3"]}
    found = misbound(spec(measures=COUNT, filters=[listed]), [HIGH])
    assert [m.part.number for m in found] == ["0.3"]


def test_a_number_written_nowhere_is_the_presence_check_s_whatever_else_the_spec_writes():
    figure = plus(times(num(0.6), col("behaviour")), _segment(2, 1))
    filters = [
        {"compared": {"expression": col("relation"), "op": ">", "value": 2}},
        {"table": "bank.risk", "column": "utilization_ratio", "op": ">", "value": "0.5"},
    ]
    assert misbound(spec(measures=[avg_of(figure)], filters=filters), [HIGH]) == []


def test_every_part_of_every_definition_held_in_parts_is_checked_whatever_comes_before_it():
    whole = HIGH.model_copy(update={"whole": True, "id": "d00000001", "term": "w"})
    # 0.6 bound on behaviour, 0.4 on another figure than relation.
    other = plus(times(num(0.6), col("behaviour")), times(num(0.4), col("utilization_ratio")))
    found = misbound(spec(measures=[avg_of(other)]), [whole, WEIGHTS])
    assert [(m.definition, m.term, m.part.number, m.written) for m in found] == [
        (WEIGHTS.id, "t", "0.4", "(0.4 * utilization_ratio)")
    ]


def test_the_writer_is_told_and_the_answer_says_each_number_where_it_applies_and_is_written():
    swapped = plus(times(col("behaviour"), num(0.4)), times(col("relation"), num(0.6)))
    found = misbound(spec(measures=[avg_of(swapped)]), [WEIGHTS])
    assert repair(found) == (
        "[told.misbound] 사람이 준 정의의 숫자를 정의와 다른 자리에 썼습니다:\n"
        "- 't'의 0.6: 정의는 `behaviour * 0.6`, 스펙은 `(relation * 0.6)`\n"
        "- 't'의 0.4: 정의는 `relation * 0.4`, 스펙은 `(behaviour * 0.4)`\n"
        "각 숫자를 정의가 쓰는 컬럼과 연산(비교) 그대로 쓰세요."
    )
    assert [n.params for n in said(found)] == [
        {"term": "t", "number": "0.6", "told": "behaviour * 0.6", "written": "(relation * 0.6)"},
        {"term": "t", "number": "0.4", "told": "relation * 0.4", "written": "(behaviour * 0.4)"},
    ]


def test_a_weight_on_a_mapping_is_bound_by_the_product_never_by_the_mapping_writing_its_number():
    doubled = parts(figure=times(num(2), _segment(2, 1)), words="segment A is 2, B is 1, times 2")
    assert misbound(spec(measures=[avg_of(times(num(2), _segment(2, 1)))]), [doubled]) == []
    [m] = misbound(spec(measures=[avg_of(_segment(2, 1))]), [doubled])
    assert (m.part.role, m.told(), m.written) == (
        "weight",
        "mapped(segment) * 2",
        "mapped(segment)",
    )


def test_a_number_beside_the_code_s_own_node_or_a_case_is_said_by_its_word_or_as_a_case():
    ratios = plus(times(num(0.7), col("overdue_ratio")), times(num(0.3), col("relation")))
    d = score("risk score = 0.7 x overdue ratio + 0.3 x relation", ratios)
    kept = placed(spec(measures=[avg_of(times({"definition": d.id}, num(0.6)))]), {d.id: d}).spec
    [m] = misbound(kept, [WEIGHT, d])
    assert m.written == "('risk score' * 0.6)"
    over = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.5"}
    band = {
        "case": {
            "branches": [{"when": over, "then": col("behaviour")}],
            "otherwise": col("relation"),
        }
    }
    [m] = misbound(spec(measures=[avg_of(times(band, num(0.6)))]), [WEIGHT])
    assert m.written == "(case * 0.6)"


def test_a_threshold_compared_with_a_number_alone_binds_as_its_value_does():
    alone = {"compared": {"expression": col("overdue_ratio"), "op": ">", "other": num(0.3)}}
    # Bound there, though the spec writes 0.3 elsewhere too.
    elsewhere = avg_of(times(num(0.3), col("behaviour")))
    assert misbound(spec(measures=[elsewhere], filters=[alone]), [HIGH]) == []
    other = {"compared": {"expression": col("utilization_ratio"), "op": ">", "other": num(0.3)}}
    [m] = misbound(spec(measures=COUNT, filters=[other]), [HIGH])
    assert (m.part.number, m.written) == ("0.3", "utilization_ratio > 0.3")
    # Compared with another figure, the number its own: no threshold of it.
    beside = {"compared": {"expression": col("overdue_ratio"), "op": ">", "other": col("relation")}}
    [m] = misbound(spec(measures=[elsewhere], filters=[beside]), [HIGH])
    assert m.written == "(0.3 * behaviour)"


OVER_HALF = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.5"}


@pytest.mark.parametrize(
    "figure",
    [
        {"case": {"branches": [{"when": OVER_HALF, "then": num(0.6)}]}},
        {"case": {"branches": [{"when": OVER_HALF, "then": num(1)}], "otherwise": num(0.6)}},
    ],
    ids=["result", "otherwise"],
)
def test_a_number_written_as_a_case_s_result_is_found_in_the_case(figure):
    [m] = misbound(spec(measures=[avg_of(figure)]), [WEIGHT])
    assert (m.part.number, m.written) == ("0.6", "case")


def test_a_number_alone_as_a_figure_is_found_by_its_place():
    [m] = misbound(spec(measures=[*COUNT, avg_of(num(0.6))]), [WEIGHT])
    assert (m.part.number, m.written) == ("0.6", "measures[1]")


def _segment_otherwise(otherwise: float) -> dict:
    found = _segment(1, 2)
    return {"mapped": {**found["mapped"], "otherwise": otherwise}}


def test_a_mapping_s_number_for_every_other_value_is_one_it_writes():
    [m] = misbound(spec(measures=[avg_of(_segment_otherwise(0.6))]), [WEIGHT])
    assert m.written == "mapped(segment)"
    case = _segment_case(1, 2)
    case["case"]["otherwise"] = num(0.6)
    [m] = misbound(spec(measures=[avg_of(case)]), [WEIGHT])
    assert m.written == "case(segment)"


LABELLED = {
    "table": "bank.risk",
    "label": "level",
    "labels": {
        "branches": [{"when": {"figure": {"measure": 0, "op": ">", "value": 0.3}}, "label": "high"}]
    },
}


@pytest.mark.parametrize(
    ("fields", "where"),
    [
        ({"compare": [{"measure": 0, "op": ">", "value": 0.3}]}, "compare[0]"),
        (
            {
                "rows_in": [
                    {
                        "table": "bank.risk",
                        "having": {
                            "aggregation": "max",
                            "column": "overdue_ratio",
                            "op": ">",
                            "value": 0.3,
                        },
                    }
                ]
            },
            "rows_in[0].having",
        ),
        (
            {
                "dimensions": [
                    {
                        "table": "bank.risk",
                        "column": "overdue_ratio",
                        "label": "band",
                        "bins": [0.3],
                    }
                ]
            },
            "dimensions[0]",
        ),
        ({"measures": [*COUNT, LABELLED]}, "measures[1].labels.branches[0].when.figure"),
        ({"top_share": {"percents": [0.3]}}, "top_share"),
        ({"near": [{"table": "bank.risk", "target": "bank.risk", "within_m": 0.3}]}, "near[0]"),
    ],
    ids=["groups compared", "a subject's rows", "bins", "a label's figure", "top share", "near"],
)
def test_a_number_written_in_any_field_of_a_number_is_found_by_its_place(fields, where):
    [m] = misbound(spec(**{"measures": COUNT} | fields), [HIGH])
    assert (m.part.number, m.written) == ("0.3", where)


def test_the_question_s_numbers_the_writer_lists_are_no_place_a_number_is_used():
    stated = [{"kind": "number", "quote": "over 0.3", "value": 0.3, "op": ">"}]
    assert misbound(spec(measures=COUNT, stated=stated), [HIGH]) == []


def double_score(ratio: HeldDefinition) -> HeldDefinition:
    """A definition held in parts weighing another: its 2 on the risk score is a part."""
    found = minted(
        SNAP,
        term="double score",
        source=SOURCE,
        words="double score: 2 x risk score",
        table="bank.risk",
        figure=Expression.model_validate(plus(times(num(2), {"definition": ratio.id}), num(7))),
        condition=None,
        others={ratio.id: ratio},
    )
    assert found is not None and not found.whole and len(found.parts) == 1
    return found


def test_a_number_on_another_definition_is_bound_by_its_reference_and_said_by_its_word():
    ratio = score()
    twice = double_score(ratio)
    held = {ratio.id: ratio, twice.id: twice}
    right = placed(spec(measures=[avg_of(times(num(2), {"definition": ratio.id}))]), held).spec
    assert misbound(right, held.values()) == []
    wrong = placed(spec(measures=[avg_of(plus({"definition": ratio.id}, num(2)))]), held).spec
    [m] = misbound(wrong, held.values())
    assert (m.definition, m.term, m.told(), m.written) == (
        twice.id,
        "double score",
        "'risk score' * 2",
        "('risk score' + 2)",
    )
    [n] = said([m])
    assert ratio.id not in n.text and "'risk score' * 2" in n.text
    assert ratio.id not in repair([m]) and "('risk score' + 2)" in repair([m])
    # A reference to no definition held is said as written.
    stray = spec(measures=[avg_of(plus({"definition": "d00000000"}, num(2)))])
    [m] = misbound(stray, held.values())
    assert m.written == "('d00000000' + 2)"


RATIO = score()
ON_RATIO = {"definition": RATIO.id}


@pytest.mark.parametrize(
    ("measures", "filters", "written"),
    [
        ([avg_of(plus(num(2), ON_RATIO))], [], "(2 + 'risk score')"),
        (
            COUNT,
            [{"compared": {"expression": ON_RATIO, "op": ">", "value": 2}}],
            "'risk score' > 2",
        ),
        (
            COUNT,
            [{"compared": {"expression": num(2), "op": "<", "other": ON_RATIO}}],
            "2 < 'risk score'",
        ),
    ],
    ids=["after an operation", "compared", "compared with"],
)
def test_a_definition_on_either_side_of_a_number_written_elsewhere_is_said_by_its_word(
    measures, filters, written
):
    twice = double_score(RATIO)
    [m] = misbound(spec(measures=measures, filters=filters), [RATIO, twice])
    assert (m.term, m.told(), m.written) == ("double score", "'risk score' * 2", written)


# The number a part is on, however it is written and reached.


def by(node: dict) -> dict:
    """`node`, a number or a condition, its column reached by a relationship the writer took."""
    if "column" in node and isinstance(node["column"], dict):
        return {"column": {**node["column"], "via": ["bank.risk.seller"]}}
    if "mapped" in node:
        return {"mapped": {**node["mapped"], "via": ["bank.risk.seller"]}}
    return {**node, "via": ["bank.risk.seller"]}


def test_a_number_applies_where_it_was_told_by_whichever_relationship_the_column_is_reached():
    """BIRD-Interact r1t: 15 of 37 definitions sent back were written as told, their columns
    by the relationship the question takes."""
    assert misbound(spec(measures=COUNT, filters=[by(threshold())]), [HIGH]) == []
    compared = {"compared": {"expression": by(col("overdue_ratio")), "op": ">", "value": 0.3}}
    assert misbound(spec(measures=COUNT, filters=[compared]), [HIGH]) == []
    weighed = plus(times(num(0.6), by(col("behaviour"))), times(by(col("relation")), num(0.4)))
    assert misbound(spec(measures=[avg_of(weighed)]), [WEIGHTS]) == []
    told = parts(figure=_segment(1, 2), words="segment A is 1, B is 2")
    assert misbound(spec(measures=[avg_of(by(_segment(1, 2)))]), [told]) == []
    # Of another column it is another number's by any.
    other = spec(measures=COUNT, filters=[by(threshold(on="utilization_ratio"))])
    assert [m.part.number for m in misbound(other, [HIGH])] == ["0.3"]
    # So too where the definition was written with one: its number is on the column's figure.
    figure = Expression.model_validate(times(num(0.6), by(col("behaviour"))))
    routed = WEIGHT.model_copy(update={"figure": figure, "parts": parts_of(figure)})
    for written in (col("behaviour"), by(col("behaviour"))):
        assert misbound(spec(measures=[avg_of(times(written, num(0.6)))]), [routed]) == []
    [m] = misbound(spec(measures=[avg_of(times(num(0.6), col("relation")))]), [routed])
    assert (m.told(), m.written) == ("behaviour * 0.6", "(0.6 * relation)")


def less(a: dict, b: dict) -> dict:
    return {"op": "-", "left": a, "right": b}


def distance(to: float, op: str = ">=") -> dict:
    """How far the behaviour score is from a number, as a CASE that asks on which side it is."""
    x, n = col("behaviour"), num(to)
    after, before = less(x, n), less(n, x)
    first, rest = (after, before) if op.startswith(">") else (before, after)
    side = {"compared": {"expression": x, "op": op, "value": to}}
    return {"case": {"branches": [{"when": side, "then": first}], "otherwise": rest}}


def root(to: float) -> dict:
    """The same distance as the root of its square."""
    apart = less(col("behaviour"), num(to))
    return {"sqrt": times(apart, apart)}


FAR = parts(figure=times(num(0.2), distance(50)), words="0.2 for each point from 50")


@pytest.mark.parametrize(
    "written",
    [distance(50), distance(50, "<"), distance(50, ">"), root(50)],
    ids=["as told", "the other side first", "past it", "the root of its square"],
)
def test_a_distance_is_the_number_told_however_it_is_written(written):
    for figure in (times(num(0.2), written), times(written, num(0.2))):
        assert misbound(spec(measures=[avg_of(figure)]), [FAR]) == []
    # The weight on another number is on none of it.
    moved = plus(times(num(0.2), col("relation")), times(num(0.5), written))
    [m] = misbound(spec(measures=[avg_of(moved)]), [FAR])
    assert (m.part.role, m.part.number, m.written) == ("weight", "0.2", "(0.2 * relation)")


def test_a_number_computed_otherwise_leaves_the_parts_after_it_to_be_checked():
    """The 50 is measured from, as a root; the 0.2 told after it is on another column."""
    told = parts(
        figure=plus(distance(50), times(num(0.2), col("relation"))),
        words="the distance from 50 and 0.2 of relation",
    )
    assert [p.number for p in told.parts] == ["50", "50", "0.2"]
    other = plus(root(50), times(num(0.2), col("utilization_ratio")))
    assert [
        (m.part.number, m.written) for m in misbound(spec(measures=[avg_of(other)]), [told])
    ] == [("0.2", "(0.2 * utilization_ratio)")]


def test_a_distance_from_another_number_is_another():
    """Its 50 is written, from where nothing is measured."""
    other = plus(times(num(0.2), root(40)), times(num(50), col("relation")))
    found = {(m.part.role, m.part.number) for m in misbound(spec(measures=[avg_of(other)]), [FAR])}
    assert found == {("weight", "0.2"), ("threshold", "50"), ("addend", "50")}


@pytest.mark.parametrize(
    ("op", "ends", "bound"),
    [
        (">=", ["0.3", "0.9"], True),
        ("<=", ["0.1", "0.3"], True),
        (">=", ["0.1", "0.3"], False),
        ("<=", ["0.3", "0.9"], False),
        (">", ["0.3", "0.9"], False),
        ("<", ["0.1", "0.3"], False),
        ("=", ["0.3", "0.3"], False),
    ],
)
def test_an_end_of_a_range_is_the_limit_that_keeps_what_is_just_at_it(op, ends, bound):
    told = parts(condition=threshold(op), words="overdue ratio to 0.3")
    ranged = {**threshold("between"), "value": ends}
    found = misbound(spec(measures=COUNT, filters=[ranged]), [told])
    assert (found == []) is bound
    # A list of values has no ends, nor has a range written with one alone or as one text.
    for op_of, value in (("in", ends), ("between", ["0.3"]), ("between", "0.3")):
        written = {**threshold(op_of), "value": value}
        assert misbound(spec(measures=COUNT, filters=[written]), [told]) != []


BY_CUSTOMER = [{"table": "bank.risk", "column": "customer_id", "label": "customer"}]


def grouped(measure: dict, op: str = ">", **more) -> QuerySpec:
    limit = {"measure": 0, "op": op, "value": 0.3}
    return spec(measures=[measure], dimensions=BY_CUSTOMER, compare=[limit], **more)


def test_a_limit_on_the_figure_of_a_group_is_one_on_what_the_figure_is_made_of():
    """ "The highest it has been is over 0.3": the words name the number, not that each group's
    highest is taken."""
    of_column = {
        "table": "bank.risk",
        "column": "overdue_ratio",
        "aggregation": "max",
        "label": "m",
    }
    of_number = avg_of(col("overdue_ratio"))
    for measure in (of_column, of_number):
        assert misbound(grouped(measure), [HIGH]) == []
        assert [m.written for m in misbound(grouped(measure, ">="), [HIGH])] == ["compare[0]"]
    # In the groups an outer query reads, and in the classes of a figure.
    inner = {"dimensions": BY_CUSTOMER, "measures": [of_column]}
    inner["compare"] = [{"measure": 0, "op": ">", "value": 0.3}]
    outer = [{"table": "over", "aggregation": "count", "label": "n"}]
    assert misbound(spec(measures=outer, over=inner), [HIGH]) == []
    over = {"figure": {"measure": 0, "op": ">", "value": 0.3}}
    level = {"labels": {"branches": [{"when": over, "label": "high"}]}, "label": "level"}
    assert misbound(spec(measures=[of_column, level], dimensions=BY_CUSTOMER), [HIGH]) == []
    # A limit on a figure the spec has not is left to the compiler's word.
    none = spec(
        measures=[of_column],
        dimensions=BY_CUSTOMER,
        compare=[{"measure": 1, "op": ">", "value": 0.3}],
    )
    assert [m.written for m in misbound(none, [HIGH])] == ["compare[0]"]
    # Not on another column's, nor on a number of rows.
    other = {**of_column, "column": "utilization_ratio"}
    assert [m.written for m in misbound(grouped(other), [HIGH])] == ["compare[0]"]
    assert [m.written for m in misbound(grouped(COUNT[0]), [HIGH])] == ["compare[0]"]


def test_a_limit_on_a_number_as_it_is_shown_is_one_on_the_number():
    def shown(way: str, unit: float) -> dict:
        return {"rounded": {"of": col("overdue_ratio"), "way": way, "unit": unit}}

    def over(figure: dict) -> QuerySpec:
        return spec(
            measures=COUNT, filters=[{"compared": {"expression": figure, "op": ">", "value": 0.3}}]
        )

    assert misbound(over(shown("nearest", 0.01)), [HIGH]) == []
    # Brought to whole units, or up, it is another number.
    for figure in (shown("nearest", 1), shown("up", 0.01)):
        assert [m.part.number for m in misbound(over(figure), [HIGH])] == ["0.3"]


def test_a_number_the_code_placed_from_the_definition_it_is_also_a_part_of_is_where_it_applies():
    """ "High risk: a score over 0.3, the score being 0.6 x behaviour ..." told of the limit and
    of the score: the 0.6 the code wrote for the score is the one told here too."""
    ratio = score()
    both = parts(
        condition={
            "compared": {"expression": SCORE, "op": ">", "value": 0.3},
        },
        words="0.6 x behaviour + 0.4 x relation over 0.3",
    )
    held = {ratio.id: ratio, both.id: both}
    limit = {"compared": {"expression": ON_RATIO, "op": ">", "value": 0.3}}
    kept = placed(spec(measures=COUNT, filters=[limit, {**threshold(), "value": "0.6"}]), held).spec
    assert misbound(kept, held.values()) == []
