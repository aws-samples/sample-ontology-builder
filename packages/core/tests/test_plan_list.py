"""Values joined in one text through the plan compiler (definition table agg.list): each
group's values of one column, a row's each time and one of none left out, in the order the
question says or by the value, joined by the separator; a group of no value NULL. Run on
DuckDB as Trino runs it and held to the interpreter's count. The form the question's
outputs are recorded in (asked_outputs: joined text, a JSON array, a value a row) changes
none of it."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.asked_outputs import AskedOutput, Form
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    InnerQuery,
    Measure,
    MeasureCompare,
    Period,
    QuerySpec,
    Top,
)

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import compare
from oracle.interpreter import Undefined, interpret
from test_plan_resolve import SHOP, T
from test_query_semantics import _plain, _ran, loaded

ROWS = {
    "dw.orders": [
        # base_dt, ordered_on, shipped_on, user_id, status, amt
        ("20260701", date(2026, 7, 1), date(2026, 7, 9), "u2", "OK", 5.0),
        ("20260702", date(2026, 7, 2), date(2026, 7, 8), "u1", "OK", 1.0),
        ("20260703", date(2026, 7, 3), None, "u3", "OK", 9.0),
        ("20260704", date(2026, 7, 4), date(2026, 7, 7), "u1", "CANCEL", 7.0),
        ("20260705", date(2026, 7, 5), date(2026, 7, 6), None, "OK", 3.0),
        ("20260706", date(2026, 7, 6), date(2026, 7, 9), "u2", "OK", 2.0),
    ],
    "dw.users": [],
    "dw.guilds": [],
    "dw.logs": [],
    "dw.daily": [],
}


# The orders' month, by the day ordered (no period reads the newest partition alone).
JULY = Period(
    start=date(2026, 7, 1),
    end=date(2026, 7, 31),
    column=ColumnRef(table="dw.orders", column="ordered_on"),
)


def _asked(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, period=JULY, **fields)


def _joined(**extra) -> Measure:
    return Measure(
        table="dw.orders", aggregation="list", column="user_id", label="사용자들", **extra
    )


def _answer(spec: QuerySpec, rows: dict[str, list[tuple]] = ROWS) -> list[tuple]:
    """The compiled answer on DuckDB, held to the interpreter's."""
    c = compile_plan(SHOP, spec, today_is=T)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, rows), c.sql)]
    assert compare(interpret(SHOP, spec, rows), got) is None, got
    return got


def test_every_row_s_value_is_joined_in_the_value_s_order_with_its_repeats_and_no_empty_one():
    """No order said: by the value. u2's two orders are said twice; the cancelled order is
    the table's rule's, and the order of no user has no value to join."""
    got = _answer(_asked(measures=[_joined()]))
    assert got == [("u1, u2, u2, u3",)]
    c = compile_plan(SHOP, _asked(measures=[_joined()]), today_is=T)
    assert "array_join(array_agg(" in c.sql.lower()


def test_the_order_said_joins_them_from_the_largest_when_descending_and_the_separator_said():
    shipped = _joined(by="shipped_on", descending=True, separator=" | ")
    # 7/9 twice (u2, u2: equal days by the value), then 7/8 (u1); u3's of no day last.
    assert _answer(_asked(measures=[shipped])) == [("u2 | u2 | u1 | u3",)]
    ascending = _joined(by="amt")
    assert _answer(_asked(measures=[ascending])) == [("u1, u2, u2, u3",)]
    largest = _joined(by="amt", descending=True)
    assert _answer(_asked(measures=[largest])) == [("u3, u2, u2, u1",)]


def test_each_group_joins_its_own_and_a_group_of_no_value_is_null():
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    by_day = Measure(
        table="dw.orders",
        aggregation="list",
        column="user_id",
        label="사용자들",
        filters=[Condition(table="dw.orders", column="amt", op=">", value="2")],
    )
    spec = _asked(
        measures=[count, by_day],
        dimensions=[Dimension(table="dw.orders", column="shipped_on", label="출고일")],
    )
    got = sorted(_answer(spec), key=lambda r: (r[0] is None, r[0]))
    # 7/8's one order (amt 1) is not above 2: its group joins nothing.
    assert got == [
        (date(2026, 7, 6), 1, None),
        (date(2026, 7, 8), 1, None),
        (date(2026, 7, 9), 2, "u2"),
        (None, 1, "u3"),
    ]


def test_the_first_n_of_an_inner_query_are_joined_in_their_ranking_s_order():
    """ "The top-2 users by amount, joined in one comma-separated string": the inner query's
    top, the outer figure joining its subjects by their figure, highest first."""
    inner = InnerQuery(
        measures=[Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")],
        dimensions=[Dimension(table="dw.orders", column="user_id", label="사용자")],
        top=Top(n=2),
        period=JULY,
    )
    joined = Measure(
        table="over", aggregation="list", column="d0", by="m0", descending=True, label="상위"
    )
    spec = QuerySpec(answerable=True, over=inner, measures=[joined])
    # u3 9.0, u2 7.0, then u1 1.0 (its 7.0 is cancelled) and the order of no user 3.0.
    assert _answer(spec) == [("u3, u2",)]


@pytest.mark.parametrize(
    ("measure", "code"),
    [
        # A list joins a column's values: none named is refused, as for any figure.
        (Measure(table="dw.orders", aggregation="list", label="값들"), "measure.needs_column"),
        # A fraction's text is the engine's own (Trino writes 1.5E0): not planned.
        (
            Measure(table="dw.orders", aggregation="list", column="amt", label="값들"),
            "plan.unplanned",
        ),
    ],
)
def test_a_list_of_no_column_or_of_fractions_is_refused(measure, code):
    spec = _asked(measures=[measure])
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, spec, today_is=T)
    assert refused.value.code == code
    with pytest.raises(Undefined):
        interpret(SHOP, spec, ROWS)


def test_values_joined_compare_with_no_number():
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    spec = _asked(
        measures=[count, _joined()],
        dimensions=[Dimension(table="dw.orders", column="status", label="상태")],
        compare=[MeasureCompare(measure=1, op=">", value=1)],
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, spec, today_is=T)
    assert refused.value.code == "compare.unlike"
    with pytest.raises(Undefined) as undefined:
        interpret(SHOP, spec, ROWS)
    assert undefined.value.code == "compare.unlike"


@pytest.mark.parametrize("field", [{"descending": True}, {"separator": "; "}])
def test_a_list_s_own_fields_on_another_figure_are_not_read_silently(field):
    count = Measure(table="dw.orders", aggregation="count", label="건수", **field)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, _asked(measures=[count]), today_is=T)
    assert refused.value.code == "plan.unplanned"


def _recorded(asked: str, form: Form = "value", separator: str = "") -> AskedOutput:
    return AskedOutput(asked=asked, column="사용자들", form=form, separator=separator)


@pytest.mark.parametrize(
    "recorded",
    [
        _recorded("users, comma-separated", "joined", separator=", "),
        _recorded("users separated by semicolons", "joined", separator="; "),
        _recorded("users as a JSON array", "list"),
        _recorded("the users"),
    ],
)
def test_the_form_its_writer_records_changes_no_join_s_order_repeats_or_empty_values(recorded):
    # The join's own fields say its order, its repeats kept and its empty values left out;
    # what the record says the person asked is checked against them, never compiled.
    for measure in (_joined(), _joined(separator="; "), _joined(by="amt", descending=True)):
        plain = _asked(measures=[measure])
        held = _asked(measures=[measure], outputs=[recorded])
        assert compile_plan(SHOP, held, today_is=T).sql == compile_plan(SHOP, plain, today_is=T).sql
        assert _answer(held) == _answer(plain)


def test_values_holding_the_separator_a_quote_or_a_backslash_are_joined_as_they_are():
    """Joined text holds each value as it is, neither quoted nor escaped: the person asked
    for text; a JSON array is the form that keeps each value's edges (asked_outputs)."""
    odd = ["a, b", 'c"d', "e\\f", "it's"]
    orders = [
        (f"2026070{i}", date(2026, 7, i), None, user, "OK", 1.0)
        for i, user in enumerate(odd, start=1)
    ]
    rows = ROWS | {"dw.orders": orders}
    assert _answer(_asked(measures=[_joined()]), rows) == [(", ".join(sorted(odd)),)]
    assert _answer(_asked(measures=[_joined(separator="; ")]), rows) == [("; ".join(sorted(odd)),)]
