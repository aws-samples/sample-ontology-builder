"""The evaluator must not call an invalid mutant a witness or erase missing values."""

from dataclasses import replace

import duckdb
import pytest

from .cases import CASES, DEFINED
from .model import WrongAnswer
from .report import report
from .runner import normalize, same_table


def test_comparison_is_a_bag_and_respects_column_types():
    assert same_table([["b", "2"], ["a", "1.0"]], [("a", 1), ("b", 2)], ("text", "number"))
    assert not same_table([["a", "1"], ["a", "1"]], [("a", 1)], ("text", "number"))
    assert not same_table([["001"]], [("1",)], ("text",))
    assert not same_table([[None]], [(0,)], ("number",))
    assert not same_table([["0.25", "2"]], [(2, 0.25)], ("number", "number"))
    assert not same_table([["25"]], [(0.25,)], ("number",))


@pytest.mark.parametrize("value", ["NaN", "Infinity", "unknown", True])
def test_invalid_numbers_are_not_equal_to_gold(value):
    with pytest.raises(AssertionError):
        normalize([[value]], ("number",))


def test_wrong_result_width_is_an_error():
    with pytest.raises(AssertionError, match="columns"):
        same_table([[]], [(1,)], ("number",))


def test_every_case_is_identifiable_and_has_multiple_worlds():
    assert len({case.name for case in CASES}) == len(CASES)
    for case in CASES:
        assert len(case.worlds) >= 2 and case.provenance and case.question
        assert len({w.name for w in case.worlds}) == len(case.worlds)
        assert len({r.name for r in case.readings}) == len(case.readings)
        assert len({w.name for w in case.wrong_answers}) == len(case.wrong_answers)
        assert case.wrong_answers and case.readings
        assert all(set(w.rows) <= {t.id for t in case.snapshot.tables} for w in case.worlds)


def test_a_surviving_alternative_makes_the_report_fail():
    same = WrongAnswer("identical_to_gold", DEFINED.gold_sql, "Evaluator self-check")
    result = report((replace(DEFINED, wrong_answers=(same,)),))
    assert result["passed"] is False
    assert result["cases"][0]["wrong_answers"][0]["caught_by"] == []


def test_invalid_sql_is_not_counted_as_a_killed_wrong_answer():
    broken = WrongAnswer("invalid_sql", "SELECT * FROM nonexistent_table", "Evaluator self-check")
    with pytest.raises(duckdb.Error):
        report((replace(DEFINED, wrong_answers=(broken,)),))
