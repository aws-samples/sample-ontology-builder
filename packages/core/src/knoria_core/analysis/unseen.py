"""A metric's condition naming a value the column is not seen to hold: the one rule the
analysis (interpret.check, on the profile) and a person's edit (verify.verify_edited, on
the knowledge) both flag it by, as a problem the metric's verification then counts
again in the newest partition (verify._verify): a value no row holds is a figure of 0.
"""

from collections.abc import Callable, Iterable
from typing import Protocol

# The comparisons that name values; a range or a pattern names none.
NAMING = frozenset({"=", "in", "!=", "not in"})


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
    for condition in filters:
        values = listed(condition.column)
        if values is None or condition.op not in NAMING:
            continue
        for value in condition.value if isinstance(condition.value, list) else [condition.value]:
            if value not in values:
                problems.append(f"{condition.column}에 없는 값 {value!r}")
    return problems
