"""A query over an inner one names the inner rows' columns as they are: table "over",
column "d0"… (the inner dimensions, in order) or "m0"… (its measures). A column written
otherwise (the base table's own, "over" with none) is refused before either compiler
writes it, with its code and the right form, naming the inner column it was most likely
meant to be, so a second reading fixes it in one step."""

import pytest
from test_query_semantics import PAY, PAY_METRICS, snapshot

from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.spec import Condition, Dimension, InnerQuery, Measure, QuerySpec

KNOWING = snapshot([PAY], metrics=PAY_METRICS)
PER_PAYER = InnerQuery(
    measures=[Measure(table="dw.pay", aggregation="count", label="결제 건수")],
    dimensions=[
        Dimension(table="dw.pay", column="guid", label="결제자"),
        Dimension(table="dw.pay", column="platform", label="플랫폼"),
    ],
)
COUNTED = Measure(table="over", aggregation="count", label="결제자 수")


def spec(**update):
    return QuerySpec(answerable=True, **{"over": PER_PAYER, "measures": [COUNTED], **update})


@pytest.mark.parametrize(
    "dimension",
    [
        Dimension(table="dw.pay", column="platform", label="플랫폼"),  # the base table's
        Dimension(table="over", label="플랫폼"),  # "over" with no column
        Dimension(table="over", column="platform", label="플랫폼"),  # the inner's own name
    ],
)
def test_an_outer_dimension_not_named_by_its_inner_position_is_refused_with_the_right_one(
    dimension,
):
    with pytest.raises(CompileError) as refused:
        compile_spec(KNOWING, spec(dimensions=[dimension]))
    said = str(refused.value)
    assert said.startswith("[spec.over_dimension]")
    assert 'table "over", column "d1"' in said  # 플랫폼 is the inner's second dimension


def test_an_outer_measure_or_condition_reading_off_the_inner_rows_is_refused_too():
    by_name = Measure(table="over", column="guid", aggregation="count_distinct", label="결제자")
    with pytest.raises(
        CompileError, match='결제자은\\(는\\) 안쪽 d0입니다: table "over", column "d0"'
    ):
        compile_spec(KNOWING, spec(measures=[by_name]))
    # A count of the inner rows reads no column: whatever table it names, it counts them.
    compile_spec(KNOWING, spec(measures=[Measure(table="dw.pay", aggregation="count", label="수")]))
    on_base = Condition(table="dw.pay", column="amt", op=">=", value="2")
    with pytest.raises(CompileError, match=r"^\[spec\.over_measure\]"):
        compile_spec(KNOWING, spec(filters=[on_base]))


def test_the_right_form_compiles_and_the_plan_refuses_the_wrong_one_alike():
    from datetime import date

    from knoria_core.query.plan import compile_plan
    from knoria_core.query.plan.errors import PlanRefusal

    right = spec(dimensions=[Dimension(table="over", column="d1", label="플랫폼")])
    compile_spec(KNOWING, right)
    wrong = spec(dimensions=[Dimension(table="dw.pay", column="platform", label="플랫폼")])
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWING, wrong, today_is=date(2026, 9, 27))
    assert refused.value.code == "spec.over_dimension"


def test_an_inner_measure_of_no_table_is_told_which_table_holds_its_column():
    untabled = InnerQuery(
        measures=[Measure(aggregation="sum", column="amt", label="결제액")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
    )
    asked = QuerySpec(
        answerable=True,
        over=untabled,
        measures=[Measure(table="over", column="m0", aggregation="median", label="중앙값")],
    )
    with pytest.raises(
        CompileError, match=r"결제액: 측정값에 지표.*column amt이\(가\) 있는 테이블: dw\.pay"
    ):
        compile_spec(KNOWING, asked)


def test_a_table_written_beside_the_inner_rows_is_said_unread_by_either_compiler():
    """A count of the inner rows with another table named still counts them: the table is
    not read, and the answer says so (over.table_ignored), on phase 1 and the plan."""
    from datetime import date

    from knoria_core.query.plan import compile_plan

    named = spec(measures=[Measure(table="dw.pay", aggregation="count", label="결제자 수")])
    said = "결제자 수: 적힌 테이블 dw.pay은(는) 읽지 않고 안쪽 질의의 결과로 셉니다."
    assert said in [n.text for n in compile_spec(KNOWING, named).notes]
    planned = compile_plan(KNOWING, named, today_is=date(2026, 9, 27))
    assert said in [n.text for n in planned.notes]
    # Written as the inner rows: nothing to say.
    assert not [n for n in compile_spec(KNOWING, spec()).notes if n.code == "over.table_ignored"]
