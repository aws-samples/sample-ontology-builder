"""The columns a relationship is looked for among (link, steps 1 and 2): key-like ones,
text or integers, short, not prose, not dates, more than one value; or days written as a
number (20130101, day_keys): a calendar's key, which a reference names by its role
(placed_day_key of day_key) and only so (link_relationships.find_candidates). Each holds
its values, knows which of them are none of its own (no_value, its shape) and the level
its sketch is read at, from the values its profile estimates (part of link).
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TypeGuard

from core.analysis.profile import (
    ColumnProfile,
    Shape,
    TableProfile,
    dominant_shape,
    names_nothing,
)

UNIQUE_SHARE = 0.98
MAX_MEAN_LENGTH = 40
MAX_SPACE_SHARE = 0.5
DATE_SHARE = 0.9
SKETCH_TARGET = 256

# "No value" markers known beyond what a value is made of: table id -> column -> the
# markers a person confirmed. These affect candidate discovery only.
Markers = dict[str, dict[str, frozenset[str]]]
# Source-defined codes or values explicitly retained by a reviewer, scoped per column.
DefinedValues = dict[str, dict[str, frozenset[str]]]


def _keeps(
    value: str,
    marked: frozenset[str],
    shape: Shape | None,
    defined: frozenset[str] = frozenset(),
) -> bool:
    return not no_value(value, marked, defined) and (
        value in defined or shape is None or shape.fits(value)
    )


def no_value(
    value: str | None,
    marked: frozenset[str] = frozenset(),
    defined: frozenset[str] = frozenset(),
) -> bool:
    """NULL always stands for none. Explicit code values override marker/shape guesses."""
    return value is None or (value not in defined and (names_nothing(value) or value in marked))


_KEY_TYPES = ("string", "varchar", "char", "int", "bigint", "smallint", "tinyint")
_DATE = re.compile(r"^\d{4}-?\d{2}-?\d{2}([ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?)?$")


@dataclass
class Column:
    database: str
    table: str
    name: str
    profile: ColumnProfile
    sample_rows: int
    table_rows: int | None
    complete: bool
    values: set[str]
    shift: int = 0  # sketch level for large domains; 0 = exact values
    distinct: int = 0  # values the column holds, as estimated from its profile
    # The column's known "no value" markers (Markers), beside what names nothing.
    marked: frozenset[str] = frozenset()
    # What its values look like (profile.dominant_shape); a value out of it is no key.
    shape: Shape | None = None
    defined: frozenset[str] = frozenset()
    # Days written as a number (day_keys): compared only with another such column its
    # name points at.
    days: bool = False

    def keeps(self, value: str | None) -> TypeGuard[str]:
        """Whether `value` is a value of the column's domain, one to compare: not no
        value, and of the column's shape where it has one."""
        return value is not None and _keeps(value, self.marked, self.shape, self.defined)

    @property
    def table_id(self) -> str:
        return f"{self.database}.{self.table}"

    @property
    def unique(self) -> bool:
        """Every value appears once in the sample: a key of its table (as far as we saw)."""
        return self.profile.non_null > 0 and (
            self.profile.distinct >= UNIQUE_SHARE * self.profile.non_null
        )

    def __str__(self) -> str:
        return f"{self.table_id}.{self.name}"


def dated_share(profile: ColumnProfile, marked: frozenset[str] = frozenset()) -> float:
    values = [v.value for v in profile.values if not no_value(v.value, marked)]
    return sum(bool(_DATE.match(v)) for v in values) / len(values) if values else 0.0


def _key_like(profile: ColumnProfile) -> bool:
    """Short values, mostly of one word, not dates. Read without the blanks around them:
    a fixed-width text column (CHAR(n), and what is exported from one) pads every key
    to its width (`T4621` written `T4621` and 15 spaces), which is how it is stored, not
    a space within the value. The values themselves are compared as written, so a key
    padded alike on both sides still meets its parent."""
    values = [v.value.strip() for v in profile.values]
    if not values or not profile.type.lower().startswith(_KEY_TYPES):
        return False
    mean = sum(len(v) for v in values) / len(values)
    spaced = sum(" " in v for v in values) / len(values)
    dated = sum(bool(_DATE.match(v)) for v in values) / len(values)
    return mean <= MAX_MEAN_LENGTH and spaced <= MAX_SPACE_SHARE and dated < DATE_SHARE


def day_keys(profile: ColumnProfile) -> bool:
    """Days written as a number, as a calendar keys its rows (20130101; an integer, or
    text of its digits): a key many tables name, each in a role of its own (the day a
    parcel was placed, the day it was sent). Never a date written as one (2013-01-01, a
    timestamp): when a row happened, not a reference."""
    from core.knowledge.days import day_of  # the knowledge model imports link's

    values = [v.value for v in profile.values]
    if not values or not profile.type.lower().startswith(_KEY_TYPES):
        return False
    days = sum(len(v) == 8 and day_of(v) is not None for v in values)
    return days >= DATE_SHARE * len(values)


def estimated_distinct(profile: ColumnProfile, table: TableProfile) -> int:
    """The values the column holds in its partition, from what its sample saw.

    A sample where no value repeats is a key's: each value stands for as many rows as
    the sample is short of the partition. One where values repeat names fewer of them
    than that, as often as it repeats them (Chao1): the counts of the profile's values
    (drawn at random among the sample's distinct ones) say how often each was seen.
    """
    if profile.values_complete or not table.partition_rows or table.sample_percent >= 100:
        return profile.distinct
    linear = int(profile.distinct * 100 / max(table.sample_percent, 1e-6))
    seen = [v.count for v in profile.values]
    if not seen:
        return linear
    once = sum(c == 1 for c in seen) / len(seen) * profile.distinct
    twice = sum(c == 2 for c in seen) / len(seen) * profile.distinct
    if once >= profile.distinct or twice == 0:
        return min(linear, table.partition_rows)
    chao1 = profile.distinct + once * once / (2 * twice)
    return int(max(profile.distinct, min(chao1, linear, table.partition_rows)))


def sketch_shift(estimated: int) -> int:
    return max(0, math.ceil(math.log2(max(estimated, 1) / SKETCH_TARGET)))


def candidate_columns(
    profiles: Iterable[TableProfile],
    markers: Markers | None = None,
    defined_values: DefinedValues | None = None,
) -> list[Column]:
    columns = []
    for table in profiles:
        if table.status in {"failed", "skipped_budget"}:
            continue
        known = (markers or {}).get(f"{table.database}.{table.table}", {})
        for profile in table.columns:
            days = day_keys(profile)
            if profile.distinct < 2 or not (days or _key_like(profile)):
                continue
            complete = profile.values_complete
            marked = known.get(profile.name, frozenset())
            defined = (
                (defined_values or {})
                .get(f"{table.database}.{table.table}", {})
                .get(profile.name, frozenset())
            )
            shape = dominant_shape(profile)
            columns.append(
                Column(
                    database=table.database,
                    table=table.table,
                    name=profile.name,
                    profile=profile,
                    sample_rows=table.sample_rows,
                    table_rows=table.partition_rows,
                    complete=complete,
                    values={
                        v.value for v in profile.values if _keeps(v.value, marked, shape, defined)
                    }
                    if complete
                    else set(),
                    shift=0 if complete else sketch_shift(estimated_distinct(profile, table)),
                    distinct=profile.distinct if complete else estimated_distinct(profile, table),
                    marked=marked,
                    shape=shape,
                    defined=defined,
                    days=days,
                )
            )
    return columns
