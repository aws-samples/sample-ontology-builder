"""A family of tables that is one table cut by time, confirmed by the analysis.

A source may keep one table as a table per period (payment_p2022_01 ... payment_p2026_07:
a month each). Their family (labels.table_families) is measured disjoint by the partitions
check (partitions.disjoint), and a person confirms it so that a question naming none reads
them all (family.combined). Where the evidence is that strong the analysis confirms it
itself, recorded so (run "analysis:<run>"; a person can still undo it, as any
confirmation, with family.partitioned false), when all of this holds:

- the members are of one shape (partitions.shape: the same columns, types and readings);
- their names are one name and a period mark each (p2022_01, 2022_01, 202201, 2022), the
  rest of the names alike;
- their identity keys are disjoint, measured as the partitions check measures them;
- one time column of theirs holds, in each member, only instants within the member's own
  period, measured (min and max over every row).

A family of populations (a region's copy of a service, EU and US) has no period mark in
its names and is never confirmed here: its rules stay a person's.

Its members' metrics are then one figure each, defined once: those of the first member
are kept, an identical definition on another member dropped (one_metric_per_family),
so a question reads the family's figure, not 55 namesakes of it.
"""

import json
import re
from collections.abc import Callable
from datetime import date

from pydantic import BaseModel

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.labels import table_families
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from core.knowledge.partitions import (
    _id,
    disjoint,
    overlap_query,
    partition_problems,
    read_overlap,
    shape,
)
from core.knowledge.read_budget import ReadBudget
from core.query.scan_estimate import upper_bound

# A period mark in a name: a year, and a month of it (p2022_01, 2022_01, 2022-01, 202201),
# standing apart from other digits.
_MARK = re.compile(
    r"(?<![0-9])(?P<year>(?:19|20)[0-9]{2})(?:[_-]?m?(?P<month>0[1-9]|1[0-2]))?(?![0-9])"
)
# What "analysis-confirmed" says in a family's record (FamilyPartition.run).
BY_ANALYSIS = "analysis:"


def _periods(family: list[TableKnowledge]) -> dict[str, tuple[date, date]] | None:
    """Each member's period [start, end) by its name's mark: a year, or a year and a month
    of it, the rest of every name alike, every member's mark of one kind (all months, or
    all years), no two alike. None: not names of periods."""
    found: dict[str, tuple[date, date]] = {}
    rests = set()
    kinds = set()
    for table in family:
        name = table.name.lower()
        marks = list(_MARK.finditer(name))
        if len(marks) != 1:
            return None
        [matched] = marks
        rests.add(name[: matched.start()] + "#" + name[matched.end() :])
        year = int(matched["year"])
        if matched["month"]:
            month = int(matched["month"])
            start = date(year, month, 1)
            end = date(year + month // 12, month % 12 + 1, 1)
            kinds.add("month")
        else:
            start, end = date(year, 1, 1), date(year + 1, 1, 1)
            kinds.add("year")
        found[table.id] = (start, end)
    if len(rests) != 1 or len(kinds) != 1 or len(set(found.values())) != len(found):
        return None
    return found


def _time_columns(family: list[TableKnowledge]) -> list[str]:
    """The columns of time every member holds by one name and type (a date or a time)."""

    def timed(table: TableKnowledge) -> set[tuple[str, str]]:
        return {
            (c.name, c.type.lower())
            for c in table.columns
            if c.type.lower().startswith(("date", "timestamp"))
        }

    common = set.intersection(*(timed(t) for t in family))
    return sorted(name for name, _ in common)


def ranges_query(family: list[TableKnowledge], columns: list[str]) -> str:
    """Each member's min and max of each column, over every row: one row a member."""
    parts = []
    for i, table in enumerate(family):
        bounds = ", ".join(
            f"CAST(min({_id(c)}) AS DATE) AS {_id(f'min_{n}')}, "
            f"CAST(max({_id(c)}) AS DATE) AS {_id(f'max_{n}')}"
            for n, c in enumerate(columns)
        )
        parts.append(
            f"SELECT {i} AS {_id('member')}, {bounds} FROM {_id(table.database)}.{_id(table.name)}"
        )
    return " UNION ALL ".join(parts)


class TimePartitionRead(BaseModel):
    """One family's confirmation by the analysis: its members, the column it was read by,
    and how it ended."""

    members: list[str]
    outcome: str
    column: str = ""
    scanned_bytes: int = 0


def confirm_time_partitions(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    run: str,
) -> tuple[KnowledgeSnapshot, list[TimePartitionRead]]:
    """The snapshot with each family that is one table cut by time confirmed (module
    docstring), and what each family's reads said. A family already confirmed is left
    as it is."""
    budget = ReadBudget(budget_bytes, query_within)
    confirmed = {tuple(sorted(p.members)) for p in snapshot.partitioned_families}
    families = list(snapshot.partitioned_families)
    reads: list[TimePartitionRead] = []
    for family in table_families(snapshot.tables):
        members = [t.id for t in family]
        if tuple(sorted(members)) in confirmed or len({t.source_id for t in family}) != 1:
            continue
        periods = _periods(family)
        columns = _time_columns(family)
        if periods is None or not columns or len({shape(t) for t in family}) != 1:
            continue
        overlap = overlap_query(family)
        if overlap is None:
            reads.append(TimePartitionRead(members=members, outcome="time.no_key"))
            continue
        ranges = ranges_query(family, columns)
        bounds = [upper_bound(snapshot, overlap), upper_bound(snapshot, ranges)]
        if any(b is None for b in bounds) or sum(b or 0 for b in bounds) > budget.left:
            reads.append(TimePartitionRead(members=members, outcome="time.over_bound"))
            continue
        try:
            measured = read_overlap(budget.run(overlap), family, f"{BY_ANALYSIS}{run}")
            read = budget.run(ranges)
        except QueryFailed:
            reads.append(TimePartitionRead(members=members, outcome="time.failed"))
            continue
        if not disjoint(measured):
            reads.append(TimePartitionRead(members=members, outcome="time.overlapping"))
            continue
        by_member = {int(row[0]): row[1:] for row in read.rows}
        within = [
            column
            for n, column in enumerate(columns)
            if all(
                (bounds_ := by_member.get(i)) is not None
                and bounds_[2 * n] is not None
                and periods[t.id][0] <= date.fromisoformat(str(bounds_[2 * n])[:10])
                and date.fromisoformat(str(bounds_[2 * n + 1])[:10]) < periods[t.id][1]
                for i, t in enumerate(family)
            )
        ]
        if not within:
            reads.append(TimePartitionRead(members=members, outcome="time.outside_period"))
            continue
        trial = snapshot.model_copy(update={"partitioned_families": [*families, measured]})
        if partition_problems(trial, members, measured):
            reads.append(TimePartitionRead(members=members, outcome="time.refused"))
            continue
        n = columns.index(within[0])
        ranges = {
            t.id: [str(by_member[i][2 * n])[:10], str(by_member[i][2 * n + 1])[:10]]
            for i, t in enumerate(family)
        }
        families.append(measured.model_copy(update={"ranges": ranges, "ranged_by": within[0]}))
        reads.append(TimePartitionRead(members=members, outcome="confirmed", column=within[0]))
    return snapshot.model_copy(update={"partitioned_families": families}), reads


def _definition(metric: MetricKnowledge) -> tuple:
    """What a metric computes, its table aside."""
    return (
        metric.aggregation,
        metric.target_column,
        json.dumps([f.model_dump(mode="json") for f in metric.filters], sort_keys=True),
        metric.time_column,
        metric.divide_by is not None,
    )


def one_metric_per_family(
    snapshot: KnowledgeSnapshot, keep: frozenset[str] = frozenset()
) -> KnowledgeSnapshot:
    """For each family the analysis confirmed as one table cut by time, a metric of one
    definition kept once: the first member's (by table id), another member's of the same
    definition dropped (a ratio's denominator then read as the kept one), and one of a
    definition only another member has kept. `keep`: metric ids never dropped (a person's
    edit or term names them). A family a person confirmed is theirs: its metrics stay."""
    first: dict[str, str] = {}
    for family in snapshot.partitioned_families:
        if not family.run.startswith(BY_ANALYSIS):
            continue
        lead = sorted(family.members)[0]
        first.update(dict.fromkeys(family.members, lead))
    if not first:
        return snapshot
    kept_as: dict[tuple, str] = {}
    instead: dict[str, str] = {}
    # The lead member's metrics first, so they are the ones kept.
    ordered = sorted(snapshot.metrics, key=lambda m: m.table != first.get(m.table, m.table))
    for metric in ordered:
        lead = first.get(metric.table)
        if lead is None:
            continue
        key = (lead, _definition(metric))
        if key in kept_as and metric.id not in keep:
            instead[metric.id] = kept_as[key]
        else:
            kept_as.setdefault(key, metric.id)
    kept = [
        m.model_copy(update={"divide_by": instead.get(m.divide_by, m.divide_by)})
        if m.divide_by in instead
        else m
        for m in snapshot.metrics
        if m.id not in instead
    ]
    return snapshot.model_copy(update={"metrics": kept})


def time_partitioned(snapshot: KnowledgeSnapshot) -> frozenset[str]:
    """The members of the families the analysis confirmed as one table cut by time, as
    they still are (partitions.confirmed: a family grown or shrunk is not the one)."""
    from core.knowledge.partitions import confirmed

    still = confirmed(snapshot)
    return frozenset(
        member
        for family in snapshot.partitioned_families
        if family.run.startswith(BY_ANALYSIS)
        for member in family.members
        if member in still
    )


def named_metrics(snapshot: KnowledgeSnapshot) -> frozenset[str]:
    """The metric ids a person's edit or term names: never dropped as a family's repeat."""
    said = json.dumps(
        snapshot.model_dump(mode="json", include={"edits", "terms"}), ensure_ascii=False
    )
    return frozenset(m.id for m in snapshot.metrics if m.id in said)
