"""Compare definitions only after their counted populations have been established.

Cross-table counts need more than a shared name and entity key: a master list and
its participating subset are different figures. Eligible counts have matching time
meaning and verified row grains connected one-to-one with complete coverage and
equal row counts. Confirmed disjoint families and non-overlapping periods are not
alternative definitions. A query may still explicitly compare those other figures.

Eligible definitions are measured by the same plan compiler as a question's answer,
over the newest DAYS days both tables hold, within the analysis budget. Tables of
no known newest day are counted over all their rows when both are small (WHOLE_ROWS),
and not at all otherwise.

Two rates of one table over one numerator, one over the outcomes it counts among (the
successes over the finished ones) and one over every row, are such a pair too
(outcome_rate_pairs): found from their computations, measured the same way.

So are two rates sharing a name on a table of counts per group (a campaign's devices, its
successes) and on the rows it counts (the devices, each with its campaign: summary_pairs;
32.6% and 39.85% were read for one question as the model picked).
Nothing else links them: other tables, other columns counted. What says one summarizes the
other is measured, never named: over the groups the row table's join to the summary meets,
the summary's count per group is the row table's rows of it (more than SUMMARY_SHARE of
them, summary_query). Both rates are legitimate; which is the business's is a person's
decision.

So are two rates of one name on a result-status column whose success and failure values
the knowledge identified (a concept's role binding, knowledge/concept_roles.py), one
counting within those values and one counting another value as a success or a finished
outcome (a "locked" device among the configured ones: role_rate_pairs). Which one is the
business's success rate is a person's decision: asked, never one kept silently.
"""

import hashlib
import logging
import math
from collections.abc import Callable
from datetime import timedelta
from itertools import combinations
from typing import Literal

from pydantic import BaseModel

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.days import earliest_day, newest_day
from core.knowledge.model import (
    DefinitionDay,
    DefinitionPair,
    KnowledgeSnapshot,
    MetricKnowledge,
    SummaryMatch,
    TableKnowledge,
)
from core.knowledge.read_budget import ReadBudget
from core.knowledge.semantics import effective_semantics, namesakes
from core.knowledge.sql import newest_partition
from core.knowledge.time_sense import record_keeping
from core.query.plan import PlanBug, PlanRefusal, answer_rows, compile_plan
from core.query.plan.resolve import time_of
from core.query.scan_estimate import ReadEstimate, read_estimate, upper_bound
from core.query.spec import Dimension, Measure, Period, QuerySpec
from core.sqltree import aliased, all_of, cast, column, fragment, render, select
from core.sqltree import table as table_ref

log = logging.getLogger(__name__)

DAYS = 14
# Tables of no known newest day (no dated partition, no measured date) counted whole, by
# day, when each holds no more rows than this: never a large table read whole.
WHOLE_ROWS = 5_000_000
# Why a pair was not measured when the publish's time for its measurements was spent
# (application/analysis/publish_measures.py): said on its read, beside pair.over_budget.
TIME_SPENT = "publish.measure_time_spent"


def _counts_one(m: MetricKnowledge) -> bool:
    return (
        m.status == "valid"
        and m.aggregation == "count_distinct"
        and m.target_column is not None
        and not m.filters
        and m.divide_by is None
    )


def _counted_grain(table: TableKnowledge, metric: MetricKnowledge) -> set[str]:
    """A verified row is one counted entity, optionally at a recorded time."""
    if not table.key_verified or metric.target_column not in table.key_columns:
        return set()
    clocks = {
        c.name for c in table.columns if c.role == "time" and c.time_sense != "record_keeping"
    }
    keys = set(table.key_columns)
    return keys if keys <= clocks | {metric.target_column} else set()


def _same_population(snapshot: KnowledgeSnapshot, a: MetricKnowledge, b: MetricKnowledge) -> bool:
    """Names and shared entity IDs do not establish equal populations.

    Require measured one-to-one coverage of equally sized, verified grains. This
    excludes a master list versus only participants, and separately stored periods.
    Unproven alternatives remain ordinary queryable metrics, not review obligations.
    """
    left, right = snapshot.table(a.table), snapshot.table(b.table)
    if (
        left.rows is None
        or left.rows <= 0
        or left.rows != right.rows
        or left.role != right.role
        or left.time_character != right.time_character
        or effective_semantics(snapshot, a) != effective_semantics(snapshot, b)
        or bool(a.time_column) != bool(b.time_column)
        or any(c.excludes_rows_when is not None for t in (left, right) for c in t.columns)
        or any({a.table, b.table} <= set(f.members) for f in snapshot.partitioned_families)
    ):
        return False
    if a.time_column and b.time_column:
        if record_keeping(left, a.time_column) or record_keeping(right, b.time_column):
            return False
        starts, ends = (
            [earliest_day(t) for t in (left, right)],
            [newest_day(t) for t in (left, right)],
        )
        if (starts[0] and ends[1] and starts[0] > ends[1]) or (
            starts[1] and ends[0] and starts[1] > ends[0]
        ):
            return False
    left_grain, right_grain = _counted_grain(left, a), _counted_grain(right, b)
    if not left_grain or not right_grain:
        return False
    for join in snapshot.joins:
        if (
            {join.child_table, join.parent_table} != {a.table, b.table}
            or join.cardinality != "1:1"
            or not join.inner_safe
            or join.coverage != 1.0
            or join.parent_unique is not True
            or join.parent_conditions
        ):
            continue
        pairs = set(join.pairs if join.child_table == a.table else [(y, x) for x, y in join.pairs])
        if (
            {x for x, _ in pairs} != left_grain
            or {y for _, y in pairs} != right_grain
            or (a.target_column, b.target_column) not in pairs
        ):
            continue
        if a.time_column and (a.time_column, b.time_column) not in pairs:
            aligned = join.aligned_on
            if join.child_table != a.table and aligned:
                aligned = (aligned[1], aligned[0])
            if aligned != (a.time_column, b.time_column) or join.aligned_coverage != 1.0:
                continue
        return True
    return False


def candidate_pairs(snapshot: KnowledgeSnapshot) -> list[tuple[MetricKnowledge, MetricKnowledge]]:
    """The metric pairs that may be two definitions of one figure, by id order."""
    tables = {t.id: t for t in snapshot.tables}
    counting = sorted((m for m in snapshot.metrics if _counts_one(m)), key=lambda m: m.id)
    return [
        (a, b)
        for a, b in combinations(counting, 2)
        if a.table != b.table
        and a.table in tables
        and b.table in tables
        and tables[a.table].source_id == tables[b.table].source_id
        and namesakes(a, b)
        and _same_population(snapshot, a, b)
    ]


def _conditions(m: MetricKnowledge) -> set[str]:
    return {f.model_dump_json() for f in m.filters}


def outcome_rate_pairs(
    snapshot: KnowledgeSnapshot,
) -> list[tuple[MetricKnowledge, MetricKnowledge]]:
    """Two rates of one table over one numerator: one over the rows of the outcomes it
    counts among (a success rate over the finished ones: interpret, analysis/outcomes),
    one over fewer conditions (over every row). Two definitions of one figure, as two
    counts on two tables are; by id order."""
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    rates = sorted(
        (m for m in valid.values() if m.divide_by in valid and m.divide_by != m.id),
        key=lambda m: m.id,
    )
    pairs = []
    for a, b in combinations(rates, 2):
        if a.table != b.table or a.divide_by == b.divide_by:
            continue
        if (a.aggregation, a.target_column, _conditions(a), a.time_column) != (
            b.aggregation,
            b.target_column,
            _conditions(b),
            b.time_column,
        ):
            continue
        over_a, over_b = valid[a.divide_by], valid[b.divide_by]  # type: ignore[index]
        if (over_a.aggregation, over_a.target_column) != (
            over_b.aggregation,
            over_b.target_column,
        ):
            continue
        narrow, wide = sorted([over_a, over_b], key=lambda m: -len(m.filters))
        extra = [f for f in narrow.filters if f.model_dump_json() not in _conditions(wide)]
        # The narrower denominator: the wider one's conditions and more, each on a column
        # the numerator's conditions name (the outcome column).
        numerator = {f.column for f in a.filters}
        if (
            _conditions(wide) < _conditions(narrow)
            and extra
            and all(f.column in numerator for f in extra)
        ):
            pairs.append((a, b))
    return pairs


def _values_on(m: MetricKnowledge, column: str) -> frozenset[str] | None:
    """The values `m`'s conditions hold `column` to (=, in); None when none holds it, or
    one compares it otherwise (not a set of outcomes)."""
    found: frozenset[str] | None = None
    for f in m.filters:
        if f.column != column:
            continue
        if f.op not in ("=", "in"):
            return None
        values = frozenset(f.value if isinstance(f.value, list) else [f.value])
        found = values if found is None else found & values
    return found


def _within_role(
    m: MetricKnowledge, over: MetricKnowledge, column: str, success: set[str], failure: set[str]
) -> bool | None:
    """Whether rate `m` (over `over`) counts within the role's outcomes on `column`: its
    numerator all successes or all failures, its denominator, when held on the column,
    successes and failures only. None: no rate of that column (its numerator not held
    to values of it)."""
    counted = _values_on(m, column)
    if not counted:
        return None
    if not (counted <= success or counted <= failure):
        return False
    among = _values_on(over, column)
    return among is None or among <= success | failure


def role_rate_pairs(
    snapshot: KnowledgeSnapshot,
) -> list[tuple[MetricKnowledge, MetricKnowledge]]:
    """For each result-status role binding whose success and failure values are known,
    each valid rate of its table and column counting another value as a success or an
    outcome, beside a rate of one name with it (a name collision both are of, or
    namesakes) that counts within them: one pair each, the one within first, the partner
    over a denominator of the same kind (held on the column or not) preferred."""
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    collided = [set(c.metrics) for c in snapshot.name_collisions]

    def related(a: MetricKnowledge, b: MetricKnowledge) -> bool:
        return namesakes(a, b) or any({a.id, b.id} <= ids for ids in collided)

    pairs: list[tuple[MetricKnowledge, MetricKnowledge]] = []
    seen: set[frozenset[str]] = set()
    for concept in snapshot.concepts:
        for binding in concept.role_bindings:
            if not binding.success or not binding.failure:
                continue
            success, failure = set(binding.success), set(binding.failure)
            rates = sorted(
                (
                    m
                    for m in valid.values()
                    if m.table == binding.table and m.divide_by in valid and m.divide_by != m.id
                ),
                key=lambda m: m.id,
            )
            judged = {
                m.id: _within_role(m, valid[m.divide_by], binding.column, success, failure)  # type: ignore[index]
                for m in rates
            }
            within = [m for m in rates if judged[m.id] is True]
            for other in (m for m in rates if judged[m.id] is False):
                partners = [m for m in within if related(m, other)]
                if not partners:
                    continue
                held = _values_on(valid[other.divide_by], binding.column) is not None  # type: ignore[index]
                partners.sort(
                    key=lambda m: (
                        (_values_on(valid[m.divide_by], binding.column) is not None) != held,  # type: ignore[index]
                        m.target_column != other.target_column,
                        m.id,
                    )
                )
                pair = (partners[0], other)
                if frozenset(p.id for p in pair) not in seen:
                    seen.add(frozenset(p.id for p in pair))
                    pairs.append(pair)
    return pairs


def threshold_pairs(
    snapshot: KnowledgeSnapshot,
) -> list[tuple[MetricKnowledge, MetricKnowledge]]:
    """Two valid metrics of one table computing alike but for the number one comparison of
    a measure holds it to (`delay > 0`, `delay > 15`: knowledge/thresholds.py), each pair
    once, by id order: which threshold is the business's is a person's decision, the counts
    measured by day as two counts of two tables are."""
    from core.knowledge.thresholds import threshold

    tables = {t.id: t for t in snapshot.tables}
    found: dict[tuple, list[MetricKnowledge]] = {}
    for m in sorted(snapshot.metrics, key=lambda m: m.id):
        table = tables.get(m.table)
        at = threshold(m, table) if table is not None and m.status == "valid" else None
        if at is None:
            continue
        f = m.filters[at[0]]
        rest = sorted(x.model_dump_json() for i, x in enumerate(m.filters) if i != at[0])
        key = (
            m.table,
            m.aggregation,
            m.target_column,
            m.time_column,
            m.divide_by,
            f.column,
            f.op,
            tuple(rest),
        )
        found.setdefault(key, []).append(m)
    return [pair for group in found.values() for pair in combinations(group, 2)]


# The share of the groups the join meets whose count the summary holds as the row table's
# rows of it, more than: a table of counts per group summarizing the rows. A count equal
# to an unrelated column's group size by chance is rare; one kept as of its group's start
# drifts from the rows as they move (a real summary met 64 of 116 groups, which a 0.9 bar
# held apart, so the question read on either table; two tables summarizing nothing met 30
# of 135 and 0 of 82). A majority.
SUMMARY_SHARE = 0.5
_COUNTS = ("count", "count_distinct")


class Summary(BaseModel):
    """A rate on a summary table (`a`: a sum over a sum of counts per group) and one sharing
    a name with it on the rows it counts (`b`), with the join between them: the row
    table's `rows_column` holding the summary's key `key`, and the summary's count per
    group the rate divides by (`counted`)."""

    a: MetricKnowledge
    b: MetricKnowledge
    key: str
    rows_column: str
    counted: str


def _sum_rate(m: MetricKnowledge, valid: dict[str, MetricKnowledge]) -> MetricKnowledge | None:
    """The denominator of a sum over a sum (a summary's rate), if `m` is one."""
    over = valid.get(m.divide_by or "")
    if m.aggregation != "sum" or over is None or over.id == m.id or over.aggregation != "sum":
        return None
    return over if over.target_column else None


def _count_rate(m: MetricKnowledge, valid: dict[str, MetricKnowledge]) -> bool:
    over = valid.get(m.divide_by or "")
    return m.aggregation in _COUNTS and over is not None and over.aggregation in _COUNTS


def summary_pairs(snapshot: KnowledgeSnapshot) -> list[Summary]:
    """Each rate on a summary table beside each rate sharing a name with it (a label,
    alias or synonym: name_collisions.names_of) on a table of one source joining the
    summary's key of one column by one column (the rows, N:1), by id order: candidates,
    a pair once summary_query measures one summarizing the other."""
    from core.knowledge.name_collisions import names_of

    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    tables = {t.id: t for t in snapshot.tables}
    found: list[Summary] = []
    for j in sorted(snapshot.joins, key=lambda j: j.id):
        summary, rows = tables.get(j.parent_table), tables.get(j.child_table)
        if summary is None or rows is None or summary.id == rows.id:
            continue
        if len(j.pairs) != 1 or j.parent_conditions or summary.source_id != rows.source_id:
            continue
        key = [k for k in summary.key_columns if k not in summary.temporal_partition_keys]
        if not summary.key_verified or key != [j.pairs[0][1]]:
            continue
        counted_rows = [m for m in valid.values() if m.table == rows.id and _count_rate(m, valid)]
        for a in sorted(valid.values(), key=lambda m: m.id):
            over = _sum_rate(a, valid) if a.table == summary.id else None
            if over is None or over.target_column is None:
                continue
            for b in sorted(counted_rows, key=lambda m: m.id):
                if names_of(a) & names_of(b):
                    found.append(
                        Summary(
                            a=a,
                            b=b,
                            key=key[0],
                            rows_column=j.pairs[0][0],
                            counted=over.target_column,
                        )
                    )
    return found


def summary_query(snapshot: KnowledgeSnapshot, found: Summary) -> str:
    """The SQL counting the groups the join meets, and those whose count in the summary is
    the row table's rows of the group, each table on its newest partition."""
    summary, rows = snapshot.table(found.a.table), snapshot.table(found.b.table)
    keyed = column(None, found.rows_column)
    grouped = (
        select(aliased(cast(keyed, "VARCHAR"), "k"), aliased(fragment("count(*)"), "n"))
        .from_(table_ref(rows.database, rows.name))
        .where(all_of([fragment(":k IS NOT NULL", k=keyed), *newest_partition(rows)]))
        .group_by(fragment("1"))
    )
    query = (
        select(
            fragment("count(*)"),
            # Exactly: a count of 2.4 is no group's two rows.
            fragment("count_if(:c = r.n)", c=column("s", found.counted)),
        )
        .with_("r", as_=grouped)
        .from_(table_ref(summary.database, summary.name, "s"))
        .join("r", on=fragment("CAST(:key AS VARCHAR) = r.k", key=column("s", found.key)))
    )
    pinned = all_of(newest_partition(summary, "s"))
    return render(query.where(pinned) if pinned is not None else query)


def summary_match(found: Summary, rows: list[list]) -> SummaryMatch:
    groups, matched = (int(v or 0) for v in rows[0])
    return SummaryMatch(column=f"{found.a.table}.{found.counted}", groups=groups, matched=matched)


def summarizes(match: SummaryMatch) -> bool:
    return match.groups > 0 and match.matched > SUMMARY_SHARE * match.groups


def pair_key(snapshot: KnowledgeSnapshot, pair: tuple[MetricKnowledge, MetricKnowledge]) -> str:
    """A pair as what is measured of it is kept (`done`): its two metrics, what they, their
    tables and the metrics they divide by are, so a pair redefined in between (an edit
    applied) is measured again."""
    a, b = pair
    digest = hashlib.sha256()
    for part in (a, b, snapshot.table(a.table), snapshot.table(b.table)):
        digest.update(part.model_dump_json().encode())
    # What a ratio divides by is part of what it measures: one edited in between is
    # measured again.
    by_id = {m.id: m for m in snapshot.metrics}
    for m in (a, b):
        over = by_id.get(m.divide_by or "")
        digest.update((over.model_dump_json() if over is not None else "").encode())
    return f"{a.id}|{b.id}|{digest.hexdigest()[:16]}"


def measured_pair(
    pair: tuple[MetricKnowledge, MetricKnowledge], days: list[DefinitionDay]
) -> DefinitionPair:
    """The pair as its days measured it: whether it agrees, and its smaller side."""
    a, b = pair
    both = [d.values for d in days if None not in d.values]
    below = {x < y for x, y in both if x != y}  # type: ignore[operator]
    if not days:
        return DefinitionPair(metrics=(a.id, b.id))
    smaller = None
    if below == {True}:
        smaller = a.id
    elif below == {False}:
        smaller = b.id
    agree = all(x == y for x, y in (d.values for d in days))
    return DefinitionPair(metrics=(a.id, b.id), days=days, agree=agree, smaller=smaller)


def pair_query(
    snapshot: KnowledgeSnapshot, pair: tuple[MetricKnowledge, MetricKnowledge]
) -> tuple[str, Callable[[list[list]], list[DefinitionDay]]] | None:
    """The SQL counting both metrics by day over the newest days both tables hold, and
    how its rows read as days; None when the pair has no day to count on."""
    a, b = pair
    tables = [snapshot.table(m.table) for m in pair]
    newest = [newest_day(t) for t in tables]
    # The day each is counted on, as the plan reads a figure with no period named: none
    # found, or several to choose from, is no day to count on.
    bare = QuerySpec(answerable=True)
    dates = [time_of(bare, t, m.time_column)[0] for m, t in zip(pair, tables, strict=True)]
    if None in dates:
        return None
    period = None
    if None not in newest:
        end = min(d for d in newest if d is not None)
        period = Period(start=end - timedelta(days=DAYS - 1), end=end)
    elif not all(t.rows is not None and t.rows <= WHOLE_ROWS for t in tables):
        return None
    # Every day of them is a row, of no rows too (fill): the two agree only where both
    # count 0 on a day either has none of (empty.zero: unasked, only the days of rows).
    day = Dimension(table=a.table, column=dates[0], label="day", time_grain="day", fill=True)
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=a.id, label="a"), Measure(metric=b.id, label="b")],
        dimensions=[day],
        period=period,
    )
    try:
        compiled = compile_plan(snapshot, spec)
    except PlanRefusal:
        # Refused by the plan, which answers questions: not measured, never another reading.
        return None
    except PlanBug as error:
        log.error("definitions: the plan's mistake on %s and %s: %s", a.id, b.id, error)
        return None

    def read(rows: list[list]) -> list[DefinitionDay]:
        own, _ = answer_rows(compiled, rows)
        return [
            DefinitionDay(day=str(r[0])[:10], values=(_number(r[-2]), _number(r[-1]))) for r in own
        ]

    return compiled.sql, read


def _number(value: object) -> float | None:
    if value is None or value == "":
        return None
    return float(value)  # type: ignore[arg-type]


class PairRead(BaseModel):
    """One pair's query of an analysis: the two metrics, what it scanned, how it ended."""

    metrics: tuple[str, str]
    # What it reads at most (scan_estimate.upper_bound): the partitions it keeps of both
    # tables, whole. None: a partition size or count not known.
    bound_bytes: int | None = None
    scanned_bytes: int | None = None
    # What a question's estimate says the query scans (scan_estimate.read_estimate).
    estimate: ReadEstimate | None = None
    # How the bound stood against what was left when it started (read_budget.py): past
    # it, or not known. Recorded only: the read ran as any other.
    bound_note: Literal["", "pair.over_bound", "pair.unbounded"] = ""
    # pair.not_summary: a summary candidate's groups measured apart from the rows
    # (summary_query): no pair.
    outcome: Literal[
        "measured", "pair.unmeasurable", "pair.over_budget", "pair.failed", "pair.not_summary"
    ]
    reason: str = ""


def measure_definition_pairs(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    *,
    source_id: str,
    done: dict[str, tuple[DefinitionPair, PairRead]] | None = None,
    time_left: Callable[[], float] = lambda: math.inf,
) -> tuple[KnowledgeSnapshot, list[PairRead]]:
    """Every candidate pair of `source_id`'s tables on the knowledge as published (merged,
    corrections replayed), each measured in one query stopped past what `budget_bytes`
    has left (`query_within(left)`), its upper bound recorded and noted (read_budget.py).
    A pair not measured keeps what the version before
    measured of the same two metrics, said; a person's decision stays with its pair;
    another source's pairs stay as they were. `done`: pairs already measured by this
    analysis (a publish tried again over a newer version, or resumed in another round),
    by pair_key, not asked again. `time_left`: what the measurements may still take; at
    none, a pair not yet measured is not (pair.over_budget, TIME_SPENT), its query not
    even compiled (seconds of the plan's checks on a large project)."""
    done = {} if done is None else done
    sources = {t.id: t.source_id for t in snapshot.tables}
    owners = {metric.id: metric.table for metric in snapshot.metrics}
    before = {p.metrics: p for p in snapshot.definition_pairs}
    kept = [
        p
        for p in snapshot.definition_pairs
        if any(sources.get(owners.get(i, "")) != source_id for i in p.metrics)
    ]
    reads: list[PairRead] = []
    pairs: list[DefinitionPair] = []
    budget = ReadBudget(
        budget_bytes - sum(r.scanned_bytes or 0 for _, r in done.values()), query_within
    )

    summary_of: dict[tuple[str, str], SummaryMatch] = {}

    def keep(pair: DefinitionPair, read: PairRead) -> None:
        old = before.get(pair.metrics)
        if pair.agree is None and old is not None and old.agree is not None:
            pair = pair.model_copy(
                update={"days": old.days, "agree": old.agree, "smaller": old.smaller}
            )
        decided = old.decided if old is not None and old.decided in pair.metrics else None
        summary = summary_of.get(pair.metrics, pair.summary)
        pairs.append(pair.model_copy(update={"decided": decided, "summary": summary}))
        reads.append(read)

    candidates = [*candidate_pairs(snapshot), *outcome_rate_pairs(snapshot)]
    found = {frozenset(m.id for m in pair) for pair in candidates}
    candidates += [p for p in role_rate_pairs(snapshot) if frozenset(m.id for m in p) not in found]
    found = {frozenset(m.id for m in pair) for pair in candidates}
    candidates += [p for p in threshold_pairs(snapshot) if frozenset(m.id for m in p) not in found]
    found = {frozenset(m.id for m in pair) for pair in candidates}
    # A summary's rate and the rows' sharing a name: a pair once one is measured to count
    # the other's rows by group, each table pair's groups read once.
    # What each summary's groups read is kept with the pairs (`done`, under its own key): a
    # publish paused and resumed reads it there, not again, nor loses it (a pair measured
    # before the pause is not lost to a resumed round with no time left).
    groups: dict[str, tuple[SummaryMatch | PairRead, int]] = {}
    for summary in summary_pairs(snapshot):
        ids = (summary.a.id, summary.b.id)
        if frozenset(ids) in found or sources.get(summary.a.table) != source_id:
            continue
        kept_as = _summary_key(snapshot, summary)
        match: SummaryMatch | PairRead | None = (
            done[kept_as][0].summary if kept_as in done else None
        )
        if match is None:
            sql = summary_query(snapshot, summary)
            if sql not in groups:
                groups[sql] = _summary_read(sql, summary, budget, time_left)
            match, scanned = groups[sql]
            if isinstance(match, SummaryMatch):
                outcome: Literal["measured", "pair.not_summary"] = (
                    "measured" if summarizes(match) else "pair.not_summary"
                )
                done[kept_as] = (
                    DefinitionPair(metrics=ids, summary=match),
                    # Its bytes counted once a table pair, against what is left later.
                    PairRead(metrics=ids, outcome=outcome, scanned_bytes=scanned),
                )
                groups[sql] = (match, 0)
        if isinstance(match, PairRead):
            old = before.get(ids)
            if old is None or old.summary is None:
                continue  # not measured now, nor before: no pair
            match = old.summary
        if not summarizes(match):
            reads.append(
                PairRead(metrics=ids, outcome="pair.not_summary", reason=match.model_dump_json())
            )
            continue
        summary_of[ids] = match
        candidates.append((summary.a, summary.b))
        found.add(frozenset(ids))
    for pair in candidates:
        ids = (pair[0].id, pair[1].id)
        if sources.get(pair[0].table) != source_id:
            continue
        key = pair_key(snapshot, pair)
        if key in done:
            keep(*done[key])
            continue
        unmeasured = DefinitionPair(metrics=ids)
        if time_left() <= 0:
            keep(
                unmeasured,
                PairRead(metrics=ids, outcome="pair.over_budget", reason=TIME_SPENT),
            )
            continue
        query = pair_query(snapshot, pair)
        if query is None:
            done[key] = (unmeasured, PairRead(metrics=ids, outcome="pair.unmeasurable"))
            keep(*done[key])
            continue
        sql, read = query
        bound = upper_bound(snapshot, sql)
        asked = PairRead(
            metrics=ids,
            bound_bytes=bound,
            estimate=read_estimate(snapshot, sql),
            outcome="measured",
        )
        if budget.spent:
            keep(unmeasured, asked.model_copy(update={"outcome": "pair.over_budget"}))
            continue
        if (note := budget.note(bound)) is not None:
            asked = asked.model_copy(update={"bound_note": f"pair.{note}"})
        try:
            result = budget.run(sql)
        except QueryFailed as error:
            failed = asked.model_copy(
                update={
                    "scanned_bytes": error.scanned_bytes or None,
                    "outcome": "pair.failed",
                    "reason": str(error)[:300],
                }
            )
            done[key] = (unmeasured, failed)
            keep(unmeasured, failed)
            continue
        measured = asked.model_copy(update={"scanned_bytes": result.scanned_bytes})
        done[key] = (measured_pair(pair, read(result.rows)), measured)
        keep(*done[key])
    return snapshot.model_copy(update={"definition_pairs": [*kept, *pairs]}), reads


def _summary_key(snapshot: KnowledgeSnapshot, summary: Summary) -> str:
    """What a summary candidate's read is kept under: its two rates and tables (pair_key),
    the metrics they divide by, and the query itself, so a candidate redefined in between
    (an edit of a denominator, another count column) is read again, never keeping the
    evidence read for the one before."""
    digest = hashlib.sha256(summary_query(snapshot, summary).encode())
    by_id = {m.id: m for m in snapshot.metrics}
    for m in (summary.a, summary.b):
        over = by_id.get(m.divide_by or "")
        digest.update((over.model_dump_json() if over is not None else "").encode())
    return f"summary|{pair_key(snapshot, (summary.a, summary.b))}|{digest.hexdigest()[:16]}"


def _summary_read(
    sql: str,
    summary: Summary,
    budget: ReadBudget,
    time_left: Callable[[], float],
) -> tuple[SummaryMatch | PairRead, int]:
    """What a summary candidate's groups read and the bytes it scanned, or why they were
    not read."""
    ids = (summary.a.id, summary.b.id)
    if time_left() <= 0:
        return PairRead(metrics=ids, outcome="pair.over_budget", reason=TIME_SPENT), 0
    if budget.spent:
        return PairRead(metrics=ids, outcome="pair.over_budget"), 0
    try:
        result = budget.run(sql)
    except QueryFailed as error:
        return PairRead(metrics=ids, outcome="pair.failed", reason=str(error)[:300]), 0
    return summary_match(summary, result.rows), result.scanned_bytes or 0


def catalog_marks(
    snapshot: KnowledgeSnapshot, name: Callable[[MetricKnowledge], str]
) -> dict[str, dict[str, object]]:
    """What a catalog says beside each metric of a pair measured apart and decided, by
    metric id, the other one called by `name` (its id, or its label and table where the
    catalog shows no ids): which is the project's. Undecided, a catalog says nothing: the
    model picks as the question reads and the answer names the other (definition_notes);
    marked undecided, the SPARQL writer tried what it otherwise refused and wrote what
    does not parse. A pair equal on every measured day, or not
    measured, is no mark."""
    metrics = {m.id: m for m in snapshot.metrics}
    marks: dict[str, dict[str, object]] = {}
    for pair in snapshot.definition_pairs:
        if pair.agree is not False or pair.decided is None:
            continue
        if not all(i in metrics for i in pair.metrics):
            continue
        for mine, other in (pair.metrics, pair.metrics[::-1]):
            if pair.decided == mine:
                marks[mine] = {"project_definition": True}
            else:
                marks[mine] = {"project_definition_is": name(metrics[other])}
    return marks
