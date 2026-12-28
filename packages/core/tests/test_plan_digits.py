"""Two numbers compare as what they come to, never by the last binary digits their steps left
(definition table compare.digits, D72): a number worked out in doubles is compared at the 15
significant digits a double holds, in a place, in the first n, in a condition on a group, on a
row, on an inner query's figure or on rows elsewhere. A whole number and a decimal compare
exactly at every size, a double as the data holds it, and what is shown is what it was. Each
answer is the interpreter's too (oracle/engine.differ). Synthetic data."""

import math
import random
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from core.knowledge.model import MetricKnowledge
from core.query.exact_numbers import as_told, moved, reach, unmoved
from core.query.plan import answer_rows, compile_plan
from core.query.plan.digits import figures_made
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
DAY = date(2026, 7, 1)
SHOPS = table(
    "store.shops",
    [column("shop_id", "string", "identifier")],
    role="dimension",
    key_columns=["shop_id"],
    key_verified=True,
)
SALES = table(
    "store.sales",
    [
        column("shop_id", "string", "identifier"),
        column("town", "string", "code"),
        column("litres", "double", "measure"),
        column("spilt", "double", "measure"),
        column("units", "bigint", "measure"),
        column("paid", "decimal(30,2)", "measure"),
        column("sold_on", "date", "time"),
    ],
)
KNOWN = snapshot([SHOPS, SALES], [join("store.sales", "store.shops", ("shop_id", "shop_id"))])
# Each shop's litres: A 0.3, B 0.1 + 0.2 (0.30000000000000004 in doubles), C 0.7 + 0.1
# (0.7999999999999999), D 0.8, E none.
LITRES = {"A": [0.3], "B": [0.1, 0.2], "C": [0.7, 0.1], "D": [0.8], "E": [None]}


def sold(litres: dict[str, list[float | None]], **more) -> dict[str, list[tuple]]:
    """A row of each amount; `more`: a column's values by shop, else 0, 1 and 1.00."""

    def of(name: str, shop: str, at: int, otherwise):
        return more[name][shop][at] if name in more else otherwise

    return {
        "store.shops": [(shop,) for shop in litres],
        "store.sales": [
            (
                shop,
                "east" if shop in "AB" else "west",
                x,
                of("spilt", shop, at, 0.0),
                of("units", shop, at, 1),
                of("paid", shop, at, Decimal("1.00")),
                DAY,
            )
            for shop, xs in litres.items()
            for at, x in enumerate(xs)
        ],
    }


ROWS = sold(LITRES)
SHOP = {"table": "store.sales", "column": "shop_id", "label": "shop"}
TOWN = {"table": "store.sales", "column": "town", "label": "town"}


def figure(column_: str | None = "litres", aggregation: str = "sum", **extra) -> dict:
    said = {"table": "store.sales", "column": column_, "aggregation": aggregation}
    return {**said, "label": f"{aggregation} {column_}", **extra}


def made(op: str, of: int = 0, **extra) -> dict:
    return {"label": op, "derive": {"op": op, "of": of, "lowest": False, **extra}}


def asked(*measures: dict, **extra) -> QuerySpec:
    said = {"answerable": True, "measures": list(measures), "dimensions": [SHOP]}
    return QuerySpec.model_validate({**said, **extra})


def answered(spec: QuerySpec, rows=ROWS) -> tuple[str, list[tuple]]:
    """Its SQL, and the rows it answers in their order, the interpreter's too."""
    planned = compile_plan(KNOWN, spec, today_is=T)
    outcome = differ(KNOWN, spec, rows)
    assert outcome.kind == "match", outcome
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, rows), planned.sql))
    return planned.sql, [tuple(r) for r in got]


def shops(got: list[tuple]) -> str:
    return "".join(r[0] for r in got)


# ======================================================================================
# A number beside one written: how far its doubles reach
# ======================================================================================

WRITTEN = ["0.3", "7", "70", "2.5", "0.07", "1", "100", "0.001", "1E+20", "1E-7", "99.9"]
WRITTEN += ["123456789012345", "0.123456789012345", "999999999999999", "9.99999999999999"]


@pytest.mark.parametrize("sign", ["", "-"])
@pytest.mark.parametrize("written", WRITTEN)
def test_a_number_is_past_one_at_its_digits_where_it_is_past_its_reach(written, sign):
    number = Decimal(sign + written)
    held = float(number)
    below, above = (held + float(by) for by in reach(number))
    values = [held]
    for start in (below, held, above):
        up = down = start
        for _ in range(12):
            up, down = math.nextafter(up, math.inf), math.nextafter(down, -math.inf)
            values += [up, down]
    for x in values:
        at_its_digits = float(f"{x:.14e}")
        assert (at_its_digits > held) == (x > above), x
        assert (at_its_digits < held) == (x < below), x
        assert (at_its_digits == held) == (below <= x <= above), x
    # Said shortly: in two digits, whatever the number has.
    assert all(len(by.normalize().as_tuple().digits) <= 2 for by in reach(number))


@pytest.mark.parametrize("written", ["0.3", "7", "100", "1E-7", "-0.5", "-100"])
def test_a_number_moved_by_its_reach_is_read_back_as_the_number(written):
    number = exp.Literal.number(written)
    for by in reach(Decimal(written)):
        said = sqlglot.parse_one(moved(number, by).sql("trino"), dialect="trino")
        assert (found := unmoved(said)) is not None and found.sql("trino") == number.sql("trino")


OTHER = ["0.3 + 0.1", "0.3 + 5E-15", "price + 5E-16", "0.3", "0 + 5E-16", "0.3 * 5E-16"]
# Of more digits than a DOUBLE holds, and past every DOUBLE.
OTHER += ["0.12345678901234567 + 1E-17", "1E+400 + 5", "0.3 + 1E+400"]


@pytest.mark.parametrize("said", OTHER)
def test_any_other_sum_is_what_it_says(said):
    assert unmoved(sqlglot.parse_one(said, dialect="trino")) is None


def test_no_two_numbers_change_places_and_ties_are_whole():
    """What margins do not give: of three numbers each near the next, the first two one and the
    last two one would have the first and the last one as well."""
    drawn = random.Random(7)
    values = [1.0]
    for _ in range(4000):
        values.append(math.nextafter(values[-1], math.inf))
    values += [drawn.uniform(-1, 1) * 10.0 ** drawn.randint(-9, 9) for _ in range(4000)]
    values.sort()
    at_their_digits = [float(f"{x:.14e}") for x in values]
    assert at_their_digits == sorted(at_their_digits)


# ======================================================================================
# A place, the first n, and the order after a tie
# ======================================================================================


def test_shops_of_one_amount_share_a_place_whatever_their_rows_add_up_in():
    _, got = answered(asked(figure(), made("rank"), made("dense_rank"), made("percent_rank")))
    assert {r[0]: r[2:] for r in got} == {
        "C": (1, 1, 0.0),
        "D": (1, 1, 0.0),
        "A": (3, 2, 2 / 3),
        "B": (3, 2, 2 / 3),
        "E": (None, None, None),
    }
    # What is shown is what it was.
    assert {r[0]: r[1] for r in got} == {
        **{"A": 0.3, "B": 0.1 + 0.2, "C": 0.7 + 0.1, "D": 0.8},
        "E": None,
    }


@pytest.mark.parametrize(
    ("first", "kept"),
    [
        ({"top": {"n": 1}}, "C"),  # C and D are one: by their keys
        ({"top": {"n": 3}}, "CDA"),
        ({"top": {"n": 1, "lowest": True}}, "A"),
        ({"top": {"n": 2}, "offset": 1}, "DA"),
        ({"offset": 1}, "DABE"),
        ({"top_per_group": {"dimension": 1, "n": 1}}, "AC"),
    ],
    ids=["first", "first three", "lowest", "after the first", "all but the first", "of each town"],
)
def test_the_first_n_are_taken_by_the_amounts_and_then_by_who_they_are(first, kept):
    dimensions = [SHOP, TOWN] if "top_per_group" in first else [SHOP]
    _, got = answered(asked(figure(), dimensions=dimensions, **first))
    assert sorted(shops(got)) == sorted(kept)


def test_shops_of_one_amount_are_in_the_order_of_what_is_asked_next():
    then = {"measure": 1, "lowest": False}
    more = {"units": {"A": [9], "B": [1, 1], "C": [1, 1], "D": [5], "E": [1]}}
    spec = asked(figure(), figure("units"), sort={"measure": 0, "lowest": False, "then": [then]})
    _, got = answered(spec, sold(LITRES, **more))
    assert shops(got) == "DCABE"


def test_amounts_without_end_share_a_place():
    rows = sold({"A": [math.inf], "B": [math.inf, 1.0], "C": [1.0], "D": [-math.inf]})
    _, got = answered(asked(figure(), made("rank")), rows)
    assert {r[0]: r[2] for r in got} == {"A": 1, "B": 1, "C": 3, "D": 4}


# ======================================================================================
# A condition on a group
# ======================================================================================

HELD = [(">", 0.3, "CD"), ("<=", 0.3, "AB"), ("=", 0.3, "AB"), ("!=", 0.3, "CD")]
HELD += [(">=", 0.8, "CD"), ("<", 0.8, "AB"), ("=", 0.8, "CD"), ("!=", 0.8, "AB")]


@pytest.mark.parametrize(("op", "value", "kept"), HELD)
def test_a_shop_is_past_a_number_where_its_amount_is(op, value, kept):
    sql, got = answered(asked(figure(), compare=[{"measure": 0, "op": op, "value": value}]))
    assert sorted(shops(got)) == sorted(kept)
    # The number asked stays in sight, and nothing is worked out for each shop.
    assert f"{value} " in sql and "format" not in sql.lower()


@pytest.mark.parametrize(("op", "value", "kept"), HELD)
def test_a_label_is_given_where_the_amount_is_past_the_number(op, value, kept):
    when = {"figure": {"measure": 0, "op": op, "value": value}}
    label = {"label": "size", "labels": {"branches": [{"when": when, "label": "yes"}]}}
    _, got = answered(asked(figure(), label))
    assert sorted(r[0] for r in got if r[2] == "yes") == sorted(kept)


def test_an_amount_is_more_or_less_than_nothing_as_it_is():
    """Nothing but 0 is 0 at its digits: 0.3 less 0.1 and 0.2 left a little less than it."""
    rows = sold({"A": [0.1, -0.1], "B": [0.3, -0.1, -0.2], "C": [-0.3, 0.1, 0.2], "D": [5e-324]})
    for op, kept in {">": "CD", ">=": "ACD", "<": "B", "=": "A", "!=": "BCD"}.items():
        spec = asked(figure(), compare=[{"measure": 0, "op": op, "value": 0}])
        sql, got = answered(spec, rows)
        assert sorted(shops(got)) == sorted(kept), op
        assert "0E" not in sql and "format" not in sql.lower()


def test_two_figures_of_a_shop_are_compared_as_what_they_come_to():
    more = {"spilt": {"A": [0.3], "B": [0.3, 0.0], "C": [0.8, 0.0], "D": [0.9], "E": [1.0]}}
    rows = sold(LITRES, **more)
    for op, kept in {"=": "ABC", "<": "D", ">": "", ">=": "ABC", "!=": "D"}.items():
        compared = [{"measure": 0, "op": op, "other": 1}]
        _, got = answered(asked(figure(), figure("spilt"), compare=compared), rows)
        assert sorted(shops(got)) == sorted(kept), op
        turned = [{"measure": 1, "op": op.translate(str.maketrans("<>", "><")), "other": 0}]
        _, got = answered(asked(figure(), figure("spilt"), compare=turned), rows)
        assert sorted(shops(got)) == sorted(kept), op


@pytest.mark.parametrize("beside", ["units", "paid"])
def test_an_amount_is_compared_with_a_whole_number_or_a_decimal_as_what_it_comes_to(beside):
    # 0.7 + 0.1 + 0.2 is 0.9999999999999999 in doubles.
    nought = Decimal("0.00")
    rows = sold(
        {"A": [0.7, 0.1, 0.2], "B": [1.0], "C": [1.5]},
        units={"A": [1, 0, 0], "B": [1], "C": [1]},
        paid={"A": [Decimal("1.00"), nought, nought], "B": [Decimal(1)], "C": [Decimal(1)]},
    )
    for op, kept in {"=": "AB", "<": "", ">": "C", ">=": "ABC"}.items():
        spec = asked(figure(), figure(beside), compare=[{"measure": 0, "op": op, "other": 1}])
        _, got = answered(spec, rows)
        assert sorted(shops(got)) == sorted(kept), op


def test_a_number_of_more_digits_than_a_double_holds_is_the_one_it_comes_to():
    for op, kept in {"=": "AB", ">": "CD", "<=": "AB"}.items():
        spec = asked(figure(), compare=[{"measure": 0, "op": op, "value": 0.1 + 0.2}])
        _, got = answered(spec)
        assert sorted(shops(got)) == sorted(kept), op


def test_how_far_apart_the_amounts_of_a_shop_lie_is_what_it_comes_to():
    # Each 0.2 apart from what they are on average: 0.19999999999999996 of some, in doubles.
    rows = sold({"A": [1.0, 1.4], "B": [0.1, 0.5], "C": [0.3, 0.7], "D": [2.2, 2.6]})
    alike = [{"measure": 0, "op": "=", "value": 0.2}]
    _, got = answered(asked(figure(aggregation="stddev_pop"), compare=alike), rows)
    assert sorted(shops(got)) == ["A", "B", "C", "D"]


def test_a_defined_amount_for_each_is_what_it_comes_to():
    # 0.30 over 3 is 0.09999999999999999 in doubles.
    of = {"table": "store.sales", "target_column": "units", "aggregation": "count_distinct"}
    of["time_column"] = "sold_on"
    kinds = MetricKnowledge(id="store.sales.kinds", name="kinds", label="kinds", **of)
    each = {**of, "target_column": "paid", "aggregation": "sum", "divide_by": kinds.id}
    paid = MetricKnowledge(id="store.sales.paid_each", name="paid_each", label="paid each", **each)
    known = KNOWN.model_copy(update={"metrics": [kinds, paid]})
    rows = sold({"A": [1.0] * 3}, units={"A": [1, 2, 3]}, paid={"A": [Decimal("0.10")] * 3})
    for op, kept in {">=": 1, "<": 0, "=": 1}.items():
        measure = {"metric": paid.id, "label": "paid each"}
        spec = asked(measure, compare=[{"measure": 0, "op": op, "value": 0.1}])
        outcome = differ(known, spec, rows)
        assert outcome.kind == "match", outcome
        sql = compile_plan(known, spec, today_is=T).sql
        assert len(_ran(loaded(known, rows), sql)) == kept, op


def test_a_number_made_of_others_is_past_one_where_what_it_comes_to_is():
    # 7 of 100, times 100: 7.000000000000001 in doubles.
    seven = {"op": "*", "left": {"op": "/", "left": {"measure": 0}, "right": {"measure": 1}}}
    formula = {"label": "in 100", "derive": {"op": "formula", "of": 0}}
    formula["derive"]["formula"] = {**seven, "right": {"number": 100}}
    rows = sold({"A": [1.0], "B": [1.0]}, units={"A": [7], "B": [8]}, paid=_paid("100", "100"))
    spec = asked(figure("units"), figure("paid"), formula)
    for op, kept in {">": "B", ">=": "AB", "<=": "A"}.items():
        compared = spec.model_copy(
            update={"compare": asked(compare=[{"measure": 2, "op": op, "value": 7}]).compare}
        )
        _, got = answered(compared, rows)
        assert sorted(shops(got)) == sorted(kept), op


def test_a_quotient_of_figures_is_past_a_number_where_what_it_comes_to_is():
    # 0.30 over 3, and 7 over 100 times 100: 0.09999999999999999 and 7.000000000000001.
    rows = sold({"A": [1.0]}, units={"A": [3]}, paid=_paid("0.30"))
    each = {**made("ratio", 0, other=1), "label": "each"}
    for op, kept in {">=": "A", "<": "", "=": "A"}.items():
        spec = asked(figure("paid"), figure("units"), each)
        compared = asked(compare=[{"measure": 2, "op": op, "value": 0.1}]).compare
        _, got = answered(spec.model_copy(update={"compare": compared}), rows)
        assert shops(got) == kept, op
    hundredth = {"op": "/", "left": {"measure": 0}, "right": {"number": 100}}
    formula = {"label": "in 100", "derive": {"op": "formula", "of": 0}}
    formula["derive"]["formula"] = {"op": "*", "left": hundredth, "right": {"number": 100}}
    tenth = {"op": "*", "left": {"measure": 0}, "right": {"number": 0.1}}
    tenths = {"label": "tenths", "derive": {"op": "formula", "of": 0, "formula": tenth}}
    past = [{"measure": 1, "op": ">", "value": 0.3}]  # 3 of them are 0.30000000000000004
    _, got = answered(asked(figure("units"), tenths, compare=past), rows)
    assert got == []
    past = [{"measure": 1, "op": ">", "value": 7}]
    _, got = answered(
        asked(figure("units"), formula, compare=past), sold({"A": [1.0]}, units={"A": [7]})
    )
    assert got == []


def _paid(*amounts: str) -> dict[str, list[Decimal]]:
    return {shop: [Decimal(x)] for shop, x in zip("ABCDE", amounts, strict=False)}


def test_what_a_difference_lost_is_not_made_up():
    # 0.3 - (0.1 + 0.2) has no digit left that is right: it is less than 0, as it is worked out.
    more = {"spilt": {"A": [0.3], "B": [0.3, 0.0], "C": [0.8, 0.0], "D": [0.8], "E": [1.0]}}
    left = made("difference", 1, other=0)
    spec = asked(figure(), figure("spilt"), left, compare=[{"measure": 2, "op": "<", "value": 0}])
    sql, got = answered(spec, sold(LITRES, **more))
    assert shops(got) == "B" and "< 0" in sql


# ======================================================================================
# A condition on a row, on an inner query's figure, on rows elsewhere
# ======================================================================================


def test_a_number_of_the_row_is_past_one_where_it_is():
    rows = sold({"A": [0.1], "B": [0.3], "C": [0.4]}, spilt={"A": [0.2], "B": [0.0], "C": [0.0]})
    both = {"op": "+", "left": _of("litres"), "right": _of("spilt")}
    for op, kept in {">": "C", "=": "AB", "<=": "AB", "!=": "C"}.items():
        past = {"compared": {"expression": both, "op": op, "value": 0.3}}
        sql, got = answered(asked(figure("units"), filters=[past]), rows)
        assert sorted(shops(got)) == sorted(kept), op
        assert "format" not in sql.lower()  # nothing is worked out for each row
    beside = {"compared": {"expression": both, "op": "=", "other": {"number": 0.3}}}
    _, got = answered(asked(figure("units"), filters=[beside]), rows)
    assert sorted(shops(got)) == ["A", "B"]


@pytest.mark.parametrize(
    ("expression", "litres", "units", "value", "past"),
    [
        (lambda: {"op": "*", "left": _of("litres"), "right": _of("units")}, 0.1, 3, 0.3, False),
        (lambda: _hundredth(_of("units")), 1.0, 7, 7, False),
        (lambda: _applied("power", {"number": 2}), 0.1, 1, 0.01, False),
        (lambda: {"sqrt": _of("litres")}, 0.2209, 1, 0.47, False),  # 0.47000000000000003
        (lambda: _applied("abs"), 0.1 + 0.2, 1, 0.3, True),  # as the data holds it
    ],
    ids=["a product", "a quotient", "a power", "a root", "without its sign"],
)
def test_what_is_made_of_a_row_s_numbers_is_past_one_where_what_it_comes_to_is(
    expression, litres, units, value, past
):
    compared = {"compared": {"expression": expression(), "op": ">", "value": value}}
    rows = sold({"A": [litres]}, units={"A": [units]})
    _, got = answered(asked(figure("units"), filters=[compared]), rows)
    assert shops(got) == ("A" if past else "")


def _hundredth(of: dict) -> dict:
    """So many of 100, times 100: of 7, 7.000000000000001 in doubles."""
    part = {"op": "/", "left": of, "right": {"number": 100}}
    return {"op": "*", "left": part, "right": {"number": 100}}


def _applied(name: str, by: dict | None = None) -> dict:
    return {"applied": {"name": name, "of": _of("litres"), **({} if by is None else {"by": by})}}


def _of(name: str) -> dict:
    return {"column": {"table": "store.sales", "column": name}}


EACH_SHOP = {"measures": [figure()], "dimensions": [SHOP]}
SO_MANY = {"table": "over", "column": None, "aggregation": "count", "label": "shops"}


def over(inner: dict, *measures: dict, **extra) -> QuerySpec:
    return asked(*measures, over=inner, dimensions=[], **extra)


@pytest.mark.parametrize(("op", "value", "kept"), [h for h in HELD if h[0] != "!="])
def test_the_shops_an_outer_question_counts_are_those_whose_amount_is_past(op, value, kept):
    past = {"table": "over", "column": "m0", "op": op, "value": str(value)}
    _, got = answered(over(EACH_SHOP, SO_MANY, filters=[past]))
    assert got == [(len(kept),)]


def test_the_most_an_outer_question_finds_is_the_amount_it_comes_to():
    most = {"table": "over", "column": "m0", "aggregation": "max", "label": "most"}
    rows = sold({"A": [0.3], "B": [0.1, 0.2]})
    for op, kept in {">": 0, "<=": 1, "=": 1}.items():
        compared = [{"measure": 0, "op": op, "value": 0.3}]
        _, got = answered(over(EACH_SHOP, most, compare=compared), rows)
        assert len(got) == kept, op


def test_the_first_shops_an_outer_question_reads_are_taken_by_their_amounts():
    units = {"A": [1], "B": [1, 1], "C": [10, 10], "D": [500], "E": [1]}
    inner = {**EACH_SHOP, "measures": [figure(), figure("units")], "top": {"n": 1}}
    summed = {"table": "over", "column": "m1", "aggregation": "sum", "label": "units"}
    _, got = answered(over(inner, summed), sold(LITRES, units=units))
    assert got == [(20,)]  # C, before D by who it is


def test_the_first_town_of_an_outer_question_is_taken_by_what_its_shops_add_up_to():
    # East: 0.3 and 0.1 + 0.2 and 0.2. West: 0.8. One amount, and the first of them by its name.
    rows = sold({"A": [0.3], "B": [0.1, 0.2, 0.2], "C": [0.7, 0.1]})
    inner = {**EACH_SHOP, "dimensions": [SHOP, TOWN]}
    town = {"table": "over", "column": "d1", "label": "town"}
    summed = {"table": "over", "column": "m0", "aggregation": "sum", "label": "litres"}
    for lowest in (False, True):
        first = {"top": {"n": 1, "lowest": lowest}}
        _, got = answered(asked(summed, over=inner, dimensions=[town], **first), rows)
        assert [r[0] for r in got] == ["east"], lowest


def test_the_top_share_is_taken_by_the_amounts():
    units = {"A": [1], "B": [1, 1], "C": [10, 10], "D": [500], "E": [1]}
    inner = {**EACH_SHOP, "measures": [figure(), figure("units")]}
    summed = {"table": "over", "column": "m1", "aggregation": "sum", "label": "units"}
    spec = over(inner, {**summed, "ranked_by": "m0"}, top_share={"percents": [25], "label": "top"})
    _, got = answered(spec, sold(LITRES, units=units))
    assert [r[-1] for r in got] == [20]  # of C and D, one: C by who it is


@pytest.mark.parametrize("aggregation", ["sum", "avg"])
def test_rows_elsewhere_come_to_a_number_where_what_they_add_up_to_does(aggregation):
    value = 0.3 if aggregation == "sum" else 0.15
    rows = sold({"A": [value], "B": [0.1, 0.2], "C": [0.7, 0.1], "D": [0.8]})
    shop = {"table": "store.shops", "column": "shop_id", "label": "shop"}
    counted = {"table": "store.shops", "column": None, "aggregation": "count", "label": "n"}
    for op, kept in {">": "CD", "<=": "AB", "=": "AB", "!=": "CD"}.items():
        come_to = {"aggregation": aggregation, "column": "litres", "op": op, "value": value}
        there = {"table": "store.sales", "having": come_to}
        _, got = answered(asked(counted, dimensions=[shop], rows_in=[there]), rows)
        assert sorted(shops(got)) == sorted(kept), op
    # How many amounts there are is a whole number, whatever they are.
    many = {"aggregation": "count_distinct", "column": "litres", "op": ">", "value": 1}
    asks = asked(counted, dimensions=[shop], rows_in=[{"table": "store.sales", "having": many}])
    sql, got = answered(asks, rows)
    assert sorted(shops(got)) == ["B", "C"] and "> 1.0)" in sql


# ======================================================================================
# What is compared as it is
# ======================================================================================


def test_whole_numbers_and_decimals_are_apart_at_every_size():
    units = {"A": [2**53], "B": [2**53, 1], "C": [1], "D": [1]}
    paid = _paid("123456789012345678.01", "123456789012345678.02", "1", "1")
    paid["B"].append(Decimal(0))
    rows = sold({"A": [1.0], "B": [1.0, 1.0], "C": [1.0], "D": [1.0]}, units=units, paid=paid)
    for name in ("units", "paid"):
        spec = asked(figure(name), made("rank"), top={"n": 1})
        sql, got = answered(spec, rows)
        assert [(r[0], r[2]) for r in got] == [("B", 1)]
        assert "format" not in sql.lower()


def test_a_number_the_data_holds_and_a_quotient_of_counts_are_compared_as_they_are():
    # The most of a shop's amounts is one of them, apart from its neighbour as the data has it.
    rows = sold({"A": [0.3], "B": [0.1 + 0.2, 0.1], "C": [0.2]})
    sql, got = answered(asked(figure(aggregation="max"), made("rank")), rows)
    assert {r[0]: r[2] for r in got} == {"B": 1, "A": 2, "C": 3}
    assert "format" not in sql.lower()
    counts = [figure("units"), figure(None, "count"), made("ratio", 0, other=1), made("rank", 2)]
    sql, _ = answered(asked(*counts, top={"n": 2, "measure": 2}), ROWS)
    assert "format" not in sql.lower()
    sql, _ = answered(asked(figure("units", "avg"), made("rank")), ROWS)
    assert "format" not in sql.lower()


def test_a_whole_number_and_a_held_double_are_past_a_number_as_they_are():
    more = {"units": {"A": [2**53], "B": [2**53 + 1], "C": [1]}}
    rows = sold({"A": [0.1 + 0.2], "B": [0.3], "C": [0.2]}, **more)
    for of, value, op, kept in (
        (figure("units"), 2.0**53, ">", "B"),
        (figure("units"), 2.0**53, "=", "A"),
        (figure("units", "max"), 2.0**53, "<=", "AC"),
        (figure(aggregation="max"), 0.3, ">", "A"),
        (figure(aggregation="max"), 0.3, "=", "B"),
    ):
        _, got = answered(asked(of, compare=[{"measure": 0, "op": op, "value": value}]), rows)
        assert sorted(shops(got)) == sorted(kept), (of["label"], op)


def test_rows_only_shown_in_an_order_are_in_the_order_of_their_numbers_as_they_are():
    """No first n is asked: what a limit alone cuts is told, and nothing is worked out for it."""
    sql, got = answered(asked(figure()))
    assert "format" not in sql.lower()
    assert set(shops(got)[:2]) == {"C", "D"} and set(shops(got)[2:4]) == {"A", "B"}


# ======================================================================================
# How each figure is made
# ======================================================================================

VISITS = table(
    "store.visits",
    [
        column("visit_id", "string", "identifier"),
        column("shop_id", "string", "identifier"),
        column("came_at", "timestamp", "time"),
        column("left_at", "timestamp", "time"),
        column("came_on", "date", "time"),
        column("left_on", "date", "time"),
        column("litres", "double", "measure"),
        column("units", "bigint", "measure"),
        column("paid", "decimal(12,2)", "measure"),
    ],
    key_columns=["visit_id"],
    key_verified=True,
)
VISITED = snapshot(
    [SHOPS, SALES, VISITS],
    [join(x, "store.shops", ("shop_id", "shop_id")) for x in ("store.sales", "store.visits")],
)


def _seen(of: str | None, aggregation: str = "sum", **extra) -> dict:
    return figure(of, aggregation, **{"table": "store.visits", "label": f"{of} {extra}", **extra})


def _at(name: str) -> dict:
    return {"table": "store.visits", "column": name}


def _made_of(name: str) -> dict:
    return {"column": _at(name)}


def _number_of(expression: dict, aggregation: str = "max") -> dict:
    return _seen(None, aggregation, expression=expression)


def _does(name: str, of: str, **by) -> dict:
    return {"applied": {"name": name, "of": _made_of(of), **by}}


def _by_formula(op: str, right: dict) -> dict:
    formula = {"op": op, "left": {"measure": 0}, "right": right}
    return {"label": "n", "derive": {"op": "formula", "of": 0, "formula": formula}}


HOURS = {"elapsed": {"start": _made_of("came_at"), "end": _made_of("left_at"), "unit": "hour"}}
DAYS = {"elapsed": {"start": _made_of("came_on"), "end": _made_of("left_on"), "unit": "day"}}
TIMES = {"op": "*", "left": _made_of("litres"), "right": _made_of("units")}
CUT = {"rounded": {"of": _made_of("litres"), "way": "down", "unit": 0.1}}
UNITS, PAID, LITRES_ = _seen("units"), _seen("paid"), _seen("litres")
EACH = {
    "WHOLE": [
        [_seen(None, "count")],
        [_seen("litres", "count_distinct")],
        [UNITS],
        [_seen("units", "max")],
        [_seen("units", "median")],
        [_seen(None, "sum", between={"start": _at("came_on"), "end": _at("left_on")})],
        [_number_of(DAYS, "sum")],
        [_number_of(_does("abs", "units"), "sum")],
        [LITRES_, made("rank")],
        [UNITS, _by_formula("+", {"number": 1})],
        [UNITS, _seen("units", "max"), made("difference", 0, other=1)],
    ],
    "DECIMAL": [
        [PAID],
        [_seen("paid", "min")],
        [_number_of(CUT, "sum")],
        [_number_of({"op": "*", "left": _made_of("units"), "right": {"number": 0.1}}, "sum")],
    ],
    "NEAREST": [
        [_seen("litres", "max")],
        [_seen("units", "avg")],
        [_number_of(HOURS)],
        [_seen(None, "max", gap={"by": "came_at", "per": "shop_id", "unit": "hour"})],
        [_number_of(_does("abs", "litres"))],
        [_number_of({"sqrt": _made_of("units")})],
        [_number_of({"op": "/", "left": _made_of("units"), "right": {"number": 3}})],
        [UNITS, _seen(None, "count"), made("ratio", 0, other=1)],
        [UNITS, _by_formula("/", {"number": 3})],
        [LITRES_, made("percent_rank")],
        [LITRES_, made("cume_dist")],
        [PAID, _seen("paid", "max"), made("difference", 0, other=1)],  # exact, shown as a DOUBLE
    ],
    "WORKED_OUT": [
        [LITRES_],
        [_seen("litres", "median")],
        [_seen("paid", "avg")],
        [_seen("units", "stddev_pop")],
        [_number_of(HOURS, "sum")],
        [_number_of(TIMES)],
        [_number_of({"sqrt": _made_of("litres")})],
        [_number_of(_does("power", "units", by={"number": 2}))],
        [_number_of({"op": "/", "left": _made_of("paid"), "right": {"number": 3}})],
        [PAID, UNITS, made("ratio", 0, other=1)],
        [UNITS, _by_formula("*", {"number": 0.1})],
        [LITRES_, UNITS, made("difference", 0, other=1)],
    ],
}
MONTH = {"table": "store.visits", "column": "came_on", "label": "month", "time_grain": "month"}
ALONG = {
    "WHOLE": [(UNITS, "previous"), (UNITS, "running_total")],
    "DECIMAL": [(PAID, "previous"), (PAID, "running_total")],
    "NEAREST": [
        (_seen("litres", "max"), "previous"),
        (UNITS, "moving_average"),
        (UNITS, "change_rate"),
    ],
    "WORKED_OUT": [
        (LITRES_, "previous"),
        (LITRES_, "running_total"),
        (PAID, "moving_average"),
        (PAID, "change_rate"),
    ],
}


def _how(monkeypatch, spec: QuerySpec, known=VISITED) -> dict[str, str]:
    """How the figures of a question's own rows are made, as its SQL is written by it."""
    found: list[dict] = []

    def watched(plan):
        at = len(found)
        found.append({})
        found[at] = figures_made(plan)
        return found[at]

    monkeypatch.setattr("core.query.plan.lower_nodes.figures_made", watched)
    compile_plan(known, spec, today_is=T)
    return {name: made_.name for name, made_ in found[0].items()}


@pytest.mark.parametrize(
    ("measures", "how"), [(m, how) for how, asks in EACH.items() for m in asks]
)
def test_a_figure_is_made_as_what_it_is_of(monkeypatch, measures, how):
    shop = [{**SHOP, "table": "store.visits"}]
    found = _how(monkeypatch, asked(*measures, dimensions=shop))
    assert found[f"m{len(measures) - 1}"] == how


@pytest.mark.parametrize(
    ("of", "op", "how"), [(of, op, how) for how, asks in ALONG.items() for of, op in asks]
)
def test_a_figure_along_time_is_made_as_what_it_is_of(monkeypatch, of, op, how):
    more = {"periods": 3} if op == "moving_average" else {}
    along = {"label": op, "derive": {"op": op, "of": 0, **more}}
    period = {"start": "2026-01-01", "end": "2026-06-30", "column": _at("came_on")}
    found = _how(monkeypatch, asked(of, along, dimensions=[MONTH], period=period))
    assert found["m1"] == how


def test_a_figure_of_an_inner_question_is_read_as_it_is_made(monkeypatch):
    """A decimal is one still where another question adds it up, and its sum a DOUBLE where it is
    shown: the decimal rounded once, and more than once where that is added up in turn."""
    inner = [{**SHOP, "table": "store.visits"}, MONTH]
    month = {"table": "over", "column": "d1", "label": "month", "time_grain": "month"}
    added = {"label": "so far", "derive": {"op": "running_total", "of": 0}}
    for of, how in (
        (UNITS, ("WHOLE", "WHOLE", "WHOLE")),
        (PAID, ("NEAREST", "NEAREST", "WORKED_OUT")),
        (LITRES_, ("WORKED_OUT", "WORKED_OUT", "WORKED_OUT")),
        (_seen("litres", "max"), ("WORKED_OUT", "NEAREST", "WORKED_OUT")),
    ):
        each = [
            {"table": "over", "column": "m0", "aggregation": a, "label": a} for a in ("sum", "max")
        ]
        asks = asked(*each, added, over={"measures": [of], "dimensions": inner}, dimensions=[month])
        found = _how(monkeypatch, asks)
        assert (found["m0"], found["m1"], found["m2"]) == how, of["label"]


def test_a_defined_ratio_is_made_as_the_two_it_is_of(monkeypatch):
    def defined(name: str, of: str, aggregation: str, table_: str = "store.visits", **extra):
        return MetricKnowledge(
            **{"id": f"{table_}.{name}", "name": name, "label": name, "table": table_},
            **{"target_column": of, "aggregation": aggregation, "time_column": None, **extra},
        )

    visits = defined("visits", "visit_id", "count_distinct")
    sold_ = defined("kinds", "units", "count_distinct", "store.sales", time_column="sold_on")
    known = VISITED.model_copy(
        update={
            "metrics": [
                *(visits, sold_),
                defined("units_each", "units", "sum", divide_by=visits.id),
                defined("paid_each", "paid", "sum", divide_by=visits.id),
                defined("units_of_kinds", "units", "sum", divide_by=sold_.id),
                defined("paid_of_kinds", "paid", "sum", divide_by=sold_.id),
            ]
        }
    )
    for name, how in (
        ("units_each", "NEAREST"),
        ("paid_each", "WORKED_OUT"),
        ("units_of_kinds", "NEAREST"),  # of another table's rows
        ("paid_of_kinds", "WORKED_OUT"),
    ):
        measure = {"metric": f"store.visits.{name}", "label": name}
        shop = [{"table": "store.shops", "column": "shop_id", "label": "shop"}]
        assert _how(monkeypatch, asked(measure, dimensions=shop), known)["m0"] == how, name


# ======================================================================================
# What a reader of the SQL is told: the number as it was asked
# ======================================================================================

AT = "TRY_CAST(FORMAT('%.14e', {}) AS DOUBLE)"


@pytest.mark.parametrize(
    ("sql", "said"),
    [
        (
            "SELECT s, SUM(x) AS n FROM t GROUP BY 1 "
            f"ORDER BY {AT.format('SUM(x)')} DESC, 1 LIMIT 3",
            "SELECT s, SUM(x) AS n FROM t GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 3",
        ),
        (
            f"SELECT s FROM t GROUP BY 1 ORDER BY {AT.format('SUM(x)')} DESC LIMIT 3",
            "SELECT s FROM t GROUP BY 1 ORDER BY SUM(x) DESC LIMIT 3",
        ),
        (
            f"SELECT s, RANK() OVER (ORDER BY {AT.format('n')} DESC) AS p FROM t",
            "SELECT s, RANK() OVER (ORDER BY n DESC) AS p FROM t",
        ),
        (
            f"SELECT s FROM t WHERE {AT.format('a')} < {AT.format('b')}",
            "SELECT s FROM t WHERE a < b",
        ),
        (f"SELECT s FROM t WHERE {AT.format('a')} IN (1, 2)", "SELECT s FROM t WHERE a IN (1, 2)"),
        ("SELECT s FROM t WHERE x > 0.3 + 5E-16", "SELECT s FROM t WHERE x > 0.3"),
        (
            "SELECT s FROM t WHERE x <= CAST('0.5' AS DECIMAL(2, 1)) + 4E-16",
            "SELECT s FROM t WHERE x <= CAST('0.5' AS DECIMAL(2, 1))",
        ),
        (
            "SELECT s FROM t WHERE x BETWEEN 0.3 - 4.4E-16 AND 0.3 + 5E-16",
            "SELECT s FROM t WHERE x = 0.3",
        ),
        (
            "SELECT s FROM t WHERE NOT x BETWEEN 0.3 - 4.4E-16 AND 0.3 + 5E-16",
            "SELECT s FROM t WHERE NOT x = 0.3",
        ),
    ],
    ids=["output key", "key", "place", "beside", "among", "above", "decimal", "alike", "unlike"],
)  # fmt: skip
def test_the_sql_is_told_with_the_numbers_as_they_were_asked(sql, said):
    assert as_told(sql) == said


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT FORMAT('%.2f', x) AS n FROM t WHERE x > 0.3 ORDER BY FORMAT('%.2f', x)",
        "SELECT s FROM t WHERE x BETWEEN 0.3 AND 0.4 AND y > 0.3 + 0.1",
        f"SELECT {AT.format('x')} AS n FROM t",  # shown at its digits: what it shows
        "",
        "SELECT FROM WHERE (",
    ],
    ids=["another format", "written so", "shown", "nothing", "not read"],
)
def test_any_other_sql_is_told_as_it_is(sql):
    assert as_told(sql) == sql


def test_a_plan_is_told_as_it_was_asked():
    when = {"figure": {"measure": 0, "op": ">=", "value": 0.8}}
    label = {"label": "size", "labels": {"branches": [{"when": when, "label": "large"}]}}
    past = [{"measure": 0, "op": op, "value": 0.3} for op in (">", "!=")]
    planned = compile_plan(
        KNOWN, asked(figure(), made("rank"), label, compare=past, top={"n": 3}), today_is=T
    ).sql
    said = as_told(planned)
    for asks, digits in ((planned, True), (said, False)):
        assert ("FORMAT(" in asks) is digits and ("E-16" in asks) is digits
    assert "> 0.3" in said and "= 0.3" in said and ">= 0.8" in said
