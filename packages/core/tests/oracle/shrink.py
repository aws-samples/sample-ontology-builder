"""Shrink a failure class with Hypothesis: the smallest example of the grammar whose
outcome fails and meets `where`."""

from collections.abc import Callable

from hypothesis import HealthCheck, Phase, find, settings

from oracle.engine import Outcome, differ
from oracle.generator import Example, examples
from oracle.survey import FAILURES


def outcome(ex: Example) -> Outcome:
    return differ(ex.world.snapshot, ex.spec, ex.world.rows)


def smallest(
    where: Callable[[Example, Outcome], bool], *, tries: int = 3000, seed: int = 0
) -> Example:
    def failing(ex: Example) -> bool:
        out = outcome(ex)
        return out.kind in FAILURES and where(ex, out)

    return find(
        examples(),
        failing,
        settings=settings(
            max_examples=tries,
            deadline=None,
            database=None,
            derandomize=True,
            phases=[Phase.generate, Phase.shrink],
            suppress_health_check=list(HealthCheck),
        ),
    )
