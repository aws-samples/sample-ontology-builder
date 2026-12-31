"""LogicalPlan: an immutable tree of nodes, each with the spec fields it was made from
(query-compiler.md).

Four invariants are types: a constructor refuses the plan that breaks them.

- I2 a measure that takes a period has a time dimension (`TimedAgg.time_dim` is
  required), and a period it reads on its own is on that dimension.
- I4 `Limit` is over a `Sort`, whose keys are a `TotalOrder`: they end in the whole
  grain, so every row has one place.
- I7 a time-ordered `Window` reads a `SpineAligned` plan (a calendar) only; a figure of
  the answer's rows (a share, a rank, a comparison) reads a calendar only once the
  buckets read back are trimmed from it (§2.3's order, by construction).
- I8 a `Scan` names the days it reads (`days` has no default); a snapshot's are its own.

`consumed(plan)` is every spec field some node was made from: nothing keeps a list of
the fields used by hand.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, fields
from datetime import date
from typing import Any, Literal, NoReturn

from core.knowledge.model import PartitionLag
from core.query.plan.bound import (
    BoundApplied,
    BoundArithmetic,
    BoundCase,
    BoundColumn,
    BoundComing,
    BoundCompared,
    BoundCondition,
    BoundExpression,
    BoundGap,
    BoundGiven,
    BoundHaving,
    BoundInside,
    BoundJoin,
    BoundLabels,
    BoundLater,
    BoundMembership,
    BoundOneRow,
    BoundPeriod,
    BoundPredicate,
    BoundRounded,
    BoundRule,
    BoundSpan,
    BoundSquareRoot,
    BoundTable,
    BoundThingRows,
    BoundTopShare,
    BoundTree,
    FigureOperand,
    Grain,
    OneOf,
    OwnRule,
    ParentRule,
    Shift,
    SpecPath,
    TimedMeasure,
    TimelessMeasure,
    figures_read,
)
from core.query.plan.errors import PlanBug
from core.query.spec import RANK_OPS


def _refuse(node: object, why: str) -> NoReturn:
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
    once a day. `bucket`: the grain key it is read per; None: the whole period. `kept`: the
    conditions on the parts of the day it is the newest of (definition table date.part: the
    first of each month)."""

    day: BoundColumn
    grain: Grain | None
    bucket: str | None
    start: date | None
    end: date | None
    kept: tuple[BoundCondition, ...] = ()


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
class InRanges:
    """§2.3 rule 1's exception: every figure holds a condition on a partition key, or on the
    days of its rows (definition table days.said), which is its period; the question reads the
    rows inside any figure's, and its groups are of those rows (a range each figure's
    conditions, all of them)."""

    ranges: tuple[tuple[BoundCondition, ...], ...]


@dataclass(frozen=True)
class AnyFigure:
    """Definition table over.inner (over.population): the rows of an inner query of several figures,
    each of conditions of its own, are those any of them counts (each figure's conditions,
    all of them)."""

    figures: tuple[tuple[BoundCondition, ...], ...]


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
    # elsewhere: a rows_in's other table read in full (ever, a period later, a range),
    # said by its SemiJoin.
    # gap: every partition read for the row before each (a figure of gaps), the rows
    # reported cut after.
    # lag_unmeasured: a period on a date never measured from the partitions it sits in.
    reason: Literal["series", "period_elsewhere", "no_newest", "elsewhere", "gap", "lag_unmeasured"]
    # Of days conditions say, some after the last the data holds: the first and the last counted.
    counted: tuple[date, date] | None = None


@dataclass(frozen=True)
class Lagged:
    """A date a period is on, and how far it was measured from the partition day (None:
    not measured, read as if they were the same day)."""

    column: BoundColumn
    # Compared with the rest and no part of its hash: a plan's rows are told apart by one
    # (thing_rows.join_things), and what was measured has none.
    lag: PartitionLag | None = field(hash=False)


@dataclass(frozen=True)
class PartitionWindow:
    """The partitions a period on dates other than the key can be in: from `start` to
    `end` on the key, widened by each date's measured lag behind its partition. Of days
    conditions say (definition table days.said) either may be none: no partition is cut there."""

    key: BoundColumn
    start: date | None
    end: date | None
    dates: tuple[Lagged, ...]
    # The period's last days whose rows can still arrive (knowledge.sql.late_days).
    late: int = 0
    counted: tuple[date, date] | None = None  # as EveryPartition's


_Predicates = (
    BoundPredicate
    | BoundCompared
    | BoundOneRow
    | BoundThingRows
    | BoundTree
    | InPeriod
    | AnyInPeriod
    | InRanges
    | AnyFigure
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
    # Definition table family.combined: the other members of a family one population is cut into,
    # whose rows are read with the table's, as one table's (plan/combined.py).
    members: tuple[BoundTable, ...] = ()
    # Per-member counterparts of joined parents, proved by the same N:1 contract.
    member_parents: tuple[tuple[BoundTable, tuple[BoundTable, ...]], ...] = ()
    # Of each join by day read (its id), the day every member's holds until.
    verified_until: tuple[tuple[str, date], ...] = ()
    # False: the table itself holds none of the question's period (a member of a table
    # cut by time whose range it does not overlap): only its members are read.
    self_read: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.days, NotSnapshot | Newest | Within | Each):
            _refuse(self, "days must be a DaySelection")
        snapshot = self.table.day_key is not None
        if snapshot == isinstance(self.days, NotSnapshot):
            _refuse(self, "a snapshot names its days; any other table is NOT_SNAPSHOT")
        ids = [m.id for m in self.members]
        if self.table.id in ids or len(set(ids)) != len(ids):
            _refuse(self, "the members combined are the table's others, each once")
        if not isinstance(self.member_parents, tuple):
            _refuse(self, "member parent mappings are an immutable tuple")
        if self.member_parents and not self.members:
            _refuse(self, "member parent mappings require combined members")
        if not self.self_read and not self.members:
            _refuse(self, "a table not read itself has members read in its place")
        parent_ids = [parent.id for parent, _ in self.member_parents]
        if len(parent_ids) != len(set(parent_ids)):
            _refuse(self, "each joined parent is mapped once")
        if any(len(parents) != len(self.members) for _, parents in self.member_parents):
            _refuse(self, "each joined parent has one counterpart per member")


@dataclass(frozen=True, kw_only=True)
class RowMarks(Part):
    """Which of the counted table's rows is the one kept of its thing, for each of `picks`
    (definition table cond.one_row), a condition on a row reads: told among the rows its rules
    keep, before any join and any other condition, so that nothing asked of the question's rows
    changes which it is. Every row stays."""

    input: Plan
    picks: tuple[BoundOneRow, ...]

    def __post_init__(self) -> None:
        node: Any = self.input
        while isinstance(node, Filter) and node.scope == "rule":
            node = node.input
        if not isinstance(node, Scan):
            _refuse(self, "the rows told apart are a table's, by its rules alone")
        if not self.picks or any(p.table.id != node.table.id or p.via for p in self.picks):
            _refuse(self, "the rows told apart are the counted table's own")


@dataclass(frozen=True, kw_only=True)
class JoinN1(Part):
    """The parent row of each row, through `via` (the chain from the counted table; the
    last join is this node's): at most one, so no row is multiplied, except through a
    near-unique parent (parent_repeats: the rows naming one of its repeated keys are read
    twice, as SQL reads them, and said: join.parent_repeats). `picks`: which of the parent's
    rows is the one kept of its thing (RowMarks), told among the parent's own rows its `rules`
    keep, one they leave out still the parent row it is."""

    input: Plan
    via: tuple[BoundJoin, ...]
    picks: tuple[BoundOneRow, ...] = ()
    rules: tuple[BoundRule, ...] = ()

    def __post_init__(self) -> None:
        if not self.via:
            _refuse(self, "a join names its chain")
        evidence = self.via[-1].evidence
        if evidence.cardinality not in ("N:1", "1:1") or (
            evidence.parent_unique is False and not evidence.parent_repeats
        ):
            _refuse(self, "the parent must be measured to be one row per key")
        if any(p.table.id != self.via[-1].parent.id or p.via for p in self.picks):
            _refuse(self, "the rows told apart are the parent's own")


@dataclass(frozen=True, kw_only=True)
class JoinPeriods(Part):
    """Definition table during (each): each row beside every period row of `other` it falls in, of
    the same subject (`mine` = `theirs`, the row's date inside the period): a row in two
    periods is two rows, one of none is none. The period's columns are reached through
    `join` (its id names them, as an N:1 chain names a parent's)."""

    input: Plan
    other: Plan
    subject: BoundTable
    mine: tuple[BoundColumn, ...]
    theirs: tuple[BoundColumn, ...]
    inside: BoundInside
    join: BoundJoin

    def __post_init__(self) -> None:
        if not self.mine or len(self.mine) != len(self.theirs):
            _refuse(self, "a period is tied by as many columns on each side")
        node: Any = self.other
        while not isinstance(node, Scan):
            if not isinstance(node, JoinN1 | RowMarks | Filter):
                _refuse(self, "the period rows are a table's rows, joined and kept")
            node = node.input
        if node.table.id != self.join.parent.id:
            _refuse(self, "the period rows are the periods table's")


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
class SemiJoin(Part):
    """Whether a counted row's subject has rows in another table (rows_in, §2.3 D8): the
    counted row's own columns (`mine`) equal to an `other` row's (`theirs`), and, a period
    later, its bucket after the row's; over a range, its day within the range after the
    row's date. The `other` plan is the other table's rows as it counts them: its rules
    (I10), its conditions, its period. A row whose key is NULL is neither with rows nor
    without. `use`: the question's rows, one measure's, a breakdown into two groups, or one
    condition's among others on a row, read beside it (JoinThings)."""

    other: Plan
    table: BoundTable
    subject: BoundTable
    mine: tuple[BoundColumn, ...]
    theirs: tuple[BoundColumn, ...]
    present: bool
    use: Literal["rows", "measure", "breakdown", "condition"]
    label: str = ""
    later: BoundLater | None = None
    span: BoundSpan | None = None
    # Definition table during (once): the row's date inside the other row's period, beside the tie.
    inside: BoundInside | None = None
    # Definition table rows_in.period: the other rows' own days (their `other` plan reads them).
    period: BoundPeriod | None = None
    # Definition table rows_in.time: their conditions say their days, not the question's period.
    days_said: bool = False
    # Definition table rows_in.having, rows_in.made: the subjects whose other rows come to so much.
    having: BoundHaving | BoundComing | None = None
    # The relationships `mine` and `theirs` are read by, where each is one of several (OneOf).
    followed: tuple[OneOf, ...] = ()
    # Definition table rows_in.naming: the other rows are those that name the row, or the one of
    # their table it belongs to, each another than the one it names (a condition their `other` plan
    # reads).
    naming: BoundCompared | None = None

    def __post_init__(self) -> None:
        if not self.mine or len(self.mine) != len(self.theirs):
            _refuse(self, "a subject is tied by as many columns on each side")
        by_bucket = self.use == "condition"  # one row for each of a thing's buckets of days
        of_its_days = self.span or self.inside or (self.later and not by_bucket)
        if self.having is not None and of_its_days:
            _refuse(self, "what a subject's rows come to is of its rows, not of each row's days")
        node: Any = self.other
        while not isinstance(node, Scan):
            if not isinstance(node, JoinN1 | RowMarks | Filter | Gaps):
                _refuse(self, "the other rows are a table's rows, joined and kept")
            node = node.input
        if node.table.id != self.table.id:
            _refuse(self, "the other rows are the other table's")
        if self.use == "breakdown" and not self.present:
            _refuse(self, "a breakdown by rows elsewhere is of those with rows and those without")


@dataclass(frozen=True, kw_only=True)
class JoinThings(Part):
    """What the thing each row is of has in other tables, beside the row (definition table
    cond.thing_rows): for each condition that asks it (`rows`, its one source the place it is
    written at), the thing's rows there as a SemiJoin reads them, one row for each thing and each
    bucket of its days (`later`), so that no row is multiplied. Every row stays
    (plan/thing_rows.py)."""

    input: Plan
    rows: tuple[SemiJoin, ...]

    def __post_init__(self) -> None:
        if not self.rows or any(r.use != "condition" or len(r.source) != 1 for r in self.rows):
            _refuse(self, "what a thing has elsewhere is asked by a condition, each by its place")


@dataclass(frozen=True, kw_only=True)
class Pick(Part):
    """A date picked for each counted row (definition table point.pick): the earliest (latest)
    `column` among the `other` rows, another table's rows as it counts them (its rules
    (I10) and the conditions, every partition), whose `theirs` equal the row's `mine`;
    NULL when there is none. `moment`: read as a time, else as its day."""

    other: Plan
    table: BoundTable
    subject: BoundTable
    mine: tuple[BoundColumn, ...]
    theirs: tuple[BoundColumn, ...]
    column: BoundColumn
    pick: Literal["earliest", "latest"]
    moment: bool = False

    def __post_init__(self) -> None:
        if not self.mine or len(self.mine) != len(self.theirs):
            _refuse(self, "a subject is tied by as many columns on each side")
        node: Any = self.other
        while not isinstance(node, Scan):
            if not isinstance(node, JoinN1 | RowMarks | Filter):
                _refuse(self, "the rows picked among are a table's rows, joined and kept")
            node = node.input
        if node.table.id != self.table.id or self.column.table.id != self.table.id:
            _refuse(self, "the date is picked among its own table's rows")


@dataclass(frozen=True, kw_only=True)
class PointAt(Part):
    """A date of each counted row: `column`, reached N:1 from it, or `picked`."""

    column: BoundColumn
    picked: Pick | None = None
    moment: bool = False


@dataclass(frozen=True, kw_only=True)
class InWindow(Part):
    """The rows whose date (`column`, reached N:1) is from `start_days` (in) to
    `end_days` (out) days after the anchor's (definition table window); a row of no date, or of no
    anchor, is not in it."""

    column: BoundColumn
    anchor: PointAt
    start_days: int
    end_days: int

    def __post_init__(self) -> None:
        # A window tells rows apart: some days (5.1.1), and an anchor that is a day of the
        # subject or another date, never the row's own date (each row against itself).
        if self.start_days >= self.end_days:
            _refuse(self, "a window holds some days")
        own = (self.column.table.id, self.column.name, self.column.via)
        anchor = (self.anchor.column.table.id, self.anchor.column.name, self.anchor.column.via)
        if self.anchor.picked is None and own == anchor:
            _refuse(self, "a window's anchor is not the row's own date")


@dataclass(frozen=True, kw_only=True)
class Elapsed(Part):
    """Each row's time from one of its dates to another, in whole units (definition table
    between); NULL when either is."""

    start: PointAt
    end: PointAt
    unit: Literal["day", "hour", "minute"]


@dataclass(frozen=True, kw_only=True)
class Nearby(Part):
    """Whether a counted row is near a row of another table (spec Near): its coordinates
    (`mine`: latitude, longitude) within `within_m` metres of an `other` row's (`theirs`),
    the straight-line distance on the sphere; at most it (`inclusive`) or less. The `other`
    plan is the other table's rows as it counts them: its rules (I10) and the conditions.
    A row of no coordinates, or of coordinates no place has, is neither near nor not.
    `present`: those near one, else those near none."""

    other: Plan
    table: BoundTable
    mine: tuple[BoundColumn, BoundColumn]
    theirs: tuple[BoundColumn, BoundColumn]
    within_m: float
    inclusive: bool
    present: bool

    def __post_init__(self) -> None:
        if not 0 < self.within_m < NEAR_MOST_M:
            _refuse(self, "a distance is more than none and less than a quarter of the earth")
        if self.mine[0].via or self.mine[1].via:
            _refuse(self, "the counted row's coordinates are its own columns")
        if self.theirs[0].table.id != self.table.id or self.theirs[1].table.id != self.table.id:
            _refuse(self, "the other row's coordinates are the other table's")
        node: Any = self.other
        while not isinstance(node, Scan):
            if not isinstance(node, Filter):
                _refuse(self, "the other rows are a table's rows, kept")
            node = node.input
        if node.table.id != self.table.id:
            _refuse(self, "the other rows are the other table's")


# A distance a relation is realized within, at most (metres): a quarter of the earth's
# circumference, past which "within" holds of nearly everything and the bounding box of
# its rows (plan/near.py) no longer bounds them.
NEAR_MOST_M = 10_000_000.0


Predicate = _Predicates | SemiJoin | InWindow | Nearby


@dataclass(frozen=True, kw_only=True)
class Gaps(Part):
    """Each row's time since its subject's row before among the rows below (D13): the
    rules, the question's conditions and the figure's own come first, every partition is
    read (the row before may be in an earlier one); the rows reported are cut after. A
    row of no subject or no time has no gap and is no row before. `among`: the figure's own
    conditions where a row they leave out is still one of the question's (its group's, or
    another figure's beside this one): it is told apart, no row before and of no gap."""

    input: Plan
    gap: BoundGap
    among: tuple[BoundCondition | SemiJoin | InWindow, ...] = ()
    name: str = "gap"


@dataclass(frozen=True, kw_only=True)
class InnerRows(Part):
    """The rows of an inner query (over), as a table the outer question counts: `query`
    the inner part, or its rows over a calendar when it has a time bucket (D9 by
    over.inner), its outputs `table`'s columns (d0…, m0…)."""

    query: Project | Limit
    table: BoundTable
    # Definition table over.top_share: each row read once for each percent, and in whose share.
    shares: BoundTopShare | None = None

    def __post_init__(self) -> None:
        shown = self.shown
        if not isinstance(shown, Project):
            _refuse(self, "the inner rows are a Project's, cut by a limit or not")
        names = {o.name for o in shown.outputs}
        if self.shares is not None:
            names |= {self.shares.tier, *(r.name for r in self.shares.ranks)}
            if not {r.by for r in self.shares.ranks} <= names:
                _refuse(self, "a share is ranked by an inner figure")
        if not {c.name for c in self.table.knowledge.columns} <= names:
            _refuse(self, "the inner rows' columns are the inner query's outputs")

    @property
    def shown(self) -> Plan:
        """The inner query's Project, below the first n of its subjects when it asks them
        (definition table over.inner_cut)."""
        node: Plan = self.query
        while isinstance(node, Limit | Sort):
            node = node.input
        return node


@dataclass(frozen=True, kw_only=True)
class MembershipRows(Part):
    """P's fact keys paired with distinct current categories, or one NULL category.

    Lookup rows are independently filtered by their own rules. This operation does
    not change an ordinary JoinN1 into a reverse or many-to-many join.
    """

    input: Plan
    lookups: tuple[Plan, ...]
    binding: BoundMembership

    def __post_init__(self) -> None:
        b = self.binding
        if b.version != 1 or b.time_basis != "current" or b.null_policy != "keep":
            _refuse(self, "membership has one explicit supported policy")
        if b.fact.nullable or b.entity.nullable or b.category.nullable:
            _refuse(self, "membership identities must be verified non-null keys")
        if b.entity_join.child != b.bridge.id or b.category_join.child != b.bridge.id:
            _refuse(self, "membership edges start at its bridge")
        if (
            b.entity_join.parent.id != b.entity.table.id
            or b.category_join.parent.id != b.category.table.id
        ):
            _refuse(self, "membership edges end at their declared identities")
        expected = {
            b.bridge.id,
            b.entity.table.id,
            b.category.table.id,
            *(join.parent.id for join in b.entity.via),
        }
        actual = []
        for lookup in self.lookups:
            node, rows = lookup, []
            while isinstance(node, Filter):
                if node.scope != "rule":
                    rows.append(node.predicate)
                node = node.input
            if not isinstance(node, Scan):
                _refuse(self, "a membership lookup is its table filtered by rules")
            actual.append(node.table.id)
            # The person's conditions: on the category lookup, exactly the kept categories.
            wanted = [p for _, p in b.categories] if node.table.id == b.category.table.id else []
            if sorted(map(repr, rows)) != sorted(map(repr, wanted)):
                _refuse(self, "a membership lookup's own conditions are its kept categories")
        if len(actual) != len(set(actual)) or set(actual) != expected:
            _refuse(self, "membership has exactly its independent lookup scopes")


@dataclass(frozen=True, kw_only=True)
class GrainKey(Part):
    name: str
    label: str
    column: BoundColumn
    grain: Grain | None
    dimension: int
    # A breakdown into those whose subject has rows elsewhere and those without.
    presence: SemiJoin | None = None
    # A number's range among these edges (definition table dim.bins).
    bins: tuple[float, ...] = ()
    # The label each row's conditions choose (definition table dim.labels): `column` is then
    # the first column they read, never the key's value.
    labels: BoundLabels | None = None
    # What turns the column's numbers into the unit they are given in (measure.given_in).
    given: BoundGiven | None = None
    # Definition table id.per_group: who the row is, shown as two keys, the identifier's value
    # (`who`: "value") and which identifier it is (`who`: "kind"); `unless`: the column
    # whose marker leaves this key (a name of that identifier's) empty on the other's rows.
    who: Literal["value", "kind"] | None = None
    unless: BoundColumn | None = None
    # Set where the key is created, before any display label is chosen or changed.
    output_role: Literal["dimension", "dimension_label", "dimension_kind"] = "dimension"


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
    # The first bucket the data covers (the bucket of its first partition): a bucket
    # before it is NULL, and `before_data` (that first day, when the period reads before
    # it) is said.
    covered_from: date | None = None
    before_data: date | None = None
    # The table those two days are of, when not the counted rows' own (period.parent).
    of: BoundTable | None = None


@dataclass(frozen=True, kw_only=True)
class TimedAgg(Part):
    name: str
    measure: TimedMeasure
    time_dim: BoundColumn
    own: tuple[BoundCondition, ...] = ()
    # The period, read on the figure's own time when figures of one table differ in it.
    period: InPeriod | None = None
    pick: LastPer | None = None
    empty: Empty = Empty()
    shown: bool = True  # False: a denominator, read by an output only
    # Its own rows_in: the rows it counts are those whose subject has (lacks) rows.
    presence: tuple[SemiJoin, ...] = ()
    # Its own window (definition table window): it counts only its rows within it.
    window: InWindow | None = None
    # Its value is each row's time between two dates (definition table between).
    elapsed: Elapsed | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.time_dim, BoundColumn):
            _refuse(self, "a measure that takes a period has a time dimension")
        if self.period is not None and self.period.column != self.time_dim:
            _refuse(self, "a measure's period is on its own time dimension")


def as_of_days(timed: Iterable[TimedAgg], predicate: object) -> bool:
    """Definition table snap.as_of: whether a period on a snapshot's day is the days a figure along
    another of its dates is read on the newest of (its pick), not a figure's period."""
    return isinstance(predicate, InPeriod) and any(
        m.pick is not None
        and m.pick.day.table.id == predicate.column.table.id
        and m.pick.day.name == predicate.column.name != m.time_dim.name
        for m in timed
    )


@dataclass(frozen=True, kw_only=True)
class TimelessAgg(Part):
    name: str
    measure: TimelessMeasure
    own: tuple[BoundCondition, ...] = ()
    empty: Empty = Empty()
    shown: bool = True
    presence: tuple[SemiJoin, ...] = ()
    # Its own window (definition table window): it counts only its rows within it.
    window: InWindow | None = None
    # Its value is each row's time between two dates (definition table between).
    elapsed: Elapsed | None = None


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
    # A grain key or a measure of the Aggregate, by name; over a relation (M2), a column
    # of it by name.
    value: str | Ratio
    # Logical output semantics, independent of labels and SQL value types. `of`
    # refers to another Output.name; the public schema resolves it to an index.
    role: Literal["dimension", "dimension_label", "dimension_kind", "measure", "unknown"] = (
        "unknown"
    )
    of: str | None = None
    # The decimal places the figure is shown in (definition table measure.decimals): set on
    # the answer's own outputs only (plan/decimals.py), rounded where the rows are shown.
    decimals: int | None = None


@dataclass(frozen=True, kw_only=True)
class Project(Part):
    """The outputs, each of a declared SQL type (I14): of an Aggregate (the figures of a
    part), or of a relation made from aggregated figures (M2). `carried`: columns after
    the outputs that say something beside the answer (the groups only a lookback holds)."""

    input: Aggregate | Relation
    outputs: tuple[Output, ...]
    carried: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.input, (Aggregate, *_RELATIONS)):
            _refuse(self, "outputs are of an Aggregate or of a relation of its figures")
        if isinstance(self.input, Aggregate) and self.carried:
            _refuse(self, "an Aggregate's outputs carry nothing beside them")
        if not isinstance(self.input, Aggregate) and any(
            isinstance(o.value, Ratio) for o in self.outputs
        ):
            _refuse(self, "a ratio of two measures is an Aggregate's output")


def is_part(node: object) -> bool:
    """A Project of an Aggregate: the figures of one aggregation, typed."""
    return isinstance(node, Project) and isinstance(node.input, Aggregate)


MEMBERSHIP_UNCLASSIFIED = "__membership_unclassified"
# Over kept categories (BoundMembership.categories): the facts in any of them, each once,
# and the sum of the categories' counts (a fact in two is in it twice).
MEMBERSHIP_DISTINCT = "__membership_distinct"
MEMBERSHIP_PAIRS = "__membership_pairs"


@dataclass(frozen=True, kw_only=True)
class MembershipTotals(Part):
    """Carry the unclassified count before output ordering and truncation; over kept
    categories (`subset`), the facts in any of them each once (the same measure over
    every kept row, no grain) and the sum of the categories' counts, instead."""

    input: Project
    category: str = "d0"
    measure: str = "m0"
    subset: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.input.input, Aggregate) or not isinstance(
            self.input.input.input, MembershipRows
        ):
            _refuse(self, "membership totals stand over a membership aggregation")
        names = {o.name for o in self.input.outputs}
        if self.category not in names or self.measure not in names:
            _refuse(self, "membership totals refer to their displayed key and count")
        if self.subset != bool(self.input.input.input.binding.categories):
            _refuse(self, "subset totals stand over kept categories, and only there")


@dataclass(frozen=True)
class SortKey:
    output: str
    desc: bool = False
    nulls_first: bool = False
    # Ordered by these values' places, not by the value (a breakdown's ranges).
    among: tuple[str, ...] = ()
    # Compared as the answer shows it, a figure rounded to its decimals as rounded: rows showing
    # one value are in the next key's order (definition table order.asked).
    as_shown: bool = False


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
    # Over a Limit: the row it read beyond those an answer shows is put first, where the
    # answer cuts it (sqltree.cut_first).
    beyond_first: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.keys, TotalOrder):
            _refuse(self, "a sort's keys are a TotalOrder")
        if self.beyond_first and not (
            isinstance(self.input, Limit)
            and not self.input.offset
            and not any(k.among for k in (*self.keys.keys, *self.input.input.keys.keys))
        ):
            _refuse(self, "the row read beyond is put first over a plain limit only")


@dataclass(frozen=True, kw_only=True)
class Limit(Part):
    input: Sort
    n: int
    offset: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.input, Sort):
            _refuse(self, "a limit cuts a sorted plan only")


# ======================================================================================
# Figures made from aggregated ones (M2): relations of named columns over parts
# ======================================================================================


def _outputs(part: Project) -> tuple[tuple[str, str], ...]:
    return tuple((o.name, o.sql_type) for o in part.outputs)


@dataclass(frozen=True, kw_only=True)
class Combine(Part):
    """The rows of parts that compute the same figures by the same grain, one after the
    other: the question's period first, then the buckets read back before it (a
    lookback). That they are alike but for their periods is I3 (check)."""

    parts: tuple[Project, ...]

    def __post_init__(self) -> None:
        if len(self.parts) < 2 or not all(is_part(p) for p in self.parts):
            _refuse(self, "a Combine joins two or more parts, each a Project of an Aggregate")
        if len({_outputs(p) for p in self.parts}) != 1:
            _refuse(self, "the parts of a Combine have the same outputs")

    @property
    def question(self) -> Project:
        return self.parts[0]


@dataclass(frozen=True)
class MetFigure:
    """A figure of one part where the parts meet: in a group that part holds no row of,
    an adding figure is 0 where its table's data covers the group, else NULL (§2.3):
    along the trend (`coverage` of the axis bucket), else `covered` (the period's), and
    never in a group of no date (`dated`: the time buckets a group needs)."""

    name: str
    adds: bool
    covered: bool = True
    coverage: Coverage | None = None
    dated: tuple[str, ...] = ()


@dataclass(frozen=True)
class MetRatio:
    """A figure divided by one of another part, computed once they meet."""

    name: str
    above: str
    below: str


@dataclass(frozen=True, kw_only=True)
class Meet(Part):
    """Figures aggregated apart (tables, or dates of one table along a trend), met on the
    whole grain: every group any part holds, each part's figures where it holds none by
    §2.3's rule (drill-across). That the parts are alike but for their tables is I3."""

    parts: tuple[Project | Combine, ...]
    on: tuple[str, ...]
    axis: str | None
    figures: tuple[MetFigure, ...]
    ratios: tuple[MetRatio, ...] = ()
    tables: tuple[str, ...] = ()  # the tables met, as named (for the note)
    breakdown: tuple[str, ...] = ()  # the breakdown's labels (for the note)
    axes: tuple[tuple[str, str, int], ...] = ()
    # The question's conditions that are one default filter's shares, a part's each
    # (BoundSpec.shares): one condition as I3 reads the parts alike.
    shares: tuple[tuple[str, ...], ...] = ()
    # Each part's move of the question's period (definition table shift.period), None: not moved.
    shifts: tuple[Shift | None, ...] = ()

    def __post_init__(self) -> None:
        if len(self.parts) < 2:
            _refuse(self, "a Meet joins two or more parts")
        if self.shifts and len(self.shifts) != len(self.parts):
            _refuse(self, "a Meet names each part's move of the period")
        for p in self.parts:
            if not isinstance(p, Combine) and not is_part(p):
                _refuse(self, "a Meet joins parts, or a part combined with its lookback")
        grains = {tuple(o.name for o in _first(p).outputs if o.name in self.on) for p in self.parts}
        if len(grains) != 1 or set(next(iter(grains))) != set(self.on):
            _refuse(self, "the parts of a Meet hold the same grain")

    @property
    def read_back(self) -> bool:
        return any(isinstance(p, Combine) for p in self.parts)


@dataclass(frozen=True, kw_only=True)
class Roster(Part):
    """The figures' groups met with every one of the things they are by (definition table
    roster.every): `every`, the table that registers them grouped by the same keys, of no
    figure; a thing no row is counted for is a row, each of the `figures` 0 or of no value
    by §2.3's rule, none of any value where the question asks for it so (`blank`). A group of
    no thing registered (no key, one the table does not hold) stays as it is, but one of no
    key and of no figure either (the repairs of no shop, averaged by hours none of them has):
    it names nothing and says nothing. A row of the things of no value in any key is none of
    them."""

    input: Project | Meet
    every: Project
    on: tuple[str, ...]
    figures: tuple[MetFigure, ...]
    blank: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.input, Meet) and not is_part(self.input):
            _refuse(self, "the groups are an aggregation's, or parts met")
        if not is_part(self.every):
            _refuse(self, "the things are grouped by the breakdown's keys")
        grouped = self.every.input
        assert isinstance(grouped, Aggregate)
        names = tuple(o.name for o in self.every.outputs)
        if grouped.measures or names != self.on or not self.on:
            _refuse(self, "the things hold the breakdown's keys and no figure")
        if any(f.coverage is not None or f.dated for f in self.figures):
            _refuse(self, "every one of the things is asked of no time bucket")
        if self.blank and any(f.adds for f in self.figures):
            _refuse(self, "a figure left empty where a thing has no row is never 0 there")


def _first(p: Project | Combine) -> Project:
    return p.question if isinstance(p, Combine) else p


@dataclass(frozen=True)
class Coverage:
    """How far a figure's data covers the calendar (§2.3 empty values): from the bucket of
    `since` (its first partition) to the bucket of `until` (the data's newest day; None:
    no end), or, for a snapshot read along its day (`taken`), the buckets holding a day
    it was taken on within `days`, one its figure's conditions on the parts of the day keep
    (`kept`, definition table date.part)."""

    until: date | None = None
    taken: BoundColumn | None = None
    days: tuple[tuple[date, date], ...] = ()
    kept: tuple[BoundCondition, ...] = ()
    # The data's first day (its first partition): a bucket ending before it is not covered.
    since: date | None = None


@dataclass(frozen=True)
class SpineFigure:
    """A figure on the calendar: in a bucket of none of its rows, an adding figure (sum,
    count, count_distinct) is 0 where the data covers the bucket and NULL where it does
    not; any other figure is NULL (§2.3, one rule)."""

    name: str
    label: str
    adds: bool
    coverage: Coverage
    table: BoundTable


@dataclass(frozen=True, kw_only=True)
class TimeSpine(Part):
    """Every bucket of a calendar for every group of the question's rows, the figures
    aligned to it: the one node that makes a plan SpineAligned. `start`, `end`: the first
    and last buckets (None: the rows' first and last). `question_start`: the buckets
    before it are read back only (their groups are no answer's, named beside it), from
    a Combine of the question's part and the lookback's, or from one part reading both
    (rewrite.share_scans). `back_from_rows`: with no calendar of its own (the rows' first
    and last), the buckets laid before the rows' first, read back by a window over them
    and cut away (§2.3 rule 3: a figure's data may cover the bucket before, which no row
    holds). A row of no date is kept, off the calendar. `beyond`: a row may be of a bucket
    outside the calendar, whose ends are the days the data was measured to hold and not the
    question's own (a date other than the one measured, data newer than it was): it keeps its
    bucket, and the row before it may be of one long before (definition table
    spine.beyond)."""

    input: Project | Combine | Meet
    axis: str
    grain: Grain
    start: date | None
    end: date | None
    groups: tuple[str, ...]
    figures: tuple[SpineFigure, ...]
    question_start: date | None = None
    # The tables whose first day was never measured: the calendar is the question's
    # period, or the rows', said (period.spine_from_rows).
    unmeasured: tuple[str, ...] = ()
    back_from_rows: int = 0
    # The runs of buckets (first, last) no day the question's conditions on its date keep
    # is in: not laid (definition table spine.kept_days).
    off: tuple[tuple[date, date], ...] = ()
    # Of a calendar of days, the question's conditions on the parts of its date alone: each day
    # laid holds them (definition table date.part), never a run written out for each weekend.
    days: tuple[BoundCondition, ...] = ()
    beyond: bool = False
    # With `beyond`, those runs between two days kept, on the calendar or past it: a window
    # counts none of their buckets.
    skipped: tuple[tuple[date, date], ...] = ()

    @property
    def taken(self) -> tuple[BoundTable, ...]:
        """The snapshots read along their days, each once, in the figures' order: how many
        buckets each was taken in is counted and carried after the answer (snapshot_taken)."""
        found: dict[str, BoundTable] = {}
        for f in self.figures:
            if f.coverage.taken is not None:
                found.setdefault(f.coverage.taken.table.id, f.coverage.taken.table)
        return tuple(found.values())

    def __post_init__(self) -> None:
        if not isinstance(self.input, Combine | Meet) and not is_part(self.input):
            _refuse(self, "a calendar aligns a part, a Combine or a Meet of parts")
        combined = isinstance(self.input, Combine) or (
            isinstance(self.input, Meet) and self.input.read_back
        )
        if combined and self.question_start is None:
            _refuse(self, "a Combine is of the buckets read back before the question's")
        if self.question_start is not None and not (
            self.start is not None and self.start < self.question_start
        ):
            _refuse(self, "the buckets read back are before the question's, on the calendar")
        if (self.start is None) != (self.end is None):
            _refuse(self, "a calendar has both ends or neither")
        if self.back_from_rows and self.start is not None:
            _refuse(self, "the buckets before the rows are laid only on a calendar of the rows")
        if any(first > last for first, last in (*self.off, *self.skipped)):
            _refuse(self, "a run of buckets left off begins at or before its last")
        if self.days and self.grain != "day":
            _refuse(self, "only a calendar of days asks its days")
        if self.beyond and (self.start is None or self.question_start is not None):
            _refuse(self, "rows are outside a calendar of the measured days alone")
        if self.skipped and not self.beyond:
            _refuse(self, "the buckets skipped are counted where a row may be off the calendar")

    @property
    def read_back(self) -> bool:
        return self.question_start is not None

    @property
    def reads_before(self) -> bool:
        """Buckets laid before the answer's, for windows only: cut away by a Trim."""
        return self.read_back or self.back_from_rows > 0


WindowOp = Literal["previous", "change_rate", "moving_average", "running_total"]


@dataclass(frozen=True)
class WindowFigure:
    """A figure read along time over the calendar, within each group: the bucket
    before's value, the change from it, the average of `periods` buckets (only when all
    of them are covered), or the total so far. `observed`: a total of the buckets the
    group has rows in alone, as the answer shows them (D10): the 0 of a bucket laid for no
    row is none of its values, so before the first one known there is no total. `counted`:
    of a figure computed on each row (definition table derive.chain), the counted ones it
    comes to: its bucket is covered where it is for every one of them."""

    name: str
    op: WindowOp
    of: str
    periods: int | None = None
    observed: bool = False
    counted: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class Window(Part):
    """Figures read along time (I7): over a calendar only."""

    input: SpineAligned
    figures: tuple[WindowFigure, ...]

    def __post_init__(self) -> None:
        if not _on_calendar(self.input):
            _refuse(self, "a time-ordered window reads a calendar (SpineAligned)")
        for f in self.figures:
            if (f.op == "moving_average") != (f.periods is not None and f.periods >= 1):
                _refuse(self, "a moving average, and only one, reads a number of periods")
            if f.observed and f.op != "running_total":
                _refuse(self, "only a total so far leaves out the buckets of no row")


@dataclass(frozen=True, kw_only=True)
class Trim(Part):
    """The calendar cut to the question's buckets (from `start`; None: from the rows'
    first): the ones read back before them were for the windows below. Still a
    calendar."""

    input: SpineAligned
    start: date | None

    def __post_init__(self) -> None:
        if not _on_calendar(self.input):
            _refuse(self, "a trim cuts a calendar")
        spine = spine_of(self.input)
        if self.start is None and not spine.back_from_rows:
            _refuse(self, "a trim of the rows' first bucket cuts buckets laid before them")
        if self.start is not None and spine.question_start != self.start:
            _refuse(self, "a trim cuts the calendar where the question's buckets start")


@dataclass(frozen=True, kw_only=True)
class Observed(Part):
    """The calendar's rows each group has rows in (Dimension.population observed): the
    buckets laid for no row of the group left out, after every figure read along time has
    read them. No longer a calendar: no window reads it (I7)."""

    input: SpineAligned

    def __post_init__(self) -> None:
        if not _on_calendar(self.input):
            _refuse(self, "the observed rows are cut from a calendar")


def _on_calendar(node: object) -> bool:
    """Whether a relation is SpineAligned: a calendar, figures read along it, its buckets cut
    to the question's, or figures each bucket's row is computed from its own (definition table
    derive.chain: what is read along time may be made of others)."""
    if isinstance(node, Derive):
        return all(f.of_its_row for f in node.figures) and _on_calendar(node.input)
    return isinstance(node, TimeSpine | Window | Trim)


def spine_of(node: Part) -> TimeSpine:
    """The calendar a SpineAligned relation is aligned to."""
    while not isinstance(node, TimeSpine):
        inner = getattr(node, "input", None)
        if not isinstance(inner, Part):
            _refuse(node, "no calendar below")
        node = inner
    return node


def _answers_only(node: object, what: Part) -> None:
    """A figure of the answer's rows (a share, a rank, a comparison) reads no bucket
    read back only: over a lookback, the calendar is trimmed first (§2.3 order)."""
    below = node
    while isinstance(below, Part) and not isinstance(below, TimeSpine | Combine | Meet):
        if isinstance(below, Trim):
            return
        below = getattr(below, "input", None)
    if isinstance(below, TimeSpine) and below.reads_before:
        _refuse(what, "the answer's figures read the question's buckets only (Trim first)")


@dataclass(frozen=True, kw_only=True)
class Beside(Part):
    """Each answer row with figures counted over more rows than its own group's (definition
    table measure.overall): `other` the same rows aggregated by fewer keys (`on`, none: every
    row), its `figures` set beside each row whose keys `on` are its (NULL alike)."""

    input: Relation
    other: Project
    on: tuple[str, ...]
    figures: tuple[str, ...]

    def __post_init__(self) -> None:
        _answers_only(self.input, self)
        if not is_part(self.other):
            _refuse(self, "the figures beside are an aggregation's")
        grouped = self.other.input
        assert isinstance(grouped, Aggregate)
        if tuple(k.name for k in grouped.grain) != self.on:
            _refuse(self, "the rows beside are joined by every key they are grouped by")
        names = [o.name for o in self.other.outputs]
        if names != [*self.on, *self.figures]:
            _refuse(self, "the rows beside hold their keys and the figures set beside")


DeriveOp = Literal[
    "difference",
    "sum",
    "ratio",
    "change_rate",
    "share",
    "rank",
    "dense_rank",
    "percent_rank",
    "cume_dist",
    "ntile",
    "formula",
]
# A figure of one other (its share, its place among the rows), or of those its formula reads;
# the rest read two.
_OF_ONE = frozenset({"share", "formula", *RANK_OPS})
# A figure of the rows' others too: how much of their total it is, its place among them.
_OF_THE_ROWS = frozenset({"share", *RANK_OPS})


@dataclass(frozen=True)
class DerivedFigure:
    """A figure of each answer row from its others: of - other, of + other, of / other,
    (of - other) / other, or of's share of the total of the rows alike in `within`; or
    its place among them by `of` (definition table derive.rank), the lowest first or the
    highest, a row of no `of` placed nowhere and counted by none: its rank, dense rank,
    percent rank, cumulative share or ntile bucket of `buckets`, the rows tied on `of`
    split among buckets by `ties` (the grain's keys, ascending); or a `formula` of several
    of them, the first of which is `of` (definition table derive.formula)."""

    name: str
    op: DeriveOp
    of: str
    other: str | None = None
    within: tuple[str, ...] = ()
    lowest: bool | None = None
    buckets: int | None = None
    ties: tuple[str, ...] = ()
    formula: FigureOperand | None = None

    def __post_init__(self) -> None:
        if (self.op in _OF_ONE) == (self.other is not None):
            _refuse(self, "a share or a place reads one figure, the others two")
        if (self.op == "formula") != (self.formula is not None):
            _refuse(self, "a formula of figures is computed by one written, and only it")
        if (self.op in RANK_OPS) != (self.lowest is not None):
            _refuse(self, "a place is taken in a direction written, and only a place")
        if (self.op == "ntile") != (self.buckets is not None and self.buckets >= 2):
            _refuse(self, "an ntile splits the rows in two buckets or more, only an ntile")
        if self.ties and self.op != "ntile":
            _refuse(self, "the rows tied are split among buckets by the grain, only an ntile's")

    @property
    def places(self) -> bool:
        """It is a row's place among the rows (definition table derive.rank)."""
        return self.op in RANK_OPS

    @property
    def of_its_row(self) -> bool:
        """It is computed from its own row's figures alone."""
        return self.op not in _OF_THE_ROWS

    @property
    def reads(self) -> tuple[str, ...]:
        """The figures it is made of, by their names."""
        if self.formula is not None:
            return tuple(f"m{x}" for x in figures_read(self.formula))
        return tuple(x for x in (self.of, self.other) if x is not None)


@dataclass(frozen=True, kw_only=True)
class Derive(Part):
    """Figures of each row made of its others, all of which are made below: one made of a
    figure of this node is in a Derive over it (definition table derive.chain)."""

    input: Relation
    figures: tuple[DerivedFigure, ...]

    def __post_init__(self) -> None:
        if not all(f.of_its_row for f in self.figures):
            _answers_only(self.input, self)
        made = {f.name for f in self.figures}
        if any(made.intersection(f.reads) for f in self.figures):
            _refuse(self, "a figure made of another is made after it")


SpineAligned = TimeSpine | Window | Trim | Derive


@dataclass(frozen=True, kw_only=True)
class Rank(Part):
    """The first n rows by `by` (highest first, no value last) within each `per`, ties
    broken by what the question orders them by next (`ties`), then by the whole grain: every
    row has one place (I4)."""

    input: Relation
    by: str
    per: str
    n: int
    grain: tuple[str, ...]
    # Definition table id.per_group: which identifier `per` is, a group of its own with it.
    per_kind: str | None = None
    ties: tuple[SortKey, ...] = ()

    def __post_init__(self) -> None:
        _answers_only(self.input, self)
        if self.n < 1:
            _refuse(self, "a rank keeps one row or more")


@dataclass(frozen=True)
class Compared:
    """A figure compared with another or a number: a row of no value is not kept."""

    measure: str
    op: str
    other: str | None
    value: float | None

    def __post_init__(self) -> None:
        if (self.other is None) == (self.value is None):
            _refuse(self, "a figure is compared with another or with a number")


@dataclass(frozen=True, kw_only=True)
class Keep(Part):
    """The rows whose figures compare so."""

    input: Relation
    compared: tuple[Compared, ...]

    def __post_init__(self) -> None:
        _answers_only(self.input, self)


@dataclass(frozen=True)
class FigureTree:
    """Groups whose figures hold every one of its conditions (all_of), any (any_of) or none
    (none_of): a branch of labels (definition table measure.labels)."""

    kind: Literal["all_of", "any_of", "none_of"]
    items: tuple[Compared | FigureTree, ...]


FigureCondition = Compared | FigureTree


@dataclass(frozen=True)
class GroupLabels:
    """The label of each group (an output, `name`): the first branch whose condition its
    figures hold, none `otherwise` (None: no label); a figure of no value holds no
    comparison of it."""

    name: str
    branches: tuple[tuple[FigureCondition, str], ...]
    otherwise: str | None
    source: SpecPath = ""  # the measure's (measures[i]): its branches read by their places

    def __post_init__(self) -> None:
        if not self.branches:
            raise PlanBug("bug.node", node="GroupLabels", detail="labels hold a branch")


@dataclass(frozen=True, kw_only=True)
class Labelled(Part):
    """The rows, each group labelled by its figures (definition table measure.labels)."""

    input: Relation
    labels: tuple[GroupLabels, ...]

    def __post_init__(self) -> None:
        _answers_only(self.input, self)


@dataclass(frozen=True, kw_only=True)
class FunnelRows(Part):
    """One table's rows a funnel's steps read (D7): its rules, the question's conditions
    and period, each row told apart (`identity`: what the steps read of it, in the table's
    column order; never the key or a column the question does not read)."""

    rows: Plan
    table: BoundTable
    columns: tuple[BoundColumn, ...]
    identity: tuple[BoundColumn, ...]
    apart: BoundColumn | None


@dataclass(frozen=True, kw_only=True)
class FunnelStep(Part):
    """A step: the first row of `rows` (a FunnelRows by index) the filters keep, of each
    subject, at or after the step before's moment, not a row an earlier step took; after
    `again` (earlier steps of the same rows alike) strictly."""

    label: str
    rows: int
    subject: BoundColumn
    time: BoundColumn
    filters: tuple[BoundPredicate, ...]
    period: InPeriod | None
    again: tuple[int, ...]


@dataclass(frozen=True, kw_only=True)
class Funnel(Part):
    """How many subjects reach each step, each after the one before (D7): one row a
    step (its place, its label, how many, their share of the first step's)."""

    tables: tuple[FunnelRows, ...]
    steps: tuple[FunnelStep, ...]

    def __post_init__(self) -> None:
        if len(self.steps) < 2:
            _refuse(self, "a funnel is of two steps or more")
        for n, s in enumerate(self.steps):
            if not 0 <= s.rows < len(self.tables):
                _refuse(self, "a step reads one of the funnel's tables")
            if any(j >= n for j in s.again):
                _refuse(self, "a step repeats a step before it")


Relation = (
    Project
    | Combine
    | Meet
    | Roster
    | TimeSpine
    | Window
    | Trim
    | Observed
    | Derive
    | Beside
    | Rank
    | Keep
    | Labelled
    | Funnel
    | MembershipTotals
)
_RELATIONS = (
    Project,
    Combine,
    Meet,
    Roster,
    TimeSpine,
    Window,
    Trim,
    Observed,
    Derive,
    Beside,
    Rank,
    Keep,
    Labelled,
    Funnel,
    MembershipTotals,
)

Plan = (
    Scan
    | InnerRows
    | Gaps
    | RowMarks
    | JoinN1
    | JoinPeriods
    | JoinThings
    | Filter
    | Aggregate
    | Project
    | Sort
    | Limit
    | Combine
    | Meet
    | Roster
    | TimeSpine
    | Window
    | Trim
    | Derive
    | Beside
    | Rank
    | Keep
    | Labelled
    | Funnel
    | MembershipRows
    | MembershipTotals
)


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


def walk_own(node: Part) -> Iterator[Part]:
    """walk, not into the other table's rows a rows_in reads (a SemiJoin's `other`): the
    nodes of the counted rows' own reading."""
    yield node
    if isinstance(node, MembershipRows):
        yield from walk_own(node.input)
        return
    if isinstance(node, SemiJoin | InnerRows | Pick | Nearby):
        return
    for child in children(node):
        yield from walk_own(child)


def own_time_key(rows: Part, axis: str) -> tuple[GrainKey, GrainKey] | None:
    """A figure's time bucket `axis` and a key beside it on the column that bucket is on
    (its raw value, or another bucket of it), which decides the bucket: crossed with a
    calendar it makes groups no row can be of (compiler_semantics.ko.txt). Each figure is
    bucketed on its own date (rule 1), so any figure's (oracle 4302, 6817)."""
    for aggregate in (n for n in walk_own(rows) if isinstance(n, Aggregate)):
        on = next((k for k in aggregate.grain if k.name == axis), None)
        if on is None:
            continue
        column = (on.column.table.id, on.column.name, on.column.via)
        beside = next(
            (
                k
                for k in aggregate.grain
                if k is not on
                and k.presence is None
                and (k.column.table.id, k.column.name, k.column.via) == column
            ),
            None,
        )
        if beside is not None:
            return on, beside
    return None


def consumed(plan: Part) -> frozenset[SpecPath]:
    """The fields read by this plan in the coordinate system of its QuerySpec.

    An InnerRows node itself belongs to the outer question (including an outer period
    propagated inside or a top share). Its query was bound as a separate QuerySpec.
    Only that query's nodes and branch paths live under the outer spec's `over`.
    """

    def paths(part: Part, prefix: str) -> Iterator[SpecPath]:
        for path in (*part.source, *read_paths(part)):
            # time_sense belongs to QuerySpec, even where its inner measure consumed it.
            yield path if path == "time_sense" else prefix + path
        for child in children(part):
            nested = isinstance(part, InnerRows) and child is part.query
            yield from paths(child, prefix + "over." if nested else prefix)

    return frozenset(paths(plan, ""))


# The places a tree, a case or labels holds a branch at (definition table cond.tree,
# expression.case, dim.labels, measure.labels): an alternative's or a complement's
# condition, numbers compared, a group's figure compared, the one row kept of each thing and
# each condition it is picked among, what the thing has elsewhere, a case's branch (its
# condition, its number) and its otherwise, a label's branch (its condition, its label) and its
# otherwise. An all_of's conditions are each where the all_of is: at a list's top it is the list
# written once more, each of its conditions a node's own (conditions.row_conditions).
_BRANCH = re.compile(
    r"\.(?:any_of|none_of)\[\d+\]"
    r"|\.(?:compared|figure|one_row|thing_rows)(?=[.\[]|$)"
    r"|\.among\[\d+\]"
    r"|\.case\.branches\[\d+\]\.(?:when|then)(?=[.\[]|$)"
    r"|\.labels\.branches\[\d+\]\.(?:when|label)(?=[.\[]|$)"
    r"|\.(?:case|labels)\.otherwise(?=[.\[]|$)"
)


def _branch_of(path: SpecPath) -> SpecPath:
    """The innermost branch a field is of ("" for a field of none)."""
    ends = [m.end() for m in _BRANCH.finditer(path)]
    return path[: ends[-1]] if ends else ""


def covers(consumed_paths: frozenset[SpecPath], path: SpecPath) -> bool:
    """A field is consumed when it, or a field holding it, is some node's source. A field
    of a branch (an alternative's condition, a case's branch, a label's) only by its branch,
    or a field inside it: never by the field holding the tree, which would count a branch
    the plan dropped as read (I1 of a tree)."""
    branch = _branch_of(path)
    return any(
        (path == s or path.startswith(f"{s}.") or path.startswith(f"{s}["))
        and len(s) >= len(branch)
        for s in consumed_paths
    )


def condition_paths(c: BoundCondition, at: SpecPath) -> Iterator[SpecPath]:
    """The branches a bound condition written at `at` reads, by their places in it."""
    if isinstance(c, BoundTree):
        for i, inner in enumerate(c.items):
            yield from condition_paths(inner, f"{at}.{c.kind}[{i}]")
    elif isinstance(c, BoundCompared) and c.written == "columns":
        yield f"{at}.columns"
    elif isinstance(c, BoundCompared):
        yield f"{at}.compared"
        yield from expression_paths(c.left, f"{at}.compared.expression")
        yield from expression_paths(c.right, f"{at}.compared.other")
    elif isinstance(c, BoundOneRow):
        yield f"{at}.one_row"
        for i, inner in enumerate(c.among):
            yield from condition_paths(inner, f"{at}.one_row.among[{i}]")
    elif isinstance(c, BoundThingRows):
        yield f"{at}.thing_rows"
    else:
        yield at


def expression_paths(e: BoundExpression, at: SpecPath) -> Iterator[SpecPath]:
    """The branches of the cases a bound number of the row written at `at` reads."""
    if isinstance(e, BoundCase):
        for i, (when, then) in enumerate(e.branches):
            branch = f"{at}.case.branches[{i}]"
            yield from condition_paths(when, f"{branch}.when")
            yield f"{branch}.then"
            yield from expression_paths(then, f"{branch}.then")
        if e.otherwise is not None:
            yield f"{at}.case.otherwise"
            yield from expression_paths(e.otherwise, f"{at}.case.otherwise")
    elif isinstance(e, BoundSquareRoot):
        yield from expression_paths(e.value, f"{at}.sqrt")
    elif isinstance(e, BoundApplied):
        for number, place in zip(e.numbers(), ("of", "by"), strict=False):
            yield from expression_paths(number, f"{at}.applied.{place}")
    elif isinstance(e, BoundRounded):
        yield from expression_paths(e.value, f"{at}.rounded.of")
    elif isinstance(e, BoundArithmetic):
        yield from expression_paths(e.left, f"{at}.left")
        yield from expression_paths(e.right, f"{at}.right")


def _figure_paths(c: FigureCondition, at: SpecPath) -> Iterator[SpecPath]:
    if isinstance(c, FigureTree):
        for i, inner in enumerate(c.items):
            yield from _figure_paths(inner, f"{at}.{c.kind}[{i}]")
    else:
        yield f"{at}.figure"


def _label_paths(
    branches: Iterable[tuple[object, str]], otherwise: str | None, at: SpecPath
) -> Iterator[SpecPath]:
    for i, _ in enumerate(branches):
        yield f"{at}.labels.branches[{i}].label"
    if otherwise is not None:
        yield f"{at}.labels.otherwise"


def _number_paths(m: TimedMeasure | TimelessMeasure) -> Iterator[SpecPath]:
    if m.expression is not None:
        yield from expression_paths(m.expression, f"{m.source}.expression")


def read_paths(node: Part) -> Iterator[SpecPath]:
    """The branches a node reads of the trees, cases and labels it holds, each by its place
    (a list's own condition by its own, `source`): what it holds, not what it was made of,
    so that a branch left out of a node is a branch not read (I1)."""
    roots: tuple[object, ...] = ()
    if isinstance(node, Filter):
        p = node.predicate
        roots = tuple(c for r in p.figures for c in r) if isinstance(p, AnyFigure) else (p,)
    elif isinstance(node, TimedAgg | TimelessAgg):
        roots = node.own
        yield from _number_paths(node.measure)
    elif isinstance(node, SemiJoin) and isinstance(node.having, BoundComing):
        # Figures as a measure's are, each by its place in the limit (rows_in.made).
        for at, m in ((at, m) for at in node.source for m in node.having.figures):
            trees = (c for c in m.filters if not isinstance(c, BoundPredicate) and c.source)
            for path in (
                *(p for c in trees for p in condition_paths(c, c.source)),
                *_number_paths(m),
            ):
                yield f"{at}.having.{path}"
    elif isinstance(node, GrainKey) and node.labels is not None:
        labels = node.labels
        yield from _label_paths(labels.branches, labels.otherwise, labels.source)
        for i, (when, _) in enumerate(labels.branches):
            yield from condition_paths(when, f"{labels.source}.labels.branches[{i}].when")
    elif isinstance(node, Labelled):
        for g in node.labels:
            yield from _label_paths(g.branches, g.otherwise, g.source)
            for i, (figures, _) in enumerate(g.branches):
                yield from _figure_paths(figures, f"{g.source}.labels.branches[{i}].when")
    for c in roots:
        if isinstance(c, BoundTree | BoundCompared | BoundOneRow | BoundThingRows) and c.source:
            yield from condition_paths(c, c.source)


def scans(plan: Part) -> list[Scan]:
    return [n for n in walk(plan) if isinstance(n, Scan)]


def own_scans(plan: Part) -> list[Scan]:
    """The scans of the counted rows, not of the other tables rows_in reads."""
    return [n for n in walk_own(plan) if isinstance(n, Scan)]


def rules_in(rule: BoundRule) -> Iterator[BoundRule]:
    yield rule
    if isinstance(rule, ParentRule):
        for inner in rule.rules:
            yield from rules_in(inner)
