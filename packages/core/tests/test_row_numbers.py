"""The number an expression gives each row, by the conditions that choose it
(core/query/row_numbers.py)."""

from decimal import Decimal

import pytest

from core.query.row_numbers import Number, numbers
from core.query.spec import Expression

T = "plant.repairs"
LATE = {"table": T, "column": "rework", "op": "=", "value": "Y"}
OLD = {"table": "plant.machines", "column": "line", "op": "=", "value": "L1"}
VIA = ["plant.repairs->plant.machines"]
HOURS = {"column": {"table": T, "column": "hours"}}


def of(**node):
    return Expression.model_validate(node)


def n(number):
    return {"number": number}


def case(*branches, otherwise=None):
    of = {"branches": [{"when": when, "then": then} for when, then in branches]}
    return {"case": of | ({} if otherwise is None else {"otherwise": otherwise})}


def mapped(otherwise=None, **values):
    of = {
        "table": T,
        "column": "kind",
        "numbers": [{"value": k, "number": v} for k, v in values.items()],
    }
    return {"mapped": of | ({} if otherwise is None else {"otherwise": otherwise})}


def times(e, by):
    return {"op": "*", "left": e, "right": n(by)}


def read(e, listed=()):
    """Each part of the rows: what is met of each column, and the number there (None: none)."""
    found = []
    for met, number in numbers(of(**e), lambda c: [Decimal(v) for v in listed]):
        rows = [
            " ".join(
                [
                    *([] if holds else ["≠"]),
                    c.column,
                    *([] if c.op == "is null" else ["".join(c.value)]),
                ]
            )
            for c, holds in met
        ]
        what = (
            None
            if number is None
            else (
                str(number.times),
                "hours" if "hours" in "".join(number.of) else "".join(number.of),
            )
        )
        found.append((", ".join(rows), what))
    return found


@pytest.mark.parametrize(
    ("e", "parts"),
    [
        (n(0.2), [("", ("0.2", ""))]),
        (HOURS, [("", ("1", "hours"))]),
        (case((LATE, n(1)), otherwise=n(0)), [("rework Y", ("1", "")), ("≠ rework Y", ("0", ""))]),
        (case((LATE, HOURS)), [("rework Y", ("1", "hours")), ("≠ rework Y", None)]),
        # The first branch that holds.
        (
            case((LATE, n(2)), (OLD, n(1)), otherwise=n(0)),
            [
                ("rework Y", ("2", "")),
                ("≠ rework Y, line L1", ("1", "")),
                ("≠ rework Y, ≠ line L1", ("0", "")),
            ],
        ),
        # A row of no value listed, or of none at all.
        (
            mapped(tyre=1, gas=1, oil=0),
            [("kind tyregas", ("1", "")), ("kind oil", ("0", "")), ("≠ kind tyregasoil", None)],
        ),
        (mapped(tyre=1, otherwise=0.5), [("kind tyre", ("1", "")), ("≠ kind tyre", ("0.5", ""))]),
        # So many times it.
        ({"op": "*", "left": n(100), "right": HOURS}, [("", ("100", "hours"))]),
        ({"op": "/", "left": HOURS, "right": n(4)}, [("", ("0.25", "hours"))]),
        ({"op": "*", "left": times(HOURS, 2), "right": n(3)}, [("", ("6", "hours"))]),
        ({"op": "*", "left": n(2), "right": n(3)}, [("", ("6", ""))]),
        (
            case((LATE, n(1)), otherwise=HOURS),
            [("rework Y", ("1", "")), ("≠ rework Y", ("1", "hours"))],
        ),
        ({"op": "/", "left": HOURS, "right": n(0)}, [("", None)]),
        ({"op": "-", "left": n(1), "right": n(3)}, [("", ("-2", ""))]),
        ({"op": "*", "left": n(0), "right": n(3)}, [("", ("0", ""))]),
        (
            {"op": "+", "left": case((LATE, n(1)), otherwise=n(0)), "right": n(2)},
            [("rework Y", ("3", "")), ("≠ rework Y", ("2", ""))],
        ),
        # No part of it has a number where one of the two has none.
        (
            {"op": "*", "left": case((LATE, n(1))), "right": HOURS},
            [("rework Y", ("1", "hours")), ("≠ rework Y", None)],
        ),
    ],
)
def test_the_rows_by_their_number(e, parts):
    assert read(e) == parts


QTY = {"column": {"table": T, "column": "qty"}}


def by(left, op, right):
    return {"op": op, "left": left, "right": right}


@pytest.mark.parametrize(
    ("e", "times", "what"),
    [
        # 0 of anything a row holds, either way round, and 0 over it.
        (by(n(0), "*", HOURS), "0", []),
        (by(HOURS, "*", n(0)), "0", []),
        (by(n(0), "/", HOURS), "0", []),
        (by(by(HOURS, "/", n(4)), "*", n(0)), "0", []),
        # So many times what it holds, and what it holds of two things in any order.
        (by(n(3), "*", HOURS), "3", ["hours"]),
        (by(HOURS, "/", n(4)), "0.25", ["hours"]),
        (by(by(n(2), "*", HOURS), "*", by(QTY, "*", n(3))), "6", ["hours", "qty"]),
        (by(by(QTY, "*", n(3)), "*", by(n(2), "*", HOURS)), "6", ["hours", "qty"]),
        (by(by(QTY, "*", HOURS), "*", QTY), "1", ["hours", "qty", "qty"]),
        (by(QTY, "*", by(QTY, "*", HOURS)), "1", ["hours", "qty", "qty"]),
        # The same twice, once less, and nothing more or less.
        (by(HOURS, "+", by(n(2), "*", HOURS)), "3", ["hours"]),
        (by(HOURS, "-", by(n(3), "*", HOURS)), "-2", ["hours"]),
        (by(HOURS, "-", HOURS), "0", []),
        (by(HOURS, "+", n(0)), "1", ["hours"]),
        (by(n(0), "+", HOURS), "1", ["hours"]),
        (by(n(0), "-", HOURS), "-1", ["hours"]),
        (by(n(5), "-", n(3)), "2", []),
        (by(n(5), "+", n(3)), "8", []),
        (by(n(5), "-", n(5)), "0", []),
    ],
)
def test_two_numbers_of_a_row_made_one(e, times, what):
    [(met, number)] = numbers(of(**e), lambda c: ())
    names = [Expression.model_validate_json(x).column.column for x in number.of]
    assert (met, number.times, names) == ((), Decimal(times), what)


@pytest.mark.parametrize("op", ["+", "-", "/"])
def test_two_things_a_row_holds_are_one_number_of_its_own(op):
    """Neither of the two, and another than the same the other way round."""
    one, other = (
        numbers(of(**by(a, op, b)), lambda c: ())[0][1] for a, b in ((HOURS, QTY), (QTY, HOURS))
    )
    assert one.times == other.times == 1 and one.of != other.of
    assert not {one.of, other.of} & {numbers(of(**x), lambda c: ())[0][1].of for x in (HOURS, QTY)}


def test_what_is_multiplied_is_told_apart_from_what_is_added_in_it():
    """(hours * qty + hours) * (line * qty + line) is not the same with the two added swapped."""
    line = {"column": {"table": T, "column": "line"}}

    def both(one, other):
        left, right = by(by(HOURS, "*", QTY), "+", one), by(by(line, "*", QTY), "+", other)
        orders = (by(left, "*", right), by(right, "*", left))
        [it] = {numbers(of(**e), lambda c: ())[0][1] for e in orders}
        return it

    assert both(HOURS, line) != both(line, HOURS)


def test_a_number_of_the_row_and_another_are_one_of_its_own():
    plus = {"op": "+", "left": HOURS, "right": n(1)}
    for e in (plus, {"op": "/", "left": n(1), "right": HOURS}, {"sqrt": HOURS}):
        [(met, number)] = numbers(of(**e), lambda c: ())
        assert met == () and number.times == 1 and number.of
    twice = numbers(of(op="*", left=n(2), right=HOURS), lambda c: ())[0][1]
    assert twice.times == 2 and twice.of == numbers(of(**HOURS), lambda c: ())[0][1].of


@pytest.mark.parametrize(
    ("listed", "parts"),
    [
        (["0", "1"], [("hours 1", ("1", "")), ("hours", None), ("≠ hours 1, ≠ hours", ("0", ""))]),
        (
            ["100"],
            [("hours 100", ("100", "")), ("hours", None), ("≠ hours 100, ≠ hours", ("0", ""))],
        ),
        (["0"], [("", ("1", "hours"))]),
        (["1", "2", "0"], [("", ("1", "hours"))]),
        ([], [("", ("1", "hours"))]),
    ],
)
def test_a_flag_is_read_by_its_one_number(listed, parts):
    assert read(HOURS, listed) == parts


def brought(e, way="up", unit=10):
    return {"rounded": {"of": e, "way": way, "unit": unit}}


def test_a_number_known_is_what_it_is_brought_to_where_it_is():
    chosen = case((LATE, n(21)), otherwise=n(0.5))
    for way, numbers_ in (("up", ("30", "10")), ("down", ("20", "0")), ("nearest", ("20", "0"))):
        parts = [("rework Y", (numbers_[0], "")), ("≠ rework Y", (numbers_[1], ""))]
        assert read(brought(chosen, way)) == parts, way
    assert read(brought(case((LATE, n(1))))) == [("rework Y", ("10", "")), ("≠ rework Y", None)]
    # What is made of it after: twice the thirty, and one more than none.
    assert read(times(brought(n(21)), 2)) == [("", ("60", ""))]


def test_what_a_row_holds_brought_to_a_unit_is_a_number_of_its_own():
    def one(e):
        [(met, number)] = numbers(of(**e), lambda c: ())
        assert met == ()
        return number

    up = one(brought(HOURS))
    assert up.times == 1 and up.of and up.of != one(HOURS).of
    # So many times it, whichever is written first; and the same of the same number.
    twice = one({"op": "*", "left": n(2), "right": brought(HOURS)})
    assert twice == one(times(brought(HOURS), 2)) and (twice.times, twice.of) == (2, up.of)
    assert one(by(brought(HOURS), "-", brought(HOURS))) == one(n(0))
    others = [
        brought(HOURS, "down"),
        brought(HOURS, "nearest"),
        brought(HOURS, unit=5),
        brought(QTY),
        brought(times(HOURS, 2)),  # 11 is 20 and 22 is 30: not twice what it is brought to
        times(HOURS, 1),
    ]
    assert len({up.of, *(one(e).of for e in others)}) == 1 + len(others)


def test_a_value_is_of_its_column_by_the_relationship_named():
    line = {"table": "plant.machines", "column": "line", "via": VIA}
    read_as = {"mapped": line | {"numbers": [{"value": "L1", "number": 1}]}}
    for e, listed in ((read_as, ()), ({"column": line}, (Decimal(1),))):
        parts = numbers(of(**e), lambda c, listed=listed: listed)
        ways = [c.via for met, _ in parts for c, _ in met]
        assert ways and ways == [VIA] * len(ways)
        assert parts[0][1] == Number(Decimal(1))


def own(e):
    return Number(Decimal(1), (of(**e).model_dump_json(exclude_none=True),))


def test_past_so_many_parts_it_is_one_number_of_the_rows_own():
    scores = {f"k{i}": i for i in range(12)}
    one = {"op": "+", "left": mapped(**scores), "right": case((LATE, n(1)), otherwise=n(0))}
    assert len(numbers(of(**one), lambda c: ())) == 26
    many = {f"k{i}": i for i in range(63)}
    most = {"op": "+", "left": mapped(**many), "right": case((LATE, n(1)), otherwise=n(0))}
    assert len(numbers(of(**most), lambda c: ())) == 128
    over = case((LATE, most), otherwise=n(0))
    [(met, number)] = numbers(of(**over), lambda c: ())
    assert met == () and number == own(over)
    two = {"op": "+", "left": mapped(**scores), "right": mapped(**scores)}
    [(met, number)] = numbers(of(**two), lambda c: ())
    assert met == () and number == own(two)
