"""I5 (COMPILER-DESIGN.md §2.4, §3): a figure that does not add up across its groups is
not added up again. One rule for the plan's refusal (plan/derived._refuse_readding), the
plan's check pass (plan/check.check_i5) and phase 1's (compiler/post._adds_days); each
gives it what it read of the question.

A snapshot's count is a state of the day it was taken: the next day counts its subjects
again (I8, semi-additive along its day). A running total, a share or a sum that adds
over that day adds a subject once a day it was there (H4, the definition's D9). Its
distinct subjects add up only where each group is of one of its days; a group of more
than one (a week, a month, a period of several days) holds a subject in two groups at
once.
"""


def readds_snapshot_days(aggregation: str, *, one_day_each: bool, sums_its_day: bool) -> bool:
    """Whether adding a snapshot's figure (`aggregation`, counted along its day) adds its
    days together: `sums_its_day`, the operation adds over a breakdown of its own day
    (a running total along it, a share across it); `one_day_each`, each group is of one
    of its days."""
    if aggregation == "count_distinct" and not one_day_each:
        return True
    return aggregation in ("count", "count_distinct") and sums_its_day
