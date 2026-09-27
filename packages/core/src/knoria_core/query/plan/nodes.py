"""LogicalPlan: an immutable tree of nodes, each with the spec fields it was made from
(COMPILER-DESIGN.md §2.2).

Four invariants are types: a constructor refuses the plan that breaks them.

- I2 a measure that takes a period has a time dimension (`TimedAgg.time_dim` is
  required), and a period it reads on its own is on that dimension.
- I4 `Limit` is over a `Sort`, whose keys are a `TotalOrder`: they end in the whole
  grain, so every row has one place.
- I7 a time-ordered `Window` reads a `SpineAligned` plan (a calendar) only.
- I8 a `Scan` names the days it reads (`days` has no default); a snapshot's are its own.

`consumed(plan)` is every spec field some node was made from: nothing keeps a list of
the fields used by hand.
"""

from collections.abc import Iterator
from dataclasses import dataclass, fields
from datetime import date
from typing import Literal

from knoria_core.knowledge.model import PartitionLag
from knoria_core.query.plan.bound import (
    BoundColumn,
    BoundJoin,
    BoundPredicate,
    BoundRule,
    BoundTable,
    Grain,
    OwnRule,
    ParentRule,
    SpecPath,
    TimedMeasure,
    TimelessMeasure,
)
from knoria_core.query.plan.errors import PlanBug


def _refuse(node: object, why: str) -> None:
    raise PlanBug("bug.node", node=type(node).__name__, detail=why)


@dataclass(frozen=True, kw_only=True)
class Part:
    """A node or a part of one (a grain key, a measure, an output): what it was made from."""

    source: frozenset[SpecPath] = frozenset()


# ======================================================================================
# The days a scan reads (I8)
# ======================================================================================


@dataclass(frozen=True)
class NotSnapshot:
    """A table whose rows are events or things, not a state taken each day."""


@dataclass(frozen=True)
class Newest:
    """A snapshot's newest day."""


@dataclass(frozen=True)
class Within:
    """A snapshot's days within a period."""

    start: date
    end: date


@dataclass(frozen=True)
class Each:
    """Every day a snapshot was taken."""


NOT_SNAPSHOT = NotSnapshot()
DaySelection = NotSnapshot | Newest | Within | Each


@dataclass(frozen=True)
class LastPer:
    """A snapshot's count reads one day of each bucket (the newest the table was taken on
    within the bucket and the period), the same day for every group: counted once, not
    once a day. `bucket`: the grain key it is read per; None: the whole period."""

    day: BoundColumn
    grain: Grain | None
    bucket: str | None
    start: date | None
    end: date | None


# ======================================================================================
# Predicates
# ======================================================================================


@dataclass(frozen=True)
class InPeriod:
    """Rows whose `column` falls on a day from `start` to `end` (both in)."""

    column: BoundColumn
    start: date
    end: date


@dataclass(frozen=True)
class AnyInPeriod:
    """Rows in the period on any of these dates: the figures of one table counted each
    by its own date keep the rows any of them counts."""

    parts: tuple[InPeriod, ...]


@dataclass(frozen=True)
class Pin:
    """The newest partition: every key at its newest value."""

    table: BoundTable
    values: tuple[tuple[BoundColumn, str], ...]


@dataclass(frozen=True)
class EveryPartition:
    """Every partition read, said so: a series over all there is (`series`), a snapshot's
    days read for a period on another of its dates (`period_elsewhere`), or a table whose
    newest partition is not known (`no_newest`)."""

    table: BoundTable
    reason: Literal["series", "period_elsewhere", "no_newest"]


@dataclass(frozen=True)
class Lagged:
    """A date a period is on, and how far it was measured from the partition day (None:
    not measured, read as if they were the same day)."""

    column: BoundColumn
    lag: PartitionLag | None


@dataclass(frozen=True)
class PartitionWindow:
    """The partitions a period on dates other than the key can be in: from `start` to
    `end` on the key, widened by each date's measured lag behind its partition."""

    key: BoundColumn
    start: date
    end: date
    dates: tuple[Lagged, ...]


Predicate = (
    BoundPredicate
    | InPeriod
    | AnyInPeriod
    | Pin
    | EveryPartition
    | PartitionWindow
    | OwnRule
    | ParentRule
)
_RULES = (OwnRule, ParentRule)
_PARTITION = (Pin, EveryPartition, InPeriod, PartitionWindow)


# ======================================================================================
# Nodes
# ======================================================================================


@dataclass(frozen=True, kw_only=True)
class Scan(Part):
    table: BoundTable
    days: DaySelection

    def __post_init__(self) -> None:
        if not isinstance(self.days, NotSnapshot | Newest | Within | Each):
            _refuse(self, "days must be a DaySelection")
        snapshot = self.table.day_key is not None
        if snapshot == isinstance(self.days, NotSnapshot):
            _refuse(self, "a snapshot names its days; any other table is NOT_SNAPSHOT")


@dataclass(frozen=True, kw_only=True)
class JoinN1(Part):
    """The parent row of each row, through `via` (the chain from the counted table; the
    last join is this node's): at most one, so no row is multiplied."""

    input: Plan
    via: tuple[BoundJoin, ...]

    def __post_init__(self) -> None:
        if not self.via:
            _refuse(self, "a join names its chain")
        evidence = self.via[-1].evidence
        if evidence.cardinality not in ("N:1", "1:1") or evidence.parent_unique is False:
            _refuse(self, "the parent must be measured to be one row per key")


@dataclass(frozen=True, kw_only=True)
class Filter(Part):
    input: Plan
    predicate: Predicate
    scope: Literal["row", "rule", "partition"]
    hidden: bool = False  # a rule the person may not see (left out of checked_sql)

    def __post_init__(self) -> None:
        rule = isinstance(self.predicate, _RULES)
        if rule != (self.scope == "rule"):
            _refuse(self, "rules and only rules are scope='rule'")
        if self.scope == "partition" and not isinstance(self.predicate, _PARTITION):
            _refuse(self, "a partition filter pins, ranges or reads every partition")
        if self.hidden and not rule:
            _refuse(self, "only a rule is hidden")


@dataclass(frozen=True, kw_only=True)
class GrainKey(Part):
    name: str
    label: str
    column: BoundColumn
    grain: Grain | None
    dimension: int


@dataclass(frozen=True)
class Empty:
    """What an adding figure (sum, count, count_distinct) is in a group it has no rows
    of (§2.3): 0 where the data covers the group, NULL where it does not. `bucket`: the
    time bucket coverage is read on, up to `covered_until`; `dated`: the grain keys a
    group needs a date in to be in any period at all; `covered`: False when the
    question's period is past the data (NULL, whatever the group)."""

    covered: bool = True
    bucket: str | None = None
    covered_until: date | None = None
    dated: tuple[str, ...] = ()
    # The question's period runs past the data's newest day: a value there is NULL, and
    # the answer says so.
    past_data: date | None = None


@dataclass(frozen=True, kw_only=True)
class TimedAgg(Part):
    name: str
    measure: TimedMeasure
    time_dim: BoundColumn
    own: tuple[BoundPredicate, ...] = ()
    # The period, read on the figure's own time when figures of one table differ in it.
    period: InPeriod | None = None
    pick: LastPer | None = None
    empty: Empty = Empty()
    shown: bool = True  # False: a denominator, read by an output only

    def __post_init__(self) -> None:
        if not isinstance(self.time_dim, BoundColumn):
            _refuse(self, "a measure that takes a period has a time dimension")
        if self.period is not None and self.period.column != self.time_dim:
            _refuse(self, "a measure's period is on its own time dimension")


@dataclass(frozen=True, kw_only=True)
class TimelessAgg(Part):
    name: str
    measure: TimelessMeasure
    own: tuple[BoundPredicate, ...] = ()
    empty: Empty = Empty()
    shown: bool = True


AggMeasure = TimedAgg | TimelessAgg


@dataclass(frozen=True, kw_only=True)
class Aggregate(Part):
    input: Plan
    grain: tuple[GrainKey, ...]
    measures: tuple[AggMeasure, ...]


@dataclass(frozen=True)
class Ratio:
    above: str
    below: str


@dataclass(frozen=True, kw_only=True)
class Output(Part):
    name: str
    label: str
    sql_type: str
    value: str | Ratio  # a grain key or a measure of the Aggregate, by name


@dataclass(frozen=True, kw_only=True)
class Project(Part):
    input: Aggregate
    outputs: tuple[Output, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.input, Aggregate):
            _refuse(self, "outputs are of an Aggregate")


@dataclass(frozen=True)
class SortKey:
    output: str
    desc: bool = False
    nulls_first: bool = False


@dataclass(frozen=True)
class TotalOrder:
    """Keys that give every row one place: they end in the whole grain."""

    keys: tuple[SortKey, ...]
    grain: tuple[str, ...]

    def __post_init__(self) -> None:
        if not set(self.grain) <= {k.output for k in self.keys}:
            _refuse(self, "an order that leaves ties is not total")


@dataclass(frozen=True, kw_only=True)
class Sort(Part):
    input: Plan
    keys: TotalOrder

    def __post_init__(self) -> None:
        if not isinstance(self.keys, TotalOrder):
            _refuse(self, "a sort's keys are a TotalOrder")


@dataclass(frozen=True, kw_only=True)
class Limit(Part):
    input: Sort
    n: int
    offset: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.input, Sort):
            _refuse(self, "a limit cuts a sorted plan only")


@dataclass(frozen=True, kw_only=True)
class TimeSpine(Part):
    """Every bucket of a range, the figures aligned to it (M2): the only SpineAligned."""

    input: Plan
    grain: Grain
    start: date
    end: date


SpineAligned = TimeSpine


@dataclass(frozen=True, kw_only=True)
class Window(Part):
    """A figure read along time (M2): over a calendar only."""

    input: SpineAligned
    op: str

    def __post_init__(self) -> None:
        if not isinstance(self.input, TimeSpine):
            _refuse(self, "a time-ordered window reads a calendar (SpineAligned)")


Plan = Scan | JoinN1 | Filter | Aggregate | Project | Sort | Limit | TimeSpine | Window


def children(node: Part) -> Iterator[Part]:
    for f in fields(node):
        value = getattr(node, f.name)
        if isinstance(value, Part):
            yield value
        elif isinstance(value, tuple):
            yield from (v for v in value if isinstance(v, Part))


def walk(node: Part) -> Iterator[Part]:
    """Every node and part, the root first, then each input in order."""
    yield node
    for child in children(node):
        yield from walk(child)


def consumed(plan: Part) -> frozenset[SpecPath]:
    return frozenset(path for part in walk(plan) for path in part.source)


def covers(consumed_paths: frozenset[SpecPath], path: SpecPath) -> bool:
    """A field is consumed when it, or a field holding it, is some node's source."""
    return any(
        path == s or path.startswith(f"{s}.") or path.startswith(f"{s}[") for s in consumed_paths
    )


def scans(plan: Part) -> list[Scan]:
    return [n for n in walk(plan) if isinstance(n, Scan)]


def rules_in(rule: BoundRule) -> Iterator[BoundRule]:
    yield rule
    if isinstance(rule, ParentRule):
        for inner in rule.rules:
            yield from rules_in(inner)
