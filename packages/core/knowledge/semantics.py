"""What a metric's number is in time, measured: events in a period, the state of each day,
or a total to that day. One label can name all three ("활성 유저 수": the users active in
a period from the activity events, the users active that day in a daily snapshot,
everyone ever active by that day), and which one a question means is not in the label.

An event table's metric counts events (`event`). A snapshot's metric reads a column per
entity per day; followed across consecutive days, a total to date never goes down and
grows for some (`cumulative`), a day's state goes down as well as up (`state`). Measured
over up to PAIRS consecutive partition pairs from the newest, never from the column's
name: two quiet days would read a state as a total. Too little movement, or fewer than
two pairs, is `unknown`, shown as unknown and never guessed.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult, ScanStopped
from core.knowledge.dynamics import dynamics_columns, dynamics_query, read_dynamics
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    ValueDynamics,
)
from core.knowledge.read_budget import bound_note
from core.knowledge.sql import column_type, date_form, typed
from core.query.scan_estimate import ReadEstimate, read_estimate
from core.sqltree import all_of, render
from core.sqltree import column as col
from core.sqltree import table as table_ref

PAIRS = 7
# A total to date grows for some entities between two days: at least this share of the
# entities compared, in one pair at least, or the movement is too little to tell.
MIN_GROWING_SHARE = 0.001
_NUMERIC = ("tinyint", "smallint", "int", "integer", "bigint", "float", "real", "double", "decimal")


@dataclass(frozen=True)
class PairCount:
    """One day against the day before, for one column: the entities on both days, and
    those whose value went down and up."""

    compared: int
    decreased: int
    increased: int


def classify(pairs: list[PairCount]) -> str:
    """cumulative: no entity went down on any pair and a real share went up; state: some
    went down; unknown: fewer than two pairs, or too little movement to tell."""
    if len(pairs) < 2:
        return "unknown"
    if any(p.decreased for p in pairs):
        return "state"
    grew = max((p.increased / p.compared for p in pairs if p.compared), default=0.0)
    return "cumulative" if grew >= MIN_GROWING_SHARE else "unknown"


def _numeric(table: TableKnowledge, column: str | None) -> bool:
    return bool(column) and column_type(table, column).lower().startswith(_NUMERIC)


def measured_columns(table: TableKnowledge, metric: MetricKnowledge) -> list[str]:
    """The columns whose movement says what a snapshot metric is: its numeric filters (a
    count of those holding a value), else its numeric target (a sum of it)."""
    filters = [f.column for f in metric.filters if _numeric(table, f.column)]
    target = [metric.target_column] if _numeric(table, metric.target_column) else []
    return list(dict.fromkeys(filters or target))


def _days(table: TableKnowledge) -> list[str] | None:
    """The newest PAIRS + 1 partition values, newest first, as the partition writes days;
    None when its newest or its form is not known."""
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    if key is None or key not in table.latest_partition:
        return None
    column = next((c for c in table.columns if c.name == key), None)
    form = date_form(table, column) if column else None
    newest = table.latest_partition[key]
    try:
        day = date.fromisoformat(newest) if form == "iso_date" else None
        if form == "compact_date":
            day = date(int(newest[:4]), int(newest[4:6]), int(newest[6:8]))
    except ValueError:
        return None
    if day is None:
        return None
    days = [day - timedelta(days=n) for n in range(PAIRS + 1)]
    return [d.isoformat() if form == "iso_date" else d.strftime("%Y%m%d") for d in days]


def _followed(table: TableKnowledge) -> tuple[str | None, list[str]]:
    """The day a movement query follows a table along, and the entity it follows."""
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    return key, [k for k in table.key_columns if k != key]


def movement_query(table: TableKnowledge, columns: list[str]) -> str | None:
    """Each day against the day before, for each column: the entities compared and those
    that went down and up. One read of the table's newest days (pruned by literal
    partition values), each entity's row against its own before it (`lag`), compared only
    when that row is of the day before. None when the table cannot be followed per entity
    (no counted key beyond its partition, no newest day of a known form)."""
    days = _days(table)
    key, entity = _followed(table)
    if days is None or key is None or not entity or not table.key_verified or not columns:
        return None
    kind = column_type(table, key)
    pairs = exp.select("*").from_(
        exp.Values(
            expressions=[
                exp.Tuple(expressions=[typed(kind, cur), typed(kind, prev)])
                for cur, prev in pairwise(days)
            ],
            alias=exp.TableAlias(
                this=exp.to_identifier("pairs"),
                columns=[exp.to_identifier("cur_day"), exp.to_identifier("prev_day")],
            ),
        )
    )

    def before(ref: exp.Expression) -> exp.Window:
        return exp.Window(
            this=exp.func("lag", ref),
            partition_by=[col(None, k) for k in entity],
            order=exp.Order(expressions=[exp.Ordered(this=col(None, key))]),
        )

    # Named apart from the table's own columns: v0 and b0 are column 0 on its day and
    # the day before, b_day the day before.
    followed = (
        exp.select(
            exp.alias_(col(None, key), "day", quoted=True),
            exp.alias_(before(col(None, key)), "b_day", quoted=True),
            *(exp.alias_(col(None, c), f"v{i}", quoted=True) for i, c in enumerate(columns)),
            *(
                exp.alias_(before(col(None, c)), f"b{i}", quoted=True)
                for i, c in enumerate(columns)
            ),
        )
        .from_(table_ref(table.database, table.name))
        .where(exp.In(this=col(None, key), expressions=[typed(kind, d) for d in days]))
    )
    select: list[exp.Expression] = [exp.alias_(col("m", "day"), "day", quoted=True)]
    for i in range(len(columns)):
        now, then = col("m", f"v{i}"), col("m", f"b{i}")
        both = all_of(
            [
                exp.not_(exp.Is(this=now, expression=exp.Null())),
                exp.not_(exp.Is(this=then, expression=exp.Null())),
            ]
        )
        select += [
            exp.alias_(exp.func("count_if", both), f"n{i}", quoted=True),
            exp.alias_(
                exp.func("count_if", exp.LT(this=now, expression=then)), f"down{i}", quoted=True
            ),
            exp.alias_(
                exp.func("count_if", exp.GT(this=now, expression=then)), f"up{i}", quoted=True
            ),
        ]
    on = all_of(
        [
            exp.EQ(this=col("m", "day"), expression=col("p", "cur_day")),
            exp.EQ(this=col("m", "b_day"), expression=col("p", "prev_day")),
        ]
    )
    query = (
        exp.select(*select)
        .from_(followed.subquery("m"))
        .join(pairs.subquery("p"), on=on)
        .group_by(col("m", "day"))
    )
    return render(query)


def probe_query(table: TableKnowledge, columns: list[str]) -> str | None:
    """The columns a movement query reads, on its newest day alone: what one partition of
    them takes, read whole (a checksum of each, which no file's statistics answer)."""
    days = _days(table)
    key, entity = _followed(table)
    if days is None or key is None:
        return None
    query = (
        exp.select(
            *(
                exp.alias_(exp.func("checksum", col(None, c)), f"c{i}", quoted=True)
                for i, c in enumerate(dict.fromkeys([*entity, *columns]))
            )
        )
        .from_(table_ref(table.database, table.name))
        .where(exp.EQ(this=col(None, key), expression=typed(column_type(table, key), days[0])))
    )
    return render(query)


def read_movement(rows: list[list[str | None]], width: int) -> list[list[PairCount]]:
    """The query's rows (a day each) as each column's pairs."""
    found: list[list[PairCount]] = [[] for _ in range(width)]
    for row in rows:
        if len(row) < 1 + 3 * width:
            continue  # not the movement query's row: nothing is read from it
        for i in range(width):
            n, down, up = (int(v or 0) for v in row[1 + 3 * i : 4 + 3 * i])
            if n:
                found[i].append(PairCount(n, down, up))
    return found


def semantics_of(
    snapshot: KnowledgeSnapshot, movement: dict[tuple[str, str], str]
) -> dict[str, str]:
    """Each valid metric's time semantics from its table's role and its columns'
    measured movement ((table, column) -> classify's word): event for an event table's,
    a snapshot's by its columns (any state -> state; all cumulative -> cumulative; none
    measured: a day's population, state), unknown otherwise."""
    tables = {t.id: t for t in snapshot.tables}
    found: dict[str, str] = {}
    for metric in snapshot.metrics:
        table = tables.get(metric.table)
        if table is None or metric.status != "valid":
            continue
        if table.role == "event":
            found[metric.id] = "event"
            continue
        if table.role != "snapshot" or not table.temporal_partition_keys:
            found[metric.id] = "unknown"
            continue
        columns = measured_columns(table, metric)
        words = [movement.get((table.id, c), "unknown") for c in columns]
        if not columns or "state" in words:
            found[metric.id] = "state"
        elif words and all(w == "cumulative" for w in words):
            found[metric.id] = "cumulative"
        else:
            found[metric.id] = "unknown"
    return found


class MovementRead(BaseModel):
    """One movement query of an analysis: its table, its bound and what it scanned, and
    how it ended (`measured`, or the code of why its columns stay unknown)."""

    table: str
    columns: int
    # What it reads at most (upper_bound): its newest PAIRS + 1 partitions, of the
    # columns it reads. None: not profiled.
    bound_bytes: int | None
    # A bound past what the budget had left: what one partition of its columns took, read
    # first (probe_query); the query ran only if PAIRS + 1 times that fitted.
    probe_bytes: int | None = None
    scanned_bytes: int | None = None
    # What a question's estimate says the query scans (scan_estimate.read_estimate).
    estimate: ReadEstimate | None = None
    # How the bound stood against what was left when it started (read_budget.py): past
    # it, or not known. Recorded only: the read ran as before.
    bound_note: Literal["", "semantics.over_bound", "semantics.unbounded"] = ""
    outcome: Literal["measured", "semantics.over_budget", "semantics.failed"]
    reason: str = ""
    # A metric's movement, or a snapshot's codes' values (knowledge/dynamics.py).
    kind: Literal["movement", "dynamics"] = "movement"


def upper_bound(table: TableKnowledge) -> int | None:
    """What a table's movement query reads at most: its newest PAIRS + 1 partitions whole
    (partition_bytes, the largest of the newest). Not the columns it reads: the engine
    reads a columnar file by more than its columns (Trino reads an ORC stripe under 8 MiB
    whole and merges reads less than 1 MiB apart, a Parquet file's alike), so a bound of
    the columns' bytes or widths is no bound; on a warehouse of 30 to 55 columns a stripe,
    a read scanned 10.2 times its column bound. A format's columns bound its
    reads only where its measured scanned / estimated ratios show it. None: no partition
    size known. A bound only decides whether a read is tried, its one partition read first
    when past what is left: each read is stopped past what the budget has left
    (measure_semantics), whatever it said."""
    return None if table.partition_bytes is None else (PAIRS + 1) * table.partition_bytes


def failed(read: MovementRead, error: QueryFailed) -> MovementRead:
    return read.model_copy(update={"outcome": "semantics.failed", "reason": str(error)[:300]})


def measure_semantics(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
) -> tuple[KnowledgeSnapshot, list[MovementRead]]:
    """Each valid metric's time semantics, measured: one movement query per snapshot table
    its metrics read (their columns together), within `budget_bytes` for them all. The
    smallest are read first, each stopped past what the budget has left
    (`query_within(bytes)`). One whose bound is more than that has one partition of its
    columns read first, within an eighth of the bound or of what is left, and is run only
    if PAIRS + 1 times what that took fits; else not run, its probe's bytes said. A table not
    read, or whose query fails, leaves its metrics not measured (a transient failure is
    no verdict), said so with its code, and the analysis goes on."""
    tables = {t.id: t for t in snapshot.tables}
    wanted: dict[str, list[str]] = {}
    for metric in snapshot.metrics:
        table = tables.get(metric.table)
        if metric.status != "valid" or table is None or table.role != "snapshot":
            continue
        wanted.setdefault(table.id, [])
        for c in measured_columns(table, metric):
            if c not in wanted[table.id]:
                wanted[table.id].append(c)
    queries = [
        (table_id, columns, sql, upper_bound(tables[table_id]))
        for table_id, columns in wanted.items()
        if (sql := movement_query(tables[table_id], columns)) is not None
    ]
    # Smallest first, a bound not known last: the budget measures as many as it can.
    queries.sort(key=lambda q: (q[3] is None, q[3] or 0, q[0]))
    # Then each snapshot's codes' values, in what the movement reads left (dynamics.py).
    coded = [
        (t.id, found, sql, upper_bound(t))
        for t in snapshot.tables
        if (found := dynamics_columns(t, snapshot.code_domains))
        and (sql := dynamics_query(t, found)) is not None
    ]
    coded.sort(key=lambda q: (q[3] is None, q[3] or 0, q[0]))
    movement: dict[tuple[str, str], str] = {}
    reads: list[MovementRead] = []
    budget = _Budget(budget_bytes, query_within, snapshot)
    for table_id, columns, sql, bound in queries:
        read, result = budget.run(tables[table_id], columns, sql, bound)
        reads.append(read)
        if result is None:
            continue
        for column, pairs in zip(columns, read_movement(result.rows, len(columns)), strict=True):
            movement[(table_id, column)] = classify(pairs)
    dynamics: dict[str, dict[str, dict[str, ValueDynamics]]] = {}
    for table_id, found, sql, bound in coded:
        read, result = budget.run(tables[table_id], [c.name for c in found], sql, bound)
        reads.append(read.model_copy(update={"kind": "dynamics"}))
        if result is not None:
            dynamics[table_id] = read_dynamics(result.rows, found)
    found = semantics_of(snapshot, movement)
    # A table its query did not read is not measured, rather than measured unknown: a
    # re-analysis keeps what the version before measured of it (merge.replace_source).
    unread = {r.table for r in reads if r.outcome != "measured"}
    metrics = [
        m.model_copy(update={"time_semantics": found[m.id]})
        if m.id in found and not (m.table in unread and found[m.id] == "unknown")
        else m
        for m in snapshot.metrics
    ]
    return snapshot.model_copy(
        update={
            "metrics": metrics,
            "tables": [_with_dynamics(t, dynamics) for t in snapshot.tables],
        }
    ), reads


def _with_dynamics(
    table: TableKnowledge, dynamics: Mapping[str, Mapping[str, Mapping[str, ValueDynamics]]]
) -> TableKnowledge:
    """The table with its codes' values' dynamics as measured; a table not read keeps
    what it held, and the merge what the version before measured (merge._carried)."""
    measured = dynamics.get(table.id)
    if not measured:
        return table
    return table.model_copy(
        update={
            "columns": [
                c.model_copy(update={"value_dynamics": dict(measured[c.name])})
                if c.name in measured
                else c
                for c in table.columns
            ]
        }
    )


class _Budget:
    """What the semantics reads of an analysis may scan, read down as each is run: one
    query run within what is left, its bound probed first when past it (measure_semantics
    says how)."""

    def __init__(
        self,
        budget_bytes: int,
        query_within: Callable[[int], Callable[[str], QueryResult]],
        snapshot: KnowledgeSnapshot,
    ) -> None:
        self.left = budget_bytes
        self.query_within = query_within
        self.snapshot = snapshot

    def run(
        self, table: TableKnowledge, columns: list[str], sql: str, bound: int | None
    ) -> tuple[MovementRead, QueryResult | None]:
        read = MovementRead(
            table=table.id,
            columns=len(columns),
            bound_bytes=bound,
            estimate=read_estimate(self.snapshot, sql),
            outcome="measured",
        )
        if (note := bound_note(bound, self.left)) is not None:
            read = read.model_copy(update={"bound_note": f"semantics.{note}"})
        over = read.model_copy(update={"outcome": "semantics.over_budget"})
        if self.left <= 0:
            return over, None
        if bound is not None and bound > self.left:
            # The bound is of widths before compression: what one partition takes, read.
            probe = probe_query(table, columns)
            cap = min(bound, self.left) // (PAIRS + 1)
            if probe is None or cap <= 0:
                return over, None
            try:
                probed = self.query_within(cap)(probe).scanned_bytes
            except ScanStopped as error:
                self.left -= error.scanned_bytes
                return over.model_copy(update={"probe_bytes": error.scanned_bytes}), None
            except QueryFailed as error:
                self.left -= error.scanned_bytes
                failed_probe = failed(read, error)
                return failed_probe.model_copy(
                    update={"probe_bytes": error.scanned_bytes or None}
                ), None
            self.left -= probed
            read = read.model_copy(update={"probe_bytes": probed})
            # Run on a probe only with half of what is left to spare: one partition's scan
            # read the full query short by more than half (20.7 GB stopped at its cap on a
            # table whose probe said it fit), and what it spent is gone.
            if 2 * (PAIRS + 1) * probed > self.left:
                return read.model_copy(update={"outcome": "semantics.over_budget"}), None
        try:
            result = self.query_within(self.left)(sql)
        except QueryFailed as error:
            stopped = error.scanned_bytes or None
            self.left -= stopped or 0
            return failed(read, error).model_copy(update={"scanned_bytes": stopped}), None
        self.left -= result.scanned_bytes
        return read.model_copy(update={"scanned_bytes": result.scanned_bytes}), result


# How each semantics is said beside a metric in the catalogs the models read.
COUNTS = {
    "event": "events in the period",
    "state": "a state held as of a day",
    "cumulative": "total to date",
}
# A daily snapshot's metric whose semantics was not measured: said as such, never guessed.
UNMEASURED_SNAPSHOT = "a daily snapshot's figure; how it counts in time is not measured"


# The rules the paths that write their own query are sent about time are prompts
# (core/prompts/query/semantics/): how a namesake is read (reading: the QuerySpec path
# picks it in code, by the question's sense of time); a mean per bucket (per-bucket: D9 by
# over.inner, Q1, what the plan answers, said to the paths after it); a
# period the data does not wholly hold yet (covered: over what it holds, said; the answer
# then says how far).


def _norm(name: str) -> str:
    return " ".join(name.split()).casefold()


def _heads(m: MetricKnowledge) -> set[str]:
    """What a metric is called: its label, and the alias its label ends with in
    parentheses ("결제자당 평균 결제 금액(ARPPU)" -> "arppu"). Only an abbreviation (Latin
    letters and digits) is an alias: words in parentheses qualify the figure ("평균 출발
    지연(건당)", "편수(15분 초과)") and name it no more than "평균" does, so a question saying
    "건당" names neither of two such figures apart."""
    found = {_norm(m.label)}
    if m.label.rstrip().endswith(")") and "(" in m.label:
        alias = m.label.rstrip()[m.label.rstrip().rindex("(") + 1 : -1].strip()
        if alias and "(" not in alias and _ABBREVIATION.fullmatch(alias):
            found.add(_norm(alias))
    return found


_ABBREVIATION = re.compile(r"[A-Za-z][A-Za-z0-9 ._/&-]*")


def namesakes(a: MetricKnowledge, b: MetricKnowledge) -> bool:
    """Whether two metrics may be read for one word (exact, so a reviewer sees why): a
    name of one (its label or label's alias) is the other's label, alias or synonym."""
    names_b = _heads(b) | {_norm(x) for x in b.synonyms}
    names_a = _heads(a) | {_norm(x) for x in a.synonyms}
    return bool(_heads(a) & names_b or _heads(b) & names_a)


def effective_semantics(snapshot: KnowledgeSnapshot, m: MetricKnowledge) -> str | None:
    """What a metric counts in time, from measured fields only: its measured semantics,
    else an event table's events (as semantics_of reads it). A ratio's is its own: its
    denominator's alone does not say what its numerator counts. None: not measured."""
    if m.time_semantics in COUNTS:
        return m.time_semantics
    tables = {t.id: t for t in snapshot.tables}
    table = tables.get(m.table)
    if table is not None and table.role == "event":
        return "event"
    return None


def catalog_counts(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """For each valid metric with a namesake (namesakes) that counts another thing in
    time, what it counts, said beside it in the catalogs the models read (the reading rule): its
    effective semantics, or for a daily snapshot's metric not measured, that it is one
    and was not measured. Namesakes that count alike, or of no table role to tell
    them by, are said nothing."""
    valid = [m for m in snapshot.metrics if m.status == "valid"]
    roles = {t.id: t.role for t in snapshot.tables}

    def said(m: MetricKnowledge) -> str | None:
        found = effective_semantics(snapshot, m)
        if found is not None:
            return COUNTS[found]
        return UNMEASURED_SNAPSHOT if roles.get(m.table) == "snapshot" else None

    words = {m.id: said(m) for m in valid}
    # Index the same exact namesake relation once. A pair needs a label/alias on
    # at least one side: two metrics sharing only a synonym are not namesakes.
    # Index count meanings, not metric pairs, so large catalogs stay linear in
    # their names and retain the same result even when a label has many metrics.
    by_head: dict[str, set[str]] = defaultdict(set)
    by_name: dict[str, set[str]] = defaultdict(set)
    named = []
    for metric in valid:
        word = words[metric.id]
        if word is None:
            continue
        heads = _heads(metric)
        names = heads | {_norm(synonym) for synonym in metric.synonyms}
        named.append((metric.id, word, heads, names))
        for head in heads:
            by_head[head].add(word)
        for name in names:
            by_name[name].add(word)
    return {
        id: word
        for id, word, heads, names in named
        if any(other != word for head in heads for other in by_name[head])
        or any(other != word for name in names for other in by_head[name])
    }


def namesake_counts(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """For each valid metric whose label another valid metric of another measured
    semantics shares, what it counts (COUNTS): the labels a person is asked to tell
    apart (propose_labels). The catalogs say more (catalog_counts)."""
    valid = [m for m in snapshot.metrics if m.status == "valid"]
    by_label: dict[str, set[str]] = {}
    for m in valid:
        if m.time_semantics in COUNTS:
            by_label.setdefault(m.label, set()).add(m.time_semantics)
    return {
        m.id: COUNTS[m.time_semantics]
        for m in valid
        if m.time_semantics in COUNTS and len(by_label.get(m.label, ())) > 1
    }


# What a label proposed beside a namesake of another semantics adds, in the label's own
# language: what it counts, said.
LABELLED = {
    "state": {"ko": "그날 기준", "en": "as of the day", "ja": "当日時点"},
    "cumulative": {"ko": "누적", "en": "to date", "ja": "累計"},
}


def label_language(label: str) -> str | None:
    """The language a label is written in, from its script: Hangul ko, kana ja, ASCII
    letters alone en; ideographs alone (ja or zh) or other letters: not known."""
    if any("\uac00" <= ch <= "\ud7a3" or "\u3131" <= ch <= "\u318e" for ch in label):
        return "ko"
    if any("\u3040" <= ch <= "\u30ff" for ch in label):
        return "ja"
    letters = [ch for ch in label if ch.isalpha()]
    return "en" if letters and all(ch.isascii() for ch in letters) else None


def propose_labels(snapshot: KnowledgeSnapshot, run: str) -> KnowledgeSnapshot:
    """For each label several metrics of other measured semantics share, a distinct label
    proposed for those that are not events (the reading a question saying none takes),
    in the label's own language: "활성 유저 수 (누적)", "active users (to date)". A person
    accepts or declines it as any proposal; one declined is not proposed again, and a
    metric with a proposal waiting keeps it. A label whose language is not known is
    proposed nothing: its catalog note says what it counts."""
    from core.knowledge.edit import computation

    counts = namesake_counts(snapshot)
    metrics = []
    for m in snapshot.metrics:
        language = label_language(m.label)
        suffix = LABELLED.get(m.time_semantics or "", {}).get(language or "")
        declined = computation(m) in m.declined
        if m.id in counts and suffix and m.proposed is None and not declined:
            m = m.model_copy(
                update={
                    "proposed": m.model_copy(update={"label": f"{m.label} ({suffix})"}),
                    "proposed_by": run,
                }
            )
        metrics.append(m)
    return snapshot.model_copy(update={"metrics": metrics})


# How every path reads a condition on a code's value held on day after day (dynamics.py):
# which of its two readings a question asks is in its words, said each time. A prompt:
# core/prompts/query/semantics/sticky.md.


def shows_dynamics(snapshot: KnowledgeSnapshot) -> bool:
    """Whether any column of the knowledge shows `dynamics` (dynamics_shown): the paths
    send their lifecycle rule (query/semantics/sticky) only then. A rule about what no
    column shows is one more thing for the model to read wrongly (on knowledge with no
    dynamics measured, lifecycle questions asked a reading of a column that has none)."""
    return any(dynamics_shown(c) for t in snapshot.tables for c in t.columns)


# How many columns a value of a code is shown by at most, of those its rows always leave empty
# and of those they never do: enough to tell it from the others.
FILLS_SHOWN = 6


def fills_shown(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    column: ColumnKnowledge,
    named: Callable[[str], str] = str,
) -> dict[str, dict[str, dict[str, list[str]]]]:
    """What the rows of each value of a code leave empty and never do, as the catalogs show it
    (ColumnKnowledge.value_fills), each column as `named` there: of a code some value of which
    nothing explains, where it is what there is to tell them apart by. A code whose every value
    is explained shows none, nor does a thing's number, a moment or an amount. A column that is
    no part of what a question may read of the table (its role other) is not said."""
    if not column.value_fills or column.role not in {"code", "dimension", "attribute"}:
        return {}
    domain = next((d for d in snapshot.code_domains if d.id == column.code_domain), None)
    explained = {*column.value_labels, *(domain.values if domain else {})}
    if explained.issuperset(column.value_fills):
        return {}
    unread = {c.name for c in table.columns if c.role == "other"}
    said: dict[str, dict[str, list[str]]] = {}
    for value, fill in column.value_fills.items():
        if (seen := fill.of(lambda name: name not in unread)) is None:
            continue
        said[value] = {
            how: [named(name) for name in names[:FILLS_SHOWN]]
            for how, names in (
                ("never_empty", seen.never_empty),
                ("always_empty", seen.always_empty),
            )
            if names
        }
    return {"in_rows_of_each_value": said} if said else {}


def dynamics_shown(column: ColumnKnowledge) -> dict[str, str]:
    """A lifecycle column's values' dynamics as the catalogs show them: sticky and
    transition only (mixed or unknown say nothing a question can be read by); an
    attribute's (a country, all sticky) none."""
    from core.knowledge.dynamics import lifecycle

    if not lifecycle(column):
        return {}
    return {
        v: d.kind for v, d in column.value_dynamics.items() if d.kind in ("sticky", "transition")
    }
