"""BoundSpec: a QuerySpec whose every name is a knowledge object (query-compiler.md).

What resolve makes and plan reads. Everything is frozen; a knowledge model is carried
beside the bound values for reading, never compared or hashed.
"""

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Literal

from core.knowledge.model import TableKnowledge
from core.query.spec import (
    RANK_OPS,
    DimensionOrder,
    ElapsedUnit,
    Moved,
    RelativeKind,
    RelativePeriod,
    RoundWay,
    RowFunction,
)

# A spec field's path: measures[1].filters[0], period, top.
SpecPath = str

# How a text column writes days, when the knowledge says (iso_or_compact: not measured,
# read either way, as phase 1 does).
DateForm = Literal["iso_date", "iso_time", "compact_date", "compact_time", "iso_or_compact"]
Grain = Literal["day", "week", "month", "year"]
Shift = Moved
Aggregation = Literal[
    "sum",
    "count",
    "count_distinct",
    "avg",
    "min",
    "max",
    "median",
    "p90",
    "p95",
    "p99",
    "var_pop",
    "var_samp",
    "stddev_pop",
    "stddev_samp",
    "first",
    "last",
    "list",
]
DerivedOp = Literal[
    "difference",
    "sum",
    "ratio",
    "change_rate",
    "share",
    "running_total",
    "moving_average",
    "previous",
    "rank",
    "dense_rank",
    "percent_rank",
    "cume_dist",
    "ntile",
    "formula",
]
CompareOp = Literal["=", "!=", ">", ">=", "<", "<="]


@dataclass(frozen=True)
class BoundTable:
    id: str
    database: str
    name: str
    role: str
    label: str
    partition_keys: tuple[str, ...]
    # The newest partition: (key, value) as the knowledge writes it.
    latest: tuple[tuple[str, str], ...]
    # The newest day the table holds (its newest partition's, else its time column's).
    newest: date | None
    knowledge: TableKnowledge = field(compare=False, repr=False)
    # The first day it holds, when its first dated partition is known.
    earliest: date | None = None

    @property
    def day_key(self) -> str | None:
        """A snapshot's day: its dated partition."""
        return self.partition_keys[0] if self.role == "snapshot" and self.partition_keys else None


@dataclass(frozen=True)
class OneOf:
    """What a relationship is followed for where several lead to one table, the same row of it
    from every row the analysis read, and the question named none of them (same_rows.py)."""

    # Each of them from the counted table to that one, the one followed first.
    ways: tuple[tuple[BoundJoin, ...], ...]
    relationship: str  # the one followed, as a person reads it
    # What the analysis read: the day it did, and how many rows of `table` reach a row there.
    # No day where it is not known, 0 where it is not one count, or not theirs to be told.
    read_on: date | None
    table: str
    rows: int


@dataclass(frozen=True)
class JoinEvidence:
    """Why a join is followed: what the analysis measured, and the chains it beat."""

    cardinality: str
    coverage: float | None
    parent_unique: bool | None
    inner_safe: bool
    beaten: tuple[str, ...] = ()
    # Of a near-unique parent (JoinKnowledge.parent_repeats): its keys held by two rows.
    parent_repeats: int = 0
    # Of the parent that several relationships reach, this one followed for them: said of a
    # read, no part of which rows it reads.
    one_of: OneOf | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class BoundJoin:
    id: str
    child: str
    parent: BoundTable
    pairs: tuple[tuple[str, str], ...]  # (child column, parent column)
    # (parent column, value, its type): the join reads one group of a code table.
    parent_conditions: tuple[tuple[str, str, str], ...]
    # (child day, parent day): both daily, a child row meets its own day's parent row.
    aligned_on: tuple[str, str] | None
    evidence: JoinEvidence
    # An aligned join's parent day as a column (its type, its form): the parent's
    # partitions read are the child row's days, said on it (definition table join.snapshot_day).
    parent_day: BoundColumn | None = field(default=None, compare=False)
    # The first and the last day an aligned join was checked on, and the day it holds until:
    # the last, or its parent's newest since (knowledge/join_scope.py).
    verified_days: tuple[date, date] | None = None
    verified_until: date | None = None

    @property
    def on_newest(self) -> bool:
        """Definition table join.snapshot_day: a daily snapshot reached by a join not aligned
        by day, read on its newest day (D4) whatever the child row's day."""
        return self.parent.day_key is not None and self.aligned_on is None

    @property
    def of_one_day(self) -> bool:
        """What happened, of a parent kept in a partition for each day, reached by a join not
        aligned by day: read on its newest, where a row that is a part of what happened on another
        day meets nothing."""
        kept = bool(self.parent.partition_keys and self.parent.latest)
        return self.parent.role == "event" and kept and self.aligned_on is None


def ways(via: tuple[BoundJoin, ...]) -> tuple[tuple[BoundJoin, ...], ...]:
    """The chains a reference is of, the one it is read by first: itself alone where the
    question named it, or nothing else leads there; each of those it is followed for (OneOf)
    where it named none. Two references are of one relationship where they share one: what
    tells them apart is what the question says, never which of the ways is followed."""
    for at, join in enumerate(via):
        if join.evidence.one_of is not None:
            return tuple((*way, *via[at + 1 :]) for way in join.evidence.one_of.ways)
    return (via,)


def followed_for(via: tuple[BoundJoin, ...], one_of: OneOf) -> tuple[BoundJoin, ...]:
    """`via`, said to be followed for `one_of`'s ways, at the table they all reach."""
    at = len(one_of.ways[0]) - 1
    said = replace(via[at], evidence=replace(via[at].evidence, one_of=one_of))
    return (*via[:at], said, *via[at + 1 :])


@dataclass(frozen=True)
class BoundColumn:
    table: BoundTable
    name: str
    type: str
    label: str
    form: DateForm | None  # a text date's form; None: not a text date
    nullable: bool
    partition_key: bool = False
    # The N:1 joins from the counted table to this column's table (none: its own).
    via: tuple[BoundJoin, ...] = ()
    # A selected role is a distinct logical reading even when another column reaches
    # the same physical table through another path.
    via_selected: bool = False

    @property
    def text(self) -> bool:
        return not self.type.lower().startswith(("date", "timestamp"))


@dataclass(frozen=True)
class BoundCodeSet:
    """A code set (knowledge.CodeSet) as a condition reads it (definition table cond.code_set): the
    dictionary at its newest partition (`newest`: its statement of every code's days),
    its rows under the set's `key`, kept by its rules, whose `code` is the row's; a member
    on `day`, the counted row's own (None: the dictionary's newest), between the `valid`
    columns (None: every day)."""

    id: str
    dictionary: BoundTable
    code: BoundColumn
    key: tuple[tuple[BoundColumn, str], ...]
    newest: tuple[tuple[BoundColumn, str], ...]
    rules: tuple[OwnRule | ParentRule, ...]
    valid: tuple[BoundColumn, BoundColumn] | None
    day: BoundColumn | None


@dataclass(frozen=True)
class BoundPredicate:
    """`column op values`, §2.3's meaning (NULL rows are in the complements); with a
    `code_set`, `column in` (`not in`) it, of no values."""

    column: BoundColumn
    op: str
    values: tuple[str, ...]
    code_set: BoundCodeSet | None = None


@dataclass(frozen=True)
class Additivity:
    """§3: whether a measure adds up across groups (along: the one direction it does not)."""

    kind: Literal["additive", "semi_additive", "non_additive"]
    along: str | None = None


@dataclass(frozen=True)
class BoundGap:
    """A measure of the time from each row to the one before it of the same subject
    (D13): `by` the row's time, `per` the subject's column, in `unit`."""

    by: BoundColumn
    per: BoundColumn
    unit: Literal["day", "hour", "minute"]


@dataclass(frozen=True)
class BoundNumber:
    """A number of an expression, exact as it was written."""

    value: Decimal


@dataclass(frozen=True)
class BoundMapped:
    """A column's values read as numbers (spec Mapped): each value the column was measured
    to hold, its number; every other row `otherwise` (None: no number, NULL)."""

    column: BoundColumn
    numbers: tuple[tuple[str, Decimal], ...]
    otherwise: Decimal | None


@dataclass(frozen=True)
class BoundArithmetic:
    """Two expressions combined (definition table measure.expression): exact but for `/`, a
    DOUBLE quotient, NULL where the divisor is 0."""

    op: Literal["+", "-", "*", "/"]
    left: BoundExpression
    right: BoundExpression


@dataclass(frozen=True)
class BoundSquareRoot:
    value: BoundExpression


@dataclass(frozen=True)
class BoundApplied:
    """A function of a number of the row (definition table expression.applied), of two for a
    power, `by` its exponent: a DOUBLE, none where it comes to no finite one, but for a number
    without its sign (abs), which stays of its own kind."""

    name: RowFunction
    value: BoundExpression
    by: BoundExpression | None

    def numbers(self) -> tuple[BoundExpression, ...]:
        return (self.value,) if self.by is None else (self.value, self.by)


@dataclass(frozen=True)
class BoundRounded:
    """A number of the row brought to a multiple of `unit` (definition table
    expression.rounded): toward zero, away from it, or to the nearer (half away from it)."""

    value: BoundExpression
    way: RoundWay
    unit: Decimal


@dataclass(frozen=True)
class BoundDay:
    """One day, the same for every row (spec Moment.day): the day the question is asked of
    among them."""

    day: date


@dataclass(frozen=True)
class BoundChosen:
    """One of several moments of a row (spec Moment): the first that has a value, or the
    latest or the earliest of them, none where one of them has no value."""

    kind: Literal["first_of", "latest_of", "earliest_of"]
    among: tuple[BoundMoment, ...]


# A date or a time of each row (definition table expression.elapsed).
BoundMoment = BoundColumn | BoundDay | BoundChosen


@dataclass(frozen=True)
class BoundElapsed:
    """How long it is from one moment of a row to another (definition table
    expression.elapsed): days, months and years by their dates; a shorter unit by the clock,
    with the part of one left over, or `whole` units toward zero (those by their dates always
    are); NULL where either has no value."""

    start: BoundMoment
    end: BoundMoment
    unit: ElapsedUnit
    whole: bool


@dataclass(frozen=True)
class BoundCase:
    """A number chosen by ordered conditions on the row (definition table expression.case): the
    first branch whose condition holds gives its number, none `otherwise` (None: NULL)."""

    branches: tuple[tuple[BoundCondition, BoundExpression], ...]
    otherwise: BoundExpression | None


# A number on each row (definition table measure.expression): a numeric column (its own, or
# one it reaches N:1), a number, a mapped column, two of them combined, a function of one
# (expression.applied), one of several chosen by conditions on the row (expression.case), or
# the time from one of its moments to another (expression.elapsed).
BoundExpression = (
    BoundColumn
    | BoundNumber
    | BoundMapped
    | BoundArithmetic
    | BoundCase
    | BoundSquareRoot
    | BoundApplied
    | BoundElapsed
    | BoundRounded
)


@dataclass(frozen=True)
class BoundCompared:
    """A number computed on each row compared with another (a number written: BoundNumber),
    definition table cond.tree: a row of no number on either side holds no comparison. Two
    columns of the row compared (cond.columns, `written` "columns") are its two sides, each
    a column of one kind, a text or a date as well as a number."""

    left: BoundExpression
    op: CompareOp
    right: BoundExpression
    # The spec's field it is written as: numbers compared, or two columns (cond.columns).
    written: Literal["compared", "columns"] = "compared"
    # Where the spec writes it, when it is a list's own condition (nodes.read_paths): the
    # branches of one inside a tree are read by their place in it.
    source: SpecPath = ""


@dataclass(frozen=True)
class BoundTree:
    """The rows where every one of its conditions holds (all_of), at least one (any_of), or
    none (none_of): definition table cond.tree. Each condition holds or does not (a NULL row
    is in a complement's, §2.3, and in no comparison's), so none_of is the complement of
    any_of, its NULL rows in."""

    kind: Literal["all_of", "any_of", "none_of"]
    items: tuple[BoundCondition, ...]
    # Where the spec writes it, when it is a list's own condition (nodes.read_paths).
    source: SpecPath = ""


@dataclass(frozen=True)
class BoundOneRow:
    """That a row is the one kept of its thing (definition table cond.one_row): of the rows of a
    table its `rules` keep, alike in every column of `each`, the first in `order` of those every
    condition of `among` holds on. Each of `order` is a column and whether its least value is
    first: the `said` ones the condition says, then the table's counted key (`keyed`: there is
    one, so that one row alone is first). `each` and `order` are read from the row the condition
    is on, `among` from the table's own."""

    each: tuple[BoundColumn, ...]
    order: tuple[tuple[BoundColumn, bool], ...]
    said: int
    keyed: bool
    among: tuple[BoundCondition, ...]
    rules: tuple[BoundRule, ...]
    # Where the spec writes it, when it is a list's own condition (nodes.read_paths).
    source: SpecPath = ""
    # Said by no order and picked last (any_row): every row that can be the one of its thing holds
    # it, and what is counted of them is counted once of each thing (BoundOnce).
    every: bool = False
    # A row holds it too where no row of its thing can be the one (graded.py).
    or_has_none: bool = False

    @property
    def table(self) -> BoundTable:
        return self.each[0].table

    @property
    def via(self) -> tuple[BoundJoin, ...]:
        """The joins from the row the condition is on to the table's."""
        return self.each[0].via

    def mark(self) -> BoundOneRow:
        """The same read on a row of the table itself, wherever it is written: what each of its
        rows is of its thing."""

        def own(c: BoundColumn) -> BoundColumn:
            return replace(c, via=(), via_selected=False)

        order = tuple((own(c), least) for c, least in self.order)
        each = tuple(map(own, self.each))
        return replace(self, each=each, order=order, source="", every=False)


@dataclass(frozen=True)
class BoundOnce:
    """That a count is of things and not of rows (definition table cond.one_row, of no order): the
    rows alike in every column of `each` count once in each group. `spread`: some may be of
    another group, so that the groups come to more than the whole. `mixed`: some may be left out by
    what the figure asks by itself, so that two figures of a group count one thing twice."""

    each: tuple[BoundColumn, ...]
    spread: bool
    mixed: bool


@dataclass(frozen=True)
class BoundThingRows:
    """What a condition asks of the thing a row is of (definition table cond.thing_rows): that the
    thing has, or has not, such rows in another table, or that what they come to is so much. `rows`
    is read as a rows_in's are, whatever else is asked of the counted row; those of one bucket of
    the thing's days alone where they are read `later` (thing_rows.bucket: 0 buckets after the
    row's own date, the same one). Its figures are always of `made`, one of a column too. `rows` has
    the place the spec writes the condition at; of a row of no thing nothing is known."""

    rows: BoundRowsIn
    # Where the spec writes it, when it is a list's own condition (nodes.read_paths).
    source: SpecPath = ""


# A condition on each row (definition table cond.tree): on a column of the row, a number
# computed on the row compared, that it is the one row kept of its thing, what the thing it is of
# has elsewhere, or a tree of them.
BoundCondition = BoundPredicate | BoundCompared | BoundOneRow | BoundThingRows | BoundTree


@dataclass(frozen=True)
class BoundLabels:
    """A label of each row chosen by ordered branches (definition table dim.labels): the
    first whose condition holds gives its label, none `otherwise` (None: no label, NULL)."""

    branches: tuple[tuple[BoundCondition, str], ...]
    otherwise: str | None
    source: SpecPath = ""  # the breakdown's (dimensions[i])


@dataclass(frozen=True)
class BoundOverall:
    """A figure counted over every row of the question, or over each group of the kept
    dimensions only (`keeps`, their places), shown beside each group's own (definition
    table measure.overall)."""

    keeps: tuple[int, ...]
    source: SpecPath


@dataclass(frozen=True)
class BoundGiven:
    """A column of numbers kept in one unit and given in another, and what turns the one into the
    other (spec GivenIn)."""

    table: str
    column: str
    op: Literal["/", "*"]
    by: int


@dataclass(frozen=True)
class TimedMeasure:
    """A measure that takes a period: its time dimension is not optional."""

    label: str
    agg: Aggregation
    target: BoundColumn | None
    filters: tuple[BoundCondition, ...]
    table: BoundTable
    time: BoundColumn
    additivity: Additivity
    source: SpecPath
    metric: str | None = None
    # The metric's own filters (`filters` are the spec's for this measure).
    metric_filters: tuple[BoundPredicate, ...] = ()
    # The metric's own date, which a time bucket of its table reads it along (§2.3).
    own_date: BoundColumn | None = None
    caveats: tuple[str, ...] = ()
    # A ratio's denominator, read on the same rows' table.
    divided_by: BoundMeasure | None = None
    # A denominator's: the measures a numerator's comparison reads, counted only where they
    # hold a value (resolve_fields._defined_rows; said: ratio.defined_rows).
    defined_on: tuple[BoundColumn, ...] = ()
    # Its place among the spec's measures (derived figures take the others).
    index: int = 0
    # The spec's fields read for it before planning (time_sense, by settle.by_sense):
    # consumed where it is (I1).
    read_with: tuple[SpecPath, ...] = ()
    # Its output's name when not m{index}: a ratio's two sides met from two parts.
    name: str = ""
    # Its own rows_in: the rows it counts are those whose subject has (or lacks) rows.
    rows_in: tuple[BoundRowsIn, ...] = ()
    # Aggregates each row's time since the subject's row before (D13).
    gap: BoundGap | None = None
    # first/last: the column rows are ordered by (definition table agg.first_last); list:
    # the order its values are joined in, when said (definition table agg.list).
    by: BoundColumn | None = None
    # list: joined from the largest `by` down, and with what between them.
    descending: bool = False
    separator: str = ", "
    # Aggregates each row's time between two of its dates (definition table between).
    between: BoundBetween | None = None
    # Counts only its rows within a window of days of another date (definition table window).
    window: BoundWindow | None = None
    # Aggregates a number computed on each row (definition table measure.expression).
    expression: BoundExpression | None = None
    count_all_inputs: bool = False
    # Has no value where a row it counts has none (definition table measure.when_missing).
    whole: bool = False
    # Counted over the question's rows, not each group's (definition table measure.overall).
    overall: BoundOverall | None = None
    # The columns it reads that are each read in the unit they are given in (definition table
    # measure.given_in): `target` and `expression` are as its spec writes them, and what is
    # aggregated is expression.as_given.
    given: tuple[BoundGiven, ...] = ()
    # What a subject its rows repeat weighs is decided (spec Repeats): at each of them.
    weighed: bool = False
    # A count of the things its rows are of, each once.
    once: BoundOnce | None = None


@dataclass(frozen=True)
class TimelessMeasure:
    """A measure read without a time dimension: its table has no date, or the question
    has no period and the table's dates leave it open. It cannot take a period."""

    label: str
    agg: Aggregation
    target: BoundColumn | None
    filters: tuple[BoundCondition, ...]
    table: BoundTable
    additivity: Additivity
    source: SpecPath
    metric: str | None = None
    metric_filters: tuple[BoundPredicate, ...] = ()
    own_date: BoundColumn | None = None
    caveats: tuple[str, ...] = ()
    divided_by: BoundMeasure | None = None
    defined_on: tuple[BoundColumn, ...] = ()
    index: int = 0
    read_with: tuple[SpecPath, ...] = ()
    name: str = ""
    rows_in: tuple[BoundRowsIn, ...] = ()
    gap: BoundGap | None = None
    by: BoundColumn | None = None
    descending: bool = False
    separator: str = ", "
    between: BoundBetween | None = None
    window: BoundWindow | None = None
    expression: BoundExpression | None = None
    count_all_inputs: bool = False
    whole: bool = False
    overall: BoundOverall | None = None
    given: tuple[BoundGiven, ...] = ()
    weighed: bool = False
    once: BoundOnce | None = None


BoundMeasure = TimedMeasure | TimelessMeasure


def keeps_its_own(m: BoundMeasure) -> bool:
    """Whether a figure is of the rows its own conditions keep of the question's. A row kept one
    of each thing that the question asks and the figure holds by itself (any_row), written in no
    place of the figure's, is not its own."""
    own = [c for c in m.filters if not isinstance(c, BoundOneRow) or c.source]
    return bool(own or m.metric_filters)


@dataclass(frozen=True)
class BoundLater:
    """rows_in a period later: the other rows' `date` bucketed by `grain`, `after`
    buckets after the counted row's `of` bucketed alike."""

    date: BoundColumn
    of: BoundColumn
    grain: Literal["day", "week", "month"]
    after: int


@dataclass(frozen=True)
class BoundSpan:
    """rows_in over a range of days (definition table `rows_in.range`): the other rows' `date` from
    `start_days` (in) to `end_days` (out) days after the counted row's `of`."""

    date: BoundColumn
    of: BoundColumn
    start_days: int
    end_days: int


@dataclass(frozen=True)
class BoundInside:
    """Definition table during: the counted row's date (`own`, its column or one it reaches
    N:1) from a period row's `start` to its `end`, both in, each read as a day."""

    own: BoundColumn
    start: BoundColumn
    end: BoundColumn


@dataclass(frozen=True)
class BoundHaving:
    """Definition table rows_in.having: what each subject's other rows come to (`agg` of `column`,
    None: their number), compared (`op`) with `value`."""

    agg: Literal["sum", "count", "count_distinct", "avg", "min", "max"]
    column: BoundColumn | None
    op: CompareOp
    value: float
    once: BoundOnce | None = None  # a count of the things the rows are of, each once


@dataclass(frozen=True)
class BoundComing:
    """Definition table rows_in.made: the same of a definition held, where one aggregate of a
    column does not say it: each figure of a subject's rows an aggregate as a measure's is, over
    the rows its own conditions keep (`figures`), and the number made of them (`made`, each by
    its place; None: the one there is)."""

    figures: tuple[TimelessMeasure, ...]
    made: FigureOperand | None
    op: CompareOp
    value: float


@dataclass(frozen=True)
class BoundRowsIn:
    """Whether a counted row's subject has rows in another table (§2.3, D8): tied by the
    row's own columns (`mine`) to the other rows' (`theirs`), both pointing at `subject`;
    the other rows read by their own rules (I10), conditions and the question's period
    on `time` (within="question"), or every row (ever, a period later, a range)."""

    source: SpecPath
    other: BoundTable
    subject: BoundTable
    mine: tuple[BoundColumn, ...]
    theirs: tuple[BoundColumn, ...]
    filters: tuple[BoundPredicate, ...]
    rules: tuple[BoundRule, ...]
    present: bool
    within: Literal["question", "ever"]
    # The conditions on them the code placed (spec RowsIn.kept), and where the spec writes each.
    kept: tuple[tuple[SpecPath, BoundCondition], ...] = ()
    time: BoundColumn | None = None
    # Definition table rows_in.time: in a question of a period, they are read as in one of none,
    # since their own conditions say days of another date than the period's.
    days_said: bool = False
    later: BoundLater | None = None
    span: BoundSpan | None = None
    # With no period, the other table read as the question reads it: every partition when
    # the question reads it as a series (D4), else its newest.
    series: bool = False
    # The counted table's own rows of the day before (a condition's entries,
    # query/sticky.py): read on the question's days moved one day back, never every one.
    day_before: bool = False
    # Definition table rows_in.period: the other rows read in their own days, not the question's.
    period: BoundPeriod | None = None
    # Definition table rows_in.having, rows_in.made: the subjects whose other rows come to so much.
    having: BoundHaving | BoundComing | None = None
    # Of the counted rows and of the other table's, those that several relationships tie to
    # the subject, one followed for them (path.same_rows).
    followed: tuple[OneOf, ...] = ()
    # Definition table rows_in.naming: the other rows are those that name, by their column
    # (`theirs`), the counted row itself, one of their own table, or the row of it that the counted
    # one belongs to; and that such a row is another one, as one that names itself is not.
    naming: BoundCompared | None = None

    @property
    def every_row(self) -> bool:
        if self.day_before:
            return False
        return self.within == "ever" or self.later is not None or self.span is not None


@dataclass(frozen=True)
class BoundNear:
    """The counted rows near a row of `other` (spec Near): the counted row's coordinates
    (`mine`: latitude, longitude) within `within_m` metres of an `other` row's (`theirs`),
    the other rows read by their rules (I10) and conditions, on its newest partition."""

    source: SpecPath
    other: BoundTable
    mine: tuple[BoundColumn, BoundColumn]
    theirs: tuple[BoundColumn, BoundColumn]
    filters: tuple[BoundPredicate, ...]
    rules: tuple[BoundRule, ...]
    within_m: float
    inclusive: bool
    present: bool


@dataclass(frozen=True)
class BoundDuring:
    """Definition table during: the counted rows inside another table's periods, of the same
    subject. `rows`: the period rows, tied and read as a rows_in's other rows are (its rules, its
    conditions, every row); `join`: how a period's columns are reached, beside the row it
    holds (`each`: the answer reads them, a row counted once for each period it is in;
    else once, kept when any period holds it)."""

    source: SpecPath
    rows: BoundRowsIn
    inside: BoundInside
    join: BoundJoin
    each: bool
    # The question's conditions on the periods' table, read here (they choose periods).
    conditions: frozenset[SpecPath] = frozenset()


@dataclass(frozen=True)
class BoundPoint:
    """A date of each counted row (definition table point.pick): `column` reached N:1 from it, or
    picked (`pick`) among `rows`, the other table's rows of the row's subject; `moment`:
    read as a time (hour, minute), else as its day."""

    column: BoundColumn
    moment: bool = False
    pick: Literal["earliest", "latest"] | None = None
    rows: BoundRowsIn | None = None


@dataclass(frozen=True)
class BoundBetween:
    """The time from one date of each row to another, in whole units (definition table between)."""

    start: BoundPoint
    end: BoundPoint
    unit: Literal["day", "hour", "minute"]


@dataclass(frozen=True)
class BoundWindow:
    """The rows whose date (`column`, reached N:1) is `start_days` (in) to `end_days`
    (out) days from the anchor's (definition table window)."""

    source: SpecPath
    column: BoundColumn
    anchor: BoundPoint
    start_days: int
    end_days: int


@dataclass(frozen=True)
class BoundFigure:
    """A figure of the group a formula of them reads, by its measure's place."""

    measure: int


@dataclass(frozen=True)
class BoundFormula:
    """Two of a group's figures, numbers or formulas of them combined (definition table
    derive.formula): a DOUBLE of DOUBLEs, of no value where a figure it reads has none or a
    divisor is 0."""

    op: Literal["+", "-", "*", "/"]
    left: FigureOperand
    right: FigureOperand


FigureOperand = BoundFigure | BoundNumber | BoundFormula


def figures_read(e: FigureOperand) -> tuple[int, ...]:
    """The places of the figures a formula reads, each once, as it first reads them."""
    if isinstance(e, BoundFigure):
        return (e.measure,)
    if isinstance(e, BoundNumber):
        return ()
    return tuple(dict.fromkeys((*figures_read(e.left), *figures_read(e.right))))


@dataclass(frozen=True)
class BoundDerived:
    """A figure made from the others of its row: `of` and `other` are the places of two of
    the spec's measures, base ones or made of others in their turn (definition table
    derive.chain; a place's figure, derive.rank, is any not itself a place), `within` a
    dimension's; a place's direction (`lowest`) and an ntile's buckets; a formula of several
    of them (`formula`, whose first is `of`)."""

    index: int
    label: str
    op: DerivedOp
    of: int
    other: int | None
    within: int | None
    periods: int | None
    source: SpecPath
    lowest: bool | None = None
    buckets: int | None = None
    formula: FigureOperand | None = None

    @property
    def reads(self) -> tuple[int, ...]:
        """The places of the figures it is made of, each once."""
        if self.formula is not None:
            return figures_read(self.formula)
        return tuple(dict.fromkeys(x for x in (self.of, self.other) if x is not None))

    @property
    def ranks(self) -> bool:
        """It is a row's place among the rows (definition table derive.rank)."""
        return self.op in RANK_OPS

    @property
    def of_two(self) -> bool:
        """It is computed on each row from several of its figures: two's difference, sum,
        ratio or change from one to the other, or a formula of them."""
        return self.other is not None or self.formula is not None

    @property
    def reads_back(self) -> bool:
        """It reads the buckets before its own: the one before, the change from it, a
        moving average."""
        return self.op in ("previous", "moving_average") or (
            self.op == "change_rate" and self.other is None
        )

    @property
    def along_time(self) -> bool:
        return self.reads_back or self.op == "running_total"


@dataclass(frozen=True)
class BoundTopPerGroup:
    """The first n groups by a measure within each value of a dimension."""

    dimension: int
    n: int
    measure: int


@dataclass(frozen=True)
class BoundOrder:
    """One of what the question asks its rows in order by (spec `sort`, definition table
    order.asked), the other None: a measure, the highest first, or a dimension, in its values'
    own order; `turned`, the other way."""

    measure: int | None
    dimension: int | None
    turned: bool


@dataclass(frozen=True)
class BoundRows:
    """Definition table top.rows (D41): the groups a top or an offset cuts are the counted
    table's rows, `table`. `keys`: the dimensions (by index) making each group one row, its
    key's columns (`keyed`), else every column of it the answer reads; ties on the ranked
    figure are broken by them, in the ranking's direction. `added`: those added to the
    breakdown for it (top.rows), shown after the asked ones."""

    table: BoundTable
    keys: tuple[int, ...]
    keyed: bool
    added: tuple[int, ...] = ()


@dataclass(frozen=True)
class BoundShareRank:
    """Definition table over.top_share: the inner rows outer measures (`measures`, of one ranking)
    count, those in the top share by the inner figure `by`, ranked among the rows their own
    `conditions` keep whose figure is above 0; `name`: the inner rows' column saying so, per
    percent."""

    name: str
    measures: tuple[int, ...]
    by: str
    conditions: tuple[BoundPredicate, ...]


@dataclass(frozen=True)
class BoundTopShare:
    """Definition table over.top_share: each percent (exact) a row of the answer, its value in the
    inner rows' column `tier`; the ranks within the outer groups (`within`, inner columns),
    ties broken by the inner dimensions in order (`order`)."""

    percents: tuple[Decimal, ...]
    tier: str
    within: tuple[str, ...]
    order: tuple[str, ...]
    ranks: tuple[BoundShareRank, ...]
    source: SpecPath = "top_share"


@dataclass(frozen=True)
class BoundCompare:
    """Groups kept where a measure compares so with another or with a number."""

    measure: int
    op: CompareOp
    other: int | None
    value: float | None
    source: SpecPath


@dataclass(frozen=True)
class BoundFigureTree:
    """Groups whose figures hold every one of its conditions (all_of), any (any_of) or none
    (none_of): definition table measure.labels, a tree of BoundCompare."""

    kind: Literal["all_of", "any_of", "none_of"]
    items: tuple[BoundFigureCondition, ...]


# A condition of a group's figures (definition table measure.labels): one compared, or a tree
# of them. Of a grain of its own: never a row's (BoundCondition), so no plan reads one where
# the other is.
BoundFigureCondition = BoundCompare | BoundFigureTree


@dataclass(frozen=True)
class BoundGroupLabel:
    """A label of each group chosen by its figures (definition table measure.labels), at its
    place among the measures: the first branch whose condition holds gives its label, none
    `otherwise` (None: no label, NULL)."""

    index: int
    label: str
    branches: tuple[tuple[BoundFigureCondition, str], ...]
    otherwise: str | None
    source: SpecPath


@dataclass(frozen=True)
class BoundDimension:
    index: int
    label: str
    column: BoundColumn
    grain: Grain | None
    # A time bucket of the counted table's own date: the axis figures are read along.
    axis: bool
    source: SpecPath
    # The name shown beside a code: through a join to a table of names, or the row's own.
    name: BoundColumn | None = None
    code_domain: str | None = None
    # Every bucket of the calendar is a row, one of no rows too.
    fill: bool = False
    # Of the calendar, only the buckets the group has rows in are rows: a time bucket the
    # question does not ask to fill (2026-12-08 user ruling, news_7). Figures read along
    # time still read every bucket.
    observed: bool = False
    # Two groups, the rows whose subject has rows elsewhere and those without (`column`:
    # the row's own tie column).
    rows_in: BoundRowsIn | None = None
    # A number's range among these edges (definition table dim.bins).
    bins: tuple[float, ...] = ()
    # A label of each row chosen by conditions on it (definition table dim.labels); `column`
    # is then the first column they read, of the row's own reading.
    labels: BoundLabels | None = None
    # What turns the column's values, a number's, into the unit they are given in (definition
    # table measure.given_in): `bins` are in it too.
    given: BoundGiven | None = None

    @property
    def plain(self) -> bool:
        """By a column as it is: no bucket, range, label or presence, nor another unit of it."""
        made = self.grain is not None or self.labels is not None or self.rows_in is not None
        return not (made or self.bins or self.given)


@dataclass(frozen=True)
class BoundMembership:
    """Classification identities and the exact, verified relationship roles."""

    version: Literal[1]
    fact: BoundColumn
    entity: BoundColumn
    bridge: BoundTable
    category: BoundColumn
    entity_join: BoundJoin
    category_join: BoundJoin
    time_basis: Literal["current"]
    null_policy: Literal["keep"]
    source: SpecPath
    category_name: BoundColumn | None = None
    # The person's conditions on the category's own columns, each by its spec path: the
    # categories kept (주요 장르: four of them). Facts in none of them are left out, not
    # unclassified.
    categories: tuple[tuple[SpecPath, BoundPredicate], ...] = ()


@dataclass(frozen=True)
class BoundPeriod:
    start: date
    end: date
    asked: RelativeKind | None  # the relative period it was, if one
    clock: date  # today on the calendar, the day the period was found from
    covered_until: date | None  # the newest day the tables read hold (None: not known)
    column: BoundColumn | None = None  # Period.column
    relative: RelativePeriod | None = None  # as it was asked, when relative
    # The first day the tables read all hold (their first partitions'; None: not known).
    covered_from: date | None = None
    # A part's period moved from the question's (definition table shift.period).
    shift: Shift | None = None
    # On the date of the row each counted row belongs to (definition table period.parent),
    # the days above are of that date's table; the counted rows' own table holds these.
    rows_until: date | None = None
    rows_from: date | None = None

    @property
    def on_parent(self) -> bool:
        """Whether its date is that of the row each counted row belongs to."""
        return self.column is not None and bool(self.column.via)

    @property
    def rows_held(self) -> tuple[date | None, date | None]:
        """The newest and the first day the counted rows' own table holds."""
        if self.on_parent:
            return self.rows_until, self.rows_from
        return self.covered_until, self.covered_from


@dataclass(frozen=True)
class OwnRule:
    """A table's rule: rows holding `value` in `column` are no figure's."""

    column: BoundColumn
    value: str
    hidden: bool = False


@dataclass(frozen=True)
class ParentRule:
    """Rows whose parent row (through `join`) is excluded by its own rules, inherited
    transitively (§2.3): the parent's rules, read on the parent. `partner`: the parent is
    one entity with the row it is reached from (joined key to key, a user and its
    business record), read beside that row in the same check, not in one of its own."""

    join: BoundJoin
    rules: tuple[OwnRule | ParentRule, ...]
    hidden: bool = False
    partner: bool = False


BoundRule = OwnRule | ParentRule


@dataclass(frozen=True)
class BoundStep:
    """A funnel step (D7): its table's rows by `subject` and `time`, those `filters` keep;
    `again`: the steps before it of the same rows alike (a repeat: strictly later)."""

    label: str
    table: BoundTable
    subject: BoundColumn
    time: BoundColumn
    filters: tuple[BoundPredicate, ...]
    again: tuple[int, ...]
    source: SpecPath


@dataclass(frozen=True)
class BoundRoster:
    """The things a breakdown asks every one of (definition table roster.every): the rows of
    `table`, which registers them, read by its rules and the question's conditions on them
    (`filters`). `keys`: each dimension's index, its column and the name shown beside it, as
    a row of `table` holds them. `filters` hold beside those the kinds of things it is not to
    list (Dimension.unlisted), kept off its rows alone. `blank`: the breakdowns that ask for the
    figures of a thing no row is counted for to be left empty (Dimension.blank); none: a count
    or a sum is 0. `named_by`: how the rows of each table counted name one of them, the joins
    followed; none where those rows are the ones of `table` themselves."""

    table: BoundTable
    keys: tuple[tuple[int, BoundColumn, BoundColumn | None], ...]
    filters: tuple[tuple[SpecPath, BoundCondition], ...]
    rules: tuple[BoundRule, ...]
    source: frozenset[SpecPath]
    blank: frozenset[SpecPath] = frozenset()
    named_by: tuple[tuple[BoundJoin, ...], ...] = ()


@dataclass(frozen=True)
class BoundSpec:
    tables: tuple[BoundTable, ...]  # the counted tables, in order
    measures: tuple[BoundMeasure, ...]
    dimensions: tuple[BoundDimension, ...]
    filters: tuple[tuple[SpecPath, BoundCondition], ...]
    period: BoundPeriod | None
    rules: tuple[tuple[str, tuple[BoundRule, ...]], ...]  # table -> its rules
    top: int | None
    lowest: bool
    offset: int
    # The spec's fields that are set: what the plan must consume (I1).
    set_fields: frozenset[SpecPath]
    # The measure the rows are ranked by for top and offset (top.measure: the first unless
    # the question ranks by another), and the order it asks them shown in (definition
    # table order.asked).
    ranked: int = 0
    sort: tuple[BoundOrder, ...] = ()
    dimension_order: DimensionOrder | None = None
    newest_period_first: bool = False
    # Figures made from the aggregated ones, groups kept after (M2).
    derived: tuple[BoundDerived, ...] = ()
    top_per_group: BoundTopPerGroup | None = None
    compare: tuple[BoundCompare, ...] = ()
    # Figures of several tables, or of one table bucketed by several of its dates: each
    # part a spec of one table and one date, met on the breakdown (drill-across, M3).
    parts: tuple[BoundSpec, ...] = ()
    # The question's rows_in: its rows are those whose subject has (or lacks) rows there.
    rows_in: tuple[BoundRowsIn, ...] = ()
    # A question over an inner one (definition table over.inner): the inner query, whose rows are
    # this one's table ("over", columns d0…, m0…).
    inner: BoundSpec | None = None
    # A funnel (D7): its steps, in order.
    steps: tuple[BoundStep, ...] = ()
    # A breakdown or a condition read on another table's column of the same values (a
    # shared axis the analysis measured): (the asked column, the column read, values).
    axes: tuple[tuple[str, str, int], ...] = ()
    # Of a drill-across: the conditions that are one default filter's shares, each on a
    # table it refers to ("filters[i]" paths), each part holding its own (scope.default_filter).
    shares: tuple[tuple[str, ...], ...] = ()
    # The question's windows: every figure's rows within days of another date.
    windows: tuple[BoundWindow, ...] = ()
    # The counted rows inside another table's periods (definition table during).
    during: BoundDuring | None = None
    # The question's rows near another table's (spec Near).
    near: tuple[BoundNear, ...] = ()
    # Of a question over an inner one, the inner rows its ranked figures count (definition table
    # over.top_share).
    top_share: BoundTopShare | None = None
    membership: BoundMembership | None = None
    # Labels of each group chosen by its figures (definition table measure.labels).
    labels: tuple[BoundGroupLabel, ...] = ()
    # The groups a top or an offset cuts are rows of the counted table (definition table
    # top.rows): their ties broken by what makes each one row.
    rows: BoundRows | None = None
    # Every one of the things the breakdown is by, one no row is counted for too.
    roster: BoundRoster | None = None

    def output_of(self, m: BoundMeasure) -> str:
        return m.name or f"m{m.index}"

    def made_from(self, *places: int) -> tuple[BoundDerived, ...]:
        """The figures made of others that those at `places` are made from, themselves
        among them, as they are asked (definition table derive.chain)."""
        derived = {d.index: d for d in self.derived}
        found, left = set[int](), list(places)
        while left:
            if (place := left.pop()) in derived and place not in found:
                found.add(place)
                left += derived[place].reads
        return tuple(d for d in self.derived if d.index in found)

    def comes_to(self, place: int) -> tuple[int, ...]:
        """The places of the base measures the figure at `place` comes to: its own, or those
        every figure it is made from reads that is none."""
        made = {d.index: d for d in self.made_from(place)}
        read = {x for d in made.values() for x in d.reads} if made else {place}
        return tuple(sorted(read - made.keys()))

    @property
    def outputs(self) -> int:
        """How many figures the answer shows: the measures, the derived ones and the
        labels of the groups."""
        return len(self.measures) + len(self.derived) + len(self.labels)

    @property
    def counted_apart(self) -> bool:
        """Whether each figure of several tables has conditions of its own: the rows they keep
        then say which groups there are (definition table over.population)."""
        figures = [m for p in self.parts for m in p.measures]
        return bool(figures) and all(map(keeps_its_own, figures))

    def rules_of(self, table_id: str) -> tuple[BoundRule, ...]:
        return dict(self.rules).get(table_id, ())
