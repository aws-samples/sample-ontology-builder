"""A metric's condition naming a value the column is not seen to hold: the one rule the
analysis (interpret.check, on the profile) and a person's edit (verify.verify_edited, on
the knowledge) both flag it by, as a problem the metric's verification then counts
again in the newest partition (verify._verify): a value no row holds is a figure of 0.
"""

from collections.abc import Callable, Iterable
from typing import Protocol

# The comparisons that name values; a range or a pattern names none.
NAMING = frozenset({"=", "in", "!=", "not in"})


def unseen_problem(column: str, value: str) -> str:
    """The problem a value its column is not seen to hold is written as (persisted in a
    metric's problems, shown as it is)."""
    return f"{column}에 없는 값 {value!r}"


def absent_problem(column: str, value: str) -> str:
    """The verdict on such a value when the newest partition holds no row of it
    (verify._verify): a metric carried into a later version has it counted again."""
    return f"{column} = '{value}'인 행이 최신 파티션에 없음"


def named_values(filters: Iterable[Condition]) -> list[tuple[str, str]]:
    """The (column, value) pairs a metric's naming conditions compare with: the ones a
    problem of an unseen value can be about."""
    return [
        (condition.column, value)
        for condition in filters
        if condition.op in NAMING
        for value in (condition.value if isinstance(condition.value, list) else [condition.value])
    ]


def flagged_values(
    problems: Iterable[str], filters: Iterable[Condition]
) -> dict[str, tuple[str, str]]:
    """Problem -> the (column, value) of the metric's own conditions it flags as unseen or
    absent: read from the conditions (each rendered as unseen_problem/absent_problem
    renders it), never by parsing the problem's words."""
    rendered = {}
    for column, value in named_values(filters):
        rendered[unseen_problem(column, value)] = (column, value)
        rendered[absent_problem(column, value)] = (column, value)
    return {problem: rendered[problem] for problem in problems if problem in rendered}


class Condition(Protocol):
    column: str
    op: str
    value: str | list[str]


def unseen_values(
    filters: Iterable[Condition], listed: Callable[[str], set[str] | None]
) -> list[str]:
    """The problem of each value a naming condition compares its column with that the
    column is not seen to hold. `listed`: a column's values when every one is known
    (None: not known whole, so nothing is flagged)."""
    problems = []
    for column, value in named_values(filters):
        values = listed(column)
        if values is not None and value not in values:
            problems.append(unseen_problem(column, value))
    return problems
