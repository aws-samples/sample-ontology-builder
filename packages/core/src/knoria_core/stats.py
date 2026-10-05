"""Statistics the measurements share: one formula, one place."""

import math


def wilson(successes: int, trials: int, z: float = 1.96) -> tuple[float, float]:
    """The Wilson score interval of a share (95% by default): what a share of few trials
    is said with (a pass rate over N runs, a value held over day pairs, a dictionary
    group's share of a column's values), not a single percentage. No trials: (0, 1)."""
    if trials <= 0:
        return (0.0, 1.0)
    share = successes / trials
    centre = share + z * z / (2 * trials)
    spread = z * math.sqrt(share * (1 - share) / trials + z * z / (4 * trials * trials))
    below = 1 + z * z / trials
    return (max(0.0, (centre - spread) / below), min(1.0, (centre + spread) / below))
