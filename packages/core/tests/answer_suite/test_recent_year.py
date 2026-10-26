from datetime import date

import pytest

from .recent_year import RECENT_YEAR_CASES
from .runner import run_answer


@pytest.mark.parametrize(
    "case,start,end",
    [
        (RECENT_YEAR_CASES[0], date(2025, 10, 26), date(2026, 10, 25)),
        (RECENT_YEAR_CASES[1], date(2023, 3, 1), date(2024, 2, 29)),
    ],
    ids=["ordinary_year", "includes_leap_day"],
)
def test_recent_year_is_resolved_from_the_supplied_day(case, start, end):
    result, _, _ = run_answer(case, case.worlds[1], case.readings[0])
    assert result.status == "answered", result.message
    assert result.rows == [["3"]]
    assert result.spec is not None and result.spec.period is not None
    assert (result.spec.period.start, result.spec.period.end) == (start, end)
