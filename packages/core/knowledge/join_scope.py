"""What a relationship was measured on, and what of it stands for what is read now. A table kept by
the day holds a newer partition every day, while its knowledge stays the last analysis's: a key
verified on the newest then is read as the key of the newest now, and a relationship is read so too.
Measured on something else than what is read, it is no evidence: on other keys, on another value
of a key that names no time, or on a partition later than the one read (a question of an
earlier day)."""

import re
from datetime import date
from typing import NamedTuple

from core.analysis.profile import TEMPORAL_PARTITION
from core.knowledge.days import day_of
from core.knowledge.model import JoinKnowledge, TableKnowledge


def _time(value: str) -> str:
    """The time a partition names, as its digits, with separators or not; "" when it names none."""
    return re.sub(r"\D", "", value) if TEMPORAL_PARTITION.match(value) else ""


def holds_on_newest(join: JoinKnowledge, parent: TableKnowledge) -> bool:
    """Whether what was measured of a relationship not joined by day stands for its parent's
    newest partition, the one it is read on: measured on that one, or on one before it of the
    same keys, each naming a time as finely as it did. A partition of what happened is of its own
    day alone: a later one holds other rows, not those measured as they are now."""
    assert join.verification is not None
    then, now = join.verification.parent_partition, parent.latest_partition
    if then == now:
        return True
    if parent.role == "event":
        return False
    dated = [key for key in parent.temporal_partition_keys if key in now]
    if then.keys() != now.keys() or any(then[k] != now[k] for k in now if k not in dated):
        return False
    times = [(_time(then[key]), _time(now[key])) for key in dated]
    if not all(before and len(before) == len(after) for before, after in times):
        return False
    return [before for before, _ in times] <= [after for _, after in times]


class DaysChecked(NamedTuple):
    """The days a relationship joined by day was checked on, the first and the last, and the day
    it holds until."""

    first: date
    last: date
    until: date


def days_checked(join: JoinKnowledge, parent: TableKnowledge) -> DaysChecked | None:
    """The days a relationship joined by day holds on, or None where they are not known. It holds
    until its parent's newest day now, where the last day checked was the parent's newest then:
    the days since came as those checked had. Where it was not, or that is not known, no day
    after the last is known of; nor is any before the first."""
    assert join.verification is not None and join.aligned_on is not None
    checked = [day_of(value) for value in join.verification.aligned_days]
    days = [day for day in checked if day is not None]
    if not days or len(days) != len(checked):
        return None
    first, last = min(days), max(days)
    key = join.aligned_on[1]
    then = day_of(join.verification.parent_partition.get(key, ""))
    newest = day_of(parent.latest_partition.get(key, ""))
    return DaysChecked(
        first, last, max(last, newest) if newest is not None and last == then else last
    )
