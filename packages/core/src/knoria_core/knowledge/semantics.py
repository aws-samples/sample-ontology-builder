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

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel
from sqlglot import exp

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from knoria_core.knowledge.sql import column_type, date_form, typed
from knoria_core.sqltree import all_of, render
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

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


def movement_query(table: TableKnowledge, columns: list[str]) -> str | None:
    """Each day against the day before, for each column: the entities compared and those
    that went down and up. One read of the table's newest days (pruned by literal
    partition values), each entity's row against its own before it (`lag`), compared only
    when that row is of the day before. None when the table cannot be followed per entity
    (no counted key beyond its partition, no newest day of a known form)."""
    days = _days(table)
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    entity = [k for k in table.key_columns if k != key]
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
    # Its newest PAIRS + 1 partitions, whole: what it reads at most. None: not profiled.
    bound_bytes: int | None
    scanned_bytes: int | None = None
    outcome: Literal["measured", "semantics.over_budget", "semantics.failed"]
    reason: str = ""


def upper_bound(table: TableKnowledge) -> int | None:
    """What a table's movement query reads at most: its newest partitions, every column."""
    return None if table.partition_bytes is None else (PAIRS + 1) * table.partition_bytes


def measure_semantics(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
) -> tuple[KnowledgeSnapshot, list[MovementRead]]:
    """Each valid metric's time semantics, measured: one movement query per snapshot table
    its metrics read (their columns together), within `budget_bytes` for them all. The
    smallest are read first, each stopped past what the budget has left
    (`query_within(bytes)`); one whose bound is more than that is not run. A table not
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
        (table_id, columns, sql)
        for table_id, columns in wanted.items()
        if (sql := movement_query(tables[table_id], columns)) is not None
    ]
    # Smallest first, a bound not known last: the budget measures as many as it can.
    queries.sort(
        key=lambda q: (upper_bound(tables[q[0]]) is None, upper_bound(tables[q[0]]) or 0, q[0])
    )
    movement: dict[tuple[str, str], str] = {}
    reads: list[MovementRead] = []
    left = budget_bytes
    for table_id, columns, sql in queries:
        bound = upper_bound(tables[table_id])
        read = MovementRead(
            table=table_id, columns=len(columns), bound_bytes=bound, outcome="measured"
        )
        if left <= 0 or (bound is not None and bound > left):
            reads.append(read.model_copy(update={"outcome": "semantics.over_budget"}))
            continue
        try:
            result = query_within(left)(sql)
        except QueryFailed as error:
            reads.append(
                read.model_copy(update={"outcome": "semantics.failed", "reason": str(error)[:300]})
            )
            continue
        left -= result.scanned_bytes
        reads.append(read.model_copy(update={"scanned_bytes": result.scanned_bytes}))
        for column, pairs in zip(columns, read_movement(result.rows, len(columns)), strict=True):
            movement[(table_id, column)] = classify(pairs)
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
    return snapshot.model_copy(update={"metrics": metrics}), reads


# How each semantics is said beside a metric in the catalogs the models read.
COUNTS = {
    "event": "events in the period",
    "state": "a state held as of a day",
    "cumulative": "total to date",
}
# A daily snapshot's metric whose semantics was not measured: said as such, never guessed.
UNMEASURED_SNAPSHOT = "a daily snapshot's figure; how it counts in time is not measured"


# How the paths that write their own query read a namesake (the QuerySpec path picks it
# in code, by the question's sense of time).
READING = """- Metrics sharing a label may count different things in time; each one's `counts`
  says which. Read the one counting events in the period, unless the question's own
  words ask a state held as of a day (보유, 잔액, 그날 기준; held, balance, as of; 保有,
  残高, 時点) or a total to date (누적, 지금까지; cumulative, to date; 累計, これまで). A
  question split by day or month (일별, 월별; daily, monthly; 日別, 月別) asks the events
  of each day or month, not a state; `reason` says which one was read."""


def _norm(name: str) -> str:
    return " ".join(name.split()).casefold()


def _heads(m: MetricKnowledge) -> set[str]:
    """What a metric is called: its label, and the alias its label ends with in
    parentheses ("결제자당 평균 결제 금액(ARPPU)" -> "arppu")."""
    found = {_norm(m.label)}
    if m.label.rstrip().endswith(")") and "(" in m.label:
        alias = m.label.rstrip()[m.label.rstrip().rindex("(") + 1 : -1]
        if alias.strip() and "(" not in alias:
            found.add(_norm(alias))
    return found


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
    time, what it counts, said beside it in the catalogs the models read (READING): its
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
    return {
        m.id: words[m.id]  # type: ignore[misc]
        for m in valid
        if words[m.id] is not None
        and any(
            o.id != m.id
            and words[o.id] is not None
            and words[o.id] != words[m.id]
            and namesakes(m, o)
            for o in valid
        )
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
    from knoria_core.knowledge.edit import computation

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
