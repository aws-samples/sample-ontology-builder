"""I15 (COMPILER-DESIGN.md §2.4): what a plan will read, estimated from the plan before it
runs, and a question refused with a code when that is over the budget.

A read is a table's partitions: counted from the node that says which (pinned: one, a
range of days: its partitions, every partition: not counted, as the knowledge holds no
first partition), times the bytes of one partition (`sizes`: table id -> bytes of one
partition, or of the whole table when it has no dated partition; the profile's, passed by
the caller). Every read the SQL makes is one: a part's scan, each parent joined (its
newest partition, or the child's days when joined by day), each parent a rule reads
(EXISTS). A calendar's snapshot days read the partition column alone (no bytes).

The knowledge does not hold a partition's size (TableKnowledge.partition_bytes, §3) nor
a table's first partition: without them a read is not sized and the question is not
refused on it, and the answer says so.

A refusal says the estimate and how far the period can be narrowed to fit: the reads
that follow the period's days scale with them, the others do not.
"""

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.plan.bound import BoundJoin, BoundPeriod, BoundTable, OwnRule, ParentRule
from knoria_core.query.plan.derived import made_after, plan_derived
from knoria_core.query.plan.errors import PlanRefusal, Unsupported
from knoria_core.query.plan.nodes import (
    Aggregate,
    EveryPartition,
    Filter,
    InPeriod,
    JoinN1,
    Part,
    PartitionWindow,
    Pin,
    Scan,
    walk,
)
from knoria_core.query.plan.periods import relative_days
from knoria_core.query.plan.resolve import counted_tables, join_path, resolve
from knoria_core.query.plan.rewrite import share_scans
from knoria_core.query.plan.single import plan_single
from knoria_core.query.spec import Measure, QuerySpec, RelativePeriod

# The bytes a question's query may scan: the answer path stops a query scanning more
# while it runs (knoria_api.settings.question_scan_limit_bytes, the same default); the
# plan refuses it before it runs.
QUESTION_SCAN_BUDGET_BYTES = 20 * 1024**3


@dataclass(frozen=True)
class Read:
    """One read of a table: `partitions` (None: every partition, not counted), each of
    `per_partition` bytes (None: not known); `by_period`: its partitions are the
    period's days."""

    table: str
    partitions: int | None
    per_partition: int | None
    by_period: bool = False

    @property
    def bytes(self) -> int | None:
        if self.partitions is None or self.per_partition is None:
            return None
        return self.partitions * self.per_partition


@dataclass(frozen=True)
class Cost:
    reads: tuple[Read, ...]

    @property
    def partitions(self) -> int:
        return sum(r.partitions or 0 for r in self.reads)

    @property
    def known_bytes(self) -> int:
        """The bytes of the reads that are sized: at least what the query scans."""
        return sum(r.bytes or 0 for r in self.reads)

    @property
    def unsized(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(r.table for r in self.reads if r.bytes is None))


def _grain(table: BoundTable) -> str:
    """How much one partition of the dated key holds: a day, a month or a year, read from
    how the newest one is written (a day when not known)."""
    value = dict(table.latest).get(table.partition_keys[0], "") if table.partition_keys else ""
    digits = "".join(ch for ch in value if ch.isdigit())
    return {8: "day", 6: "month", 4: "year"}.get(len(digits), "day")


def partitions_in(grain: str, start: date, end: date) -> int:
    """The partitions of a key of `grain` (a day, a month, a year) from `start` to `end`."""
    if end < start:
        return 0
    if grain == "month":
        return (end.year - start.year) * 12 + end.month - start.month + 1
    if grain == "year":
        return end.year - start.year + 1
    return (end - start).days + 1


def _partitions(table: BoundTable, plan: Part) -> tuple[int | None, bool]:
    """How many of the table's partitions the part reads, and whether by the period."""
    if not table.partition_keys:
        return 1, False
    for n in walk(plan):
        if not (isinstance(n, Filter) and n.scope == "partition"):
            continue
        p = n.predicate
        if isinstance(p, Pin):
            return 1, False
        if isinstance(p, InPeriod | PartitionWindow):
            return partitions_in(_grain(table), p.start, p.end), True
        if isinstance(p, EveryPartition):
            return None, False
    return None, False


def _rule_parents(rule: OwnRule | ParentRule) -> Iterator[BoundJoin]:
    if isinstance(rule, ParentRule):
        yield rule.join
        for inner in rule.rules:
            yield from _rule_parents(inner)


def _parent_read(join: BoundJoin, child: tuple[int | None, bool], sizes: Mapping[str, int]) -> Read:
    """A parent joined: its newest partition, or the child's days when joined by day."""
    parent = join.parent
    size = sizes.get(parent.id)
    if not parent.partition_keys:
        return Read(parent.id, 1, size)
    if join.aligned_on:
        return Read(parent.id, child[0], size, child[1])
    if parent.latest:
        return Read(parent.id, 1, size)
    return Read(parent.id, None, size)


def estimate(plan: Part, sizes: Mapping[str, int]) -> Cost:
    """Every read of the plan: each aggregation's scan, its joins and its rules' parents."""
    reads: list[Read] = []
    for grouped in (n for n in walk(plan) if isinstance(n, Aggregate)):
        scan = next(n for n in walk(grouped) if isinstance(n, Scan))
        own = _partitions(scan.table, grouped)
        reads.append(Read(scan.table.id, own[0], sizes.get(scan.table.id), own[1]))
        for n in walk(grouped):
            if isinstance(n, JoinN1):
                reads.append(_parent_read(n.via[-1], own, sizes))
            elif isinstance(n, Filter) and isinstance(n.predicate, OwnRule | ParentRule):
                reads += [_parent_read(j, own, sizes) for j in _rule_parents(n.predicate)]
    return Cost(tuple(reads))


def _size(n: float) -> str:
    return f"{n / 1024**3:.1f}GB"


def check_i15(cost: Cost, period: BoundPeriod | None, budget: int) -> None:
    """Refuse, before it runs, a plan whose sized reads alone are over `budget`, saying
    how far the period can be narrowed for it to fit."""
    known = cost.known_bytes
    if known <= budget:
        return
    fixed = sum(r.bytes or 0 for r in cost.reads if not r.by_period)
    days = (period.end - period.start).days + 1 if period is not None else None
    scaled = known - fixed
    alternative = "기간을 좁혀도 한도를 넘습니다. 테이블이나 기준을 줄여 주세요."
    if days and scaled > 0:
        per_day = scaled / days
        fits = math.floor((budget - fixed) / per_day) if budget > fixed else 0
        if 1 <= fits < days:
            alternative = f"기간을 {fits}일로 좁히면 약 {_size(fixed + per_day * fits)}입니다."
        else:
            alternative = (
                f"기간을 하루로 좁혀도 약 {_size(fixed + per_day)}라 한도를 넘습니다. "
                "테이블이나 기준을 줄여 주세요."
            )
    tables = ", ".join(dict.fromkeys(r.table for r in cost.reads))
    raise Unsupported(
        "cost.over_budget",
        estimate=_size(known),
        budget=_size(budget),
        partitions=cost.partitions,
        tables=tables,
        alternative=alternative,
    )


# ======================================================================================
# Figures of several tables (drill-across): not planned yet (M3), estimated all the same
# ======================================================================================


def _table_of(snapshot: KnowledgeSnapshot, m: Measure) -> str | None:
    if m.metric:
        found = next((x for x in snapshot.metrics if x.id == m.metric), None)
        return found.table if found else None
    return m.table


def _reaches(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    try:
        join_path(snapshot, start, goal)
    except PlanRefusal:
        return False
    return True


def table_parts(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[QuerySpec]:
    """Each counted table's part of a spec of several: its measures, and the conditions
    and breakdowns its rows reach (what that table's scan reads by)."""
    parts = []
    for table in counted_tables(snapshot, spec):
        measures = [
            m for m in spec.measures if m.derive is None and _table_of(snapshot, m) == table
        ]
        parts.append(
            spec.model_copy(
                update={
                    "measures": measures,
                    "filters": [c for c in spec.filters if _reaches(snapshot, table, c.table)],
                    "dimensions": [
                        d for d in spec.dimensions if _reaches(snapshot, table, d.table)
                    ],
                    "top": None,
                    "offset": 0,
                    "top_per_group": None,
                    "compare": [],
                }
            )
        )
    return parts


def across_cost(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date, sizes: Mapping[str, int]
) -> Cost:
    """The reads of each table's part, each planned as one table's (a part the plan
    refuses reads nothing counted)."""
    reads: list[Read] = []
    for asked in table_parts(snapshot, spec):
        try:
            bound = resolve(snapshot, asked, today=today)
            plan = plan_derived(bound) if made_after(bound) else plan_single(bound)
        except PlanRefusal:
            continue
        reads += estimate(share_scans(plan), sizes).reads
    return Cost(tuple(reads))


def asked_period(snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date) -> BoundPeriod | None:
    """The spec's period on the calendar, for how far it can be narrowed."""
    if spec.period is None:
        return None
    if isinstance(spec.period, RelativePeriod):
        start, end = relative_days(spec.period, today)
    else:
        start, end = spec.period.start, spec.period.end
    return BoundPeriod(start=start, end=end, asked=None, clock=today, covered_until=None)
