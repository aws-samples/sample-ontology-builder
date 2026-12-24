"""Two readings of a document's words compared by what they compute (core.query.
same_figures): a pattern by the texts it keeps, the classes of a row by the rows of each."""

import pytest

from core.query.same_figures import classes_alike, conditions_alike
from core.query.spec import Condition, Labels


def rows(column: str, op: str, value: str | list[str] | None = None) -> dict:
    return {"table": "t.a", "column": column, "op": op, "value": value}


def kept(op: str, value: str | list[str]) -> Condition:
    return Condition.model_validate(rows("kind", op, value))


def classes(*each: tuple[str, dict], rest: str | None = None) -> Labels:
    branches = [{"label": name, "when": of} for name, of in each]
    return Labels.model_validate({"branches": branches, "otherwise": rest})


LOW = ("low", rows("size", "<", "3"))
MID = ("middling", rows("size", "between", ["3", "6"]))
HIGH = ("high", rows("size", ">", "6"))


@pytest.mark.parametrize(
    ("one", "other", "alike"),
    [
        (kept("like", "%Storm%"), kept("like", "%Storm%"), True),
        (kept("like", "%Storm%"), kept("like", "Storm%"), False),
        (kept("like", "%Storm%"), kept("like", "%Storm"), False),
        (kept("like", "%Storm%"), kept("=", "Storm"), False),
        (kept("like", "%Storm%"), kept("like", "%Calm%"), False),
        (kept("like", "%Storm%"), kept("not like", "%Storm%"), False),
        (kept("like", "A_1"), kept("like", "A%1"), False),
        (kept("like", "Storm"), kept("=", "Storm"), True),
        # A pattern is no rule of another writing's: what stands for itself does.
        (kept("like", "a.c%"), kept("like", "abc%"), False),
        (kept("not in", ["x", "y"]), kept("not in", ["y", "x"]), True),
    ],
)
def test_a_pattern_is_told_by_the_texts_it_keeps(one, other, alike):
    assert conditions_alike(one, other) is alike
    assert conditions_alike(other, one) is alike


def test_a_class_of_the_rest_is_the_one_its_rows_are_written_for():
    told = classes(LOW, MID, HIGH)
    assert classes_alike(told, classes(LOW, MID, rest="high"))
    # In another order, or by the first that holds, each has the same rows.
    assert classes_alike(told, classes(HIGH, LOW, MID))
    assert classes_alike(told, classes(LOW, ("middling", rows("size", "<=", "6")), HIGH))
    assert not classes_alike(told, classes(LOW, ("middling", rows("size", "<", "6")), HIGH))
    # One of them has no rest, and the rows of none of its classes are of the other's.
    assert not classes_alike(classes(LOW, MID), classes(LOW, MID, rest="high"))
    assert not classes_alike(classes(LOW, MID), told)


def test_a_class_is_the_one_called_alike():
    told = classes(LOW, MID, HIGH)
    longer = classes(("Low  Risk", LOW[1]), ("middling risk", MID[1]), rest="HIGH risk")
    assert classes_alike(told, longer) and classes_alike(longer, told)
    turned = classes(("high", LOW[1]), MID, ("low", HIGH[1]))
    assert not classes_alike(told, turned)
    assert not classes_alike(told, classes(LOW, MID, ("severe", HIGH[1])))
    # Two of one name are one class.
    twice = classes(LOW, HIGH, ("low", MID[1]))
    assert classes_alike(twice, classes(("low", rows("size", "<=", "6")), HIGH))


def test_a_class_no_row_made_is_of_is_compared_as_it_is_written():
    # The second is of no row, whatever its size: the first holds it.
    never = ("huge", rows("size", ">", "9"))
    assert classes_alike(classes(HIGH, never), classes(HIGH, never))
    assert not classes_alike(classes(HIGH, never), classes(HIGH, ("huge", rows("size", ">", "12"))))
    assert not classes_alike(classes(HIGH, never), classes(HIGH))
    # A set of codes is no value these rows hold: as written, or two readings.
    coded = {"table": "t.a", "column": "kind", "op": "in", "code_set": "c1"}
    listed, other = (("listed", coded | {"code_set": c}) for c in ("c1", "c2"))
    assert classes_alike(classes(listed, rest="no"), classes(listed, rest="no"))
    assert not classes_alike(classes(listed, rest="no"), classes(other, rest="no"))
