"""What the knowledge says a spec's names are: metrics, the tables they are read on,
the joins between tables, time columns, labels, and how another table's rows belong to
the counted rows' subject."""

import re
from datetime import date
from typing import NamedTuple

from pydantic import BaseModel
from sqlglot import exp

from knoria_core.knowledge.labels import table_labels
from knoria_core.knowledge.model import (
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.knowledge.sql import (
    NEGATIVE,
    DenominatorMissing,
    condition,
    denominator_of,
    rule_only,
)
from knoria_core.query.compiler.result import AmbiguousPath, CompileError
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Condition, Measure, Period, QuerySpec
from knoria_core.sqltree import column as col

# A label longer than this is a description written as a label: the table's name reads better.
_SHORT_LABEL = 24


# The fields of a spec that name a table (database.table), by the model that holds them;
# `table` is one wherever it is a field.
_TABLE_FIELDS = {
    "RowsIn": ("subject",),
    "DatePoint": ("per",),
    "Window": ("per",),
    "During": ("per",),
}


def refuse_unknown_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> None:
    """Every table the spec names is one the knowledge holds (an inner query's rows are
    `over`): a name it does not hold is refused, not looked up and missed."""
    known = {t.id for t in snapshot.tables} | ({"over"} if spec.over is not None else set())

    def walk(value: object) -> None:
        if isinstance(value, BaseModel):
            names = ("table", *_TABLE_FIELDS.get(type(value).__name__, ()))
            for name in type(value).model_fields:
                inner = getattr(value, name)
                if name in names and isinstance(inner, str) and inner and inner not in known:
                    raise CompileError(
                        f"없는 테이블 {inner}입니다. 카탈로그의 테이블(database.table)만 씁니다."
                    )
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    # What the spec says about its words (the terms it used, assumed or asks about) names
    # no table it reads.
    walk(spec.model_copy(update={"used_terms": [], "assumed_terms": [], "clarify": None}))


def metric_of(snapshot: KnowledgeSnapshot, measure: Measure) -> MetricKnowledge | None:
    return None if measure.metric is None else metric_by_id(snapshot, measure.metric)


def metric_by_id(snapshot: KnowledgeSnapshot, metric_id: str) -> MetricKnowledge:
    for metric in snapshot.metrics:
        if metric.id == metric_id:
            if metric.status != "valid":
                raise CompileError(
                    f"지표 {metric.label}은(는) 검증되지 않았습니다: {metric.problems}"
                )
            if (only := rule_only(snapshot, metric)) is not None:
                raise CompileError(f"[{only.code}] {only}")
            return metric
    raise CompileError(f"없는 지표 {metric_id}")


def denominator_metric(
    snapshot: KnowledgeSnapshot, measure: Measure, metric: MetricKnowledge | None
) -> MetricKnowledge | None:
    """The metric a measure is divided by (denominator): one the question names must be
    a metric; the metric's own, which the knowledge does not hold, is refused by its code
    (metric.denominator_missing), not as a metric the question named wrongly."""
    below = denominator(measure, metric)
    if below is None:
        return None
    if not measure.divide_by and metric is not None:
        try:
            denominator_of(snapshot, metric)
        except DenominatorMissing as error:
            raise CompileError(f"[{error.code}] {error}") from error
    return metric_by_id(snapshot, below)


def denominator(measure: Measure, metric: MetricKnowledge | None) -> str | None:
    """The metric a measure is divided by: asked for in the question, or part of the metric
    itself (ARPPU is revenue over paying users)."""
    return measure.divide_by or (metric.divide_by if metric else None)


def _columns(snapshot: KnowledgeSnapshot, table_id: str) -> list:
    found = next((t for t in snapshot.tables if t.id == table_id), None)
    return found.columns if found else []


def measure_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The tables the measures are computed on, a ratio's denominator included, in order."""
    tables: list[str] = []
    for measure in spec.measures:
        if measure.derive is not None:
            continue  # made from the others after they are aggregated
        metric = metric_of(snapshot, measure)
        table = metric.table if metric else measure.table
        if not table:
            # Which table to write, where one is plain: those of the spec's breakdown that
            # hold the measure's column.
            found = sorted(
                {
                    d.table
                    for d in spec.dimensions
                    if d.table
                    and d.table != "over"
                    and measure.column
                    and any(c.name == measure.column for c in _columns(snapshot, d.table))
                }
            )
            hint = (
                f" column {measure.column}이(가) 있는 테이블: {', '.join(found)}." if found else ""
            )
            raise CompileError(
                f"{measure.label}: 측정값에 지표(metric)도 테이블(table)도 없습니다. 등록된 "
                f"지표면 metric에, 집계할 컬럼이면 그 테이블을 table에 적으세요.{hint}"
            )
        tables.append(table)
        below = denominator(measure, metric)
        if below:
            if metric is None:
                raise CompileError("비율은 등록된 지표끼리만 계산합니다.")
            below_metric = denominator_metric(snapshot, measure, metric)
            if below_metric is not None:  # denominator() named one: metric_by_id raised if not
                tables.append(below_metric.table)
    return list(dict.fromkeys(tables))


def named_period(snapshot: KnowledgeSnapshot, spec: QuerySpec, counted: list[str]) -> None:
    """The date a question's period is named on: a date of the rows it counts. A period on
    a parent's date, or on the date of rows elsewhere only a rows_in reads, would leave
    the counted rows' own time unbounded, and every reading of the period (the partitions
    read, the period before, a snapshot's last day) is of their own: another table's date
    is a condition, read through the join or inside the rows_in. A metric counted by a
    date of its own is counted by it: a period named on another date of its table is
    refused, not left unused."""
    named = spec.period.column if spec.period else None
    if named is None:
        return
    for measure in spec.measures:
        metric = metric_of(snapshot, measure)
        below = denominator(measure, metric)
        for own in [metric, metric_by_id(snapshot, below) if below else None]:
            if own is None or own.table != named.table or not own.time_column:
                continue
            if own.time_column != named.column:
                its, asked = (
                    column_label(snapshot, own.table, c) for c in (own.time_column, named.column)
                )
                raise CompileError(
                    f"{measure.label}: 지표 {own.label}은(는) 제 날짜 {its}(으)로 기간을 세어, "
                    f"기간을 건 {asked}은(는) 쓰이지 않습니다. {its}(으)로 세려면 period.column을 "
                    f"비우고, {asked}(으)로 거르려면 조건(filters)에 {asked} between을 적으세요"
                    f"(기간이 있으면 {its}의 기간도 함께 걸립니다)."
                )
    if named.table not in counted:
        raise CompileError(
            f"기간을 거는 날짜 {column_label(snapshot, named.table, named.column)}은(는) 세는 "
            f"행({', '.join(table_label(snapshot, t) for t in counted)})의 날짜가 아닙니다. 그 "
            "날짜로 거르려면 period.column 대신 조건(filters)에, 다른 테이블에 행이 "
            "있는지(rows_in)의 날짜면 그 rows_in의 filters에 between으로 적으세요."
        )
    has_column(snapshot, named.table, named.column)
    table = snapshot.table(named.table)
    if named.column not in _dates(table) + table.temporal_partition_keys:
        raise CompileError(
            f"기간을 거는 컬럼 {column_label(snapshot, table.id, named.column)}은(는) 날짜가 "
            "아닙니다. 날짜 컬럼("
            + ", ".join(_dates(table) + table.temporal_partition_keys)
            + ") 중에서 period.column에 적어 주세요."
        )


# Chains of joins looked at, at most, to choose one: beyond them the knowledge is too
# tangled to choose by measurement.
_MOST_CHAINS = 64


def join_path(snapshot: KnowledgeSnapshot, start: str, goal: str) -> list[JoinKnowledge]:
    """The chain of N:1 joins from `start` to `goal` a figure follows: the shortest, and
    among the shortest the one whose weakest join was measured strongest (the share of
    child rows that found their parent). Never the one that happens to sort first: two
    chains standing equal are not chosen between, and the refusal names them.
    """
    if start == goal:
        return []
    outgoing: dict[str, list[JoinKnowledge]] = {}
    for join in snapshot.joins:
        outgoing.setdefault(join.child_table, []).append(join)
    # Breadth first, keeping every join that reaches a table at its shortest distance.
    distance = {start: 0}
    arriving: dict[str, list[JoinKnowledge]] = {}
    frontier = [start]
    while frontier and goal not in distance:
        reached: list[str] = []
        for table in frontier:
            for join in outgoing.get(table, []):
                parent = join.parent_table
                if parent not in distance:
                    distance[parent] = distance[table] + 1
                    reached.append(parent)
                if distance[parent] == distance[table] + 1:
                    arriving.setdefault(parent, []).append(join)
        frontier = reached
    if goal not in distance:
        raise CompileError(f"{start}에서 {goal}(으)로 이어지는 확인된 조인이 없습니다.")

    def chains(table: str) -> list[list[JoinKnowledge]]:
        if table == start:
            return [[]]
        found = []
        for join in arriving.get(table, []):
            for chain in chains(join.child_table):
                found.append([*chain, join])
                if len(found) > _MOST_CHAINS:
                    return found
        return found

    def strength(chain: list[JoinKnowledge]) -> float:
        return min((j.coverage or 0.0) for j in chain)

    ranked = sorted(chains(goal), key=strength, reverse=True)
    best = [c for c in ranked if strength(c) == strength(ranked[0])]
    if len(best) > 1:
        said = ", ".join(
            " → ".join(
                [start, *(f"{j.parent_table}({'+'.join(c for c, _ in j.pairs)})" for j in c)]
            )
            for c in best[:4]
        )
        through = sorted({c[0].parent_table for c in best if len(c) > 1})
        choose = (
            f" 어느 쪽인지 {', '.join(through)}의 컬럼으로 나누거나 조건을 걸어 정해 주세요."
            if through
            else " 지식에서 맞지 않는 조인을 빼 주세요."
        )
        raise AmbiguousPath(
            f"{start}에서 {goal}(으)로 가는 조인 경로가 여럿이고 측정으로 가려지지 "
            f"않습니다: {said}.{choose}"
        )
    return best[0]


def reaches(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    """Whether a chain of joins leads there; one reached two ways alike is not guessed
    at, and says so (AmbiguousPath)."""
    try:
        join_path(snapshot, start, goal)
    except AmbiguousPath:
        raise
    except CompileError:
        return False
    return True


def period_column(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    metric: MetricKnowledge | None,
    spec: QuerySpec,
) -> str | None:
    """The date a figure of `table` is counted by in the question's period: its metric's
    own, else the one the question named, else the date the rows are broken down by,
    else the table's one date; a snapshot's rows are the day it was taken (its dated
    partition). A table of several dates and none of these: asked which, not guessed."""
    if metric and metric.time_column:
        return metric.time_column
    grained = list(
        dict.fromkeys(d.column for d in spec.dimensions if d.time_grain and d.table == table.id)
    )
    named = spec.period.column if spec.period else None
    if len(grained) > 1 and spec.period and not (named and named.table == table.id):
        # Buckets of two of its dates and no date of its own: which one the period is on
        # is not guessed from the order of the breakdown.
        raise CompileError(
            f"{table_label(snapshot, table.id)}을(를) 두 날짜로 나누어 기간을 어느 날짜로 "
            "셀지 정해 주세요("
            + ", ".join(f"{labelled(snapshot, table.id, c)}={c}" for c in grained)
            + "): period.column에 적습니다."
        )
    return date_of(snapshot, table, spec.period, grained[0] if grained else None)


def date_of(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    period: Period | None,
    grained: str | None = None,
) -> str | None:
    """The date the rows of `table` are in a period by: the one the question named, the
    date they are broken down by, the day a snapshot was taken, the table's one date."""
    named = period.column if period else None
    if named and named.table == table.id:
        has_column(snapshot, table.id, named.column)
        return named.column
    if grained:
        return grained
    if table.role == "snapshot" and table.temporal_partition_keys:
        return table.temporal_partition_keys[0]
    dates = _dates(table)
    if len(dates) == 1:
        return dates[0]
    if not dates:
        return (table.temporal_partition_keys or [None])[0]
    raise CompileError(
        f"{table_label(snapshot, table.id)}에는 날짜가 여럿이라 기간을 어느 날짜로 셀지 "
        "정해 주세요("
        + ", ".join(f"{labelled(snapshot, table.id, c)}={c}" for c in dates)
        + "): period.column에 적습니다."
    )


def _dates(table: TableKnowledge) -> list[str]:
    """A table's own dates, its dated partition apart."""
    return [
        c.name
        for c in table.columns
        if c.role == "time" and not c.partition_key and c.name not in table.temporal_partition_keys
    ]


def several_dates(table: TableKnowledge) -> bool:
    return len(_dates(table)) > 1


def own_trend_date(
    table: TableKnowledge, metric: MetricKnowledge | None, spec: QuerySpec
) -> str | None:
    """The date of `table` a figure is read along when the question's trend is over
    another of the table's dates: its metric's own (a shipment in the month it shipped,
    not the month it was ordered), whether the trend's date is the dated partition or
    not. None when the trend is the figure's date, or is not over one date of the table."""
    along = {
        d.column for d in spec.dimensions if d.time_grain and not d.rows_in and d.table == table.id
    }
    own = metric.time_column if metric else None
    dates = {*_dates(table), *table.temporal_partition_keys}
    if len(along) == 1 and own in dates and own not in along and along <= dates:
        return own
    return None


def _partition_day(value: str) -> date | None:
    """A dated partition's value as its day, written 2026-07-01 or 20260701."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    if re.fullmatch(r"\d{8}", value):
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    return None


def earliest_day(table: TableKnowledge) -> date | None:
    """The oldest day the table holds: its dated partition's first, or its time column's
    oldest (measured with its newest), when known."""
    for key in table.temporal_partition_keys:
        found = _partition_day(table.earliest_partition.get(key, ""))
        if found is not None:
            return found
    if table.earliest_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", table.earliest_date[:10]):
        return date.fromisoformat(table.earliest_date[:10])
    return None


def newest_day(table: TableKnowledge) -> date | None:
    """The newest day the table holds: its dated partition's, or its time column's."""
    for key in table.temporal_partition_keys:
        found = _partition_day(table.latest_partition.get(key, ""))
        if found is not None:
            return found
    if table.newest_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", table.newest_date[:10]):
        return date.fromisoformat(table.newest_date[:10])
    return None


def table_label(snapshot: KnowledgeSnapshot, table_id: str) -> str:
    """A table's short label, told apart from another's of the same label by its name
    (labels.table_labels); a long one is its name."""
    table = snapshot.table(table_id)
    label = table_labels(snapshot)[table_id] if table.label else ""
    return label if label and len(label) <= _SHORT_LABEL else table.name


def labelled(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    """A column's label, else its name."""
    found = next((c for c in snapshot.table(table_id).columns if c.name == column), None)
    return found.label if found and found.label else column


def column_label(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    """`table.column`, each as labelled."""
    return f"{table_label(snapshot, table_id)}.{labelled(snapshot, table_id, column)}"


def has_column(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> None:
    if not any(c.name == column for c in snapshot.table(table_id).columns):
        raise CompileError(f"{table_id}에 없는 컬럼 {column}")


def own_conditions(
    snapshot: KnowledgeSnapshot,
    table_id: str,
    conditions: list[Condition],
    alias: str | None,
) -> list[exp.Expression]:
    """Conditions on the rows of another table, each on that table's own columns."""
    table = snapshot.table(table_id)
    found = []
    for c in conditions:
        if c.table != table_id:
            raise CompileError(
                f"{table_label(snapshot, table_id)}의 조건은 그 테이블의 컬럼이어야 합니다."
            )
        found.append(condition(table, c.column, c.op, c.value, ref=col(alias, c.column)))
    return found


def tie_hint(snapshot: KnowledgeSnapshot, other_id: str) -> str:
    """The tables of the same source the other table is tied to (by a join, or by values
    measured to be the same subject's), for the question to be read again from one."""
    other = snapshot.table(other_id)
    ties = []
    for table in snapshot.tables:
        if table.id == other_id or table.source_id != other.source_id:
            continue
        same = sorted(mine for mine, _ in _same_subject(snapshot, table.id, other_id))
        joined = any(
            {j.child_table, j.parent_table} == {table.id, other_id} for j in snapshot.joins
        )
        if same or joined:
            ties.append(f"{table.id}({', '.join(same) or '조인'})")
    return f" 이을 수 있는 테이블: {', '.join(ties[:6])}." if ties else ""


def _identifiers(table: TableKnowledge) -> set[str]:
    return {c.name for c in table.columns if c.role == "identifier" and not c.partition_key}


def _same_subject(snapshot: KnowledgeSnapshot, base_id: str, other_id: str) -> set[tuple[str, str]]:
    """(base column, other column) pairs measured to hold the same subject: both joining
    one parent key, or holding the same values with no join between them. A table's rows
    elsewhere in itself (the same players a month later) hold it in the same column."""
    if base_id == other_id:
        return {(c, c) for c in _identifiers(snapshot.table(base_id))}

    def keys(table_id: str) -> dict[tuple[str, str], str]:
        return {
            (j.parent_table, j.pairs[0][1]): j.pairs[0][0]
            for j in snapshot.joins
            if j.child_table == table_id and len(j.pairs) == 1 and not j.parent_conditions
        }

    mine, theirs = keys(base_id), keys(other_id)
    found = {(mine[k], theirs[k]) for k in mine.keys() & theirs.keys()}
    for d in snapshot.shared_domains:
        if (d.table, d.other_table) == (base_id, other_id):
            found.add((d.column, d.other_column))
        elif (d.table, d.other_table) == (other_id, base_id):
            found.add((d.other_column, d.column))
    return found


class Tie(NamedTuple):
    """How rows of another table belong to the counted rows' subject: the other table's
    column equals `table`.`column` of the counted rows, their own column wherever they
    hold one (a row whose parent is missing keeps its key); `entity`: the subject, as
    it is named to the reader."""

    other: str
    table: str
    column: str
    entity: str


def tie(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    other_id: str,
    subject: str | None,
    counted: set[str],
    purpose: str,
) -> Tie | None:
    """How rows of another table belong to the counted rows' subject: (the other
    table's column, the subject table, its column). None when nothing ties them.

    The subject is the one asked for, else the one the counted columns name (a count of
    distinct players: the player), else the nearest. Two left equally near (a player and
    a game both tie the two tables) are not chosen between: it says so. Only what was
    measured ties two tables: a join, or values found to be the same subject's.
    """
    base = snapshot.table(base_id)
    same = _same_subject(snapshot, base_id, other_id)
    # The counted rows' own subject, held by the other table too (a player's id in both):
    # tied on it directly, whatever else the two join through.
    direct = sorted((mine, theirs) for mine, theirs in same if mine in counted)
    if not subject and len(direct) == 1:
        [(column, theirs)] = direct
        # Named, when the knowledge knows its entity, as that entity (the players).
        entity = next(
            (
                (j.parent_table, dict(j.pairs)[column])
                for j in snapshot.joins
                if j.child_table == base_id and len(j.pairs) == 1 and column in dict(j.pairs)
            ),
            (base_id, column),
        )
        return Tie(theirs, base_id, column, entity[0])
    named = {
        join.parent_table
        for join in snapshot.joins
        if join.child_table == base_id and any(c in counted for c, _ in join.pairs)
    }
    if set(base.key_columns) & counted:
        named.add(base_id)
    candidates = []
    for join in snapshot.joins:
        if join.child_table != other_id or len(join.pairs) != 1 or join.parent_conditions:
            continue
        if subject and join.parent_table != subject:
            continue
        child, parent = join.pairs[0]
        if join.parent_table == base_id:
            candidates.append((0, child, join.parent_table, parent))
            continue
        try:
            path = join_path(snapshot, base_id, join.parent_table)
        except CompileError:
            continue
        candidates.append((len(path), child, join.parent_table, parent))
    if not subject and named:
        candidates = [c for c in candidates if c[2] in named] or candidates
    if not candidates:
        # No join from the other table: values measured to be the same subject's.
        keyed = {c for j in snapshot.joins if j.child_table == base_id for c, _ in j.pairs}
        pairs = sorted(same)
        preferred = (
            [p for p in pairs if p[0] in counted] or [p for p in pairs if p[0] in keyed] or pairs
        )
        if subject or not preferred:
            return None
        if len(preferred) > 1:
            raise CompileError(
                f"{table_label(snapshot, other_id)}와(과) 이을 식별자가 여럿입니다("
                + ", ".join(mine for mine, _ in preferred)
                + "). 세는 컬럼이나 나누는 기준으로 어느 대상인지 정해 주세요."
            )
        [(mine, theirs)] = preferred
        return Tie(theirs, base_id, mine, base_id)
    nearest = min(c[0] for c in candidates)
    entities = sorted({c[2] for c in candidates if c[0] == nearest})
    if len(entities) > 1:
        raise CompileError(
            f"{table_label(snapshot, other_id)}의 {purpose} 대상이 여럿입니다("
            + ", ".join(table_label(snapshot, e) for e in entities)
            + "). 어느 대상 기준인지 정해 주세요."
        )
    _, child, parent_table, parent = min(c for c in candidates if c[0] == nearest)
    if parent_table == base_id:
        return Tie(child, base_id, parent, base_id)
    # One join from the counted rows to the subject: its key is their own column.
    own = next(
        (
            j.pairs[0][0]
            for j in snapshot.joins
            if j.child_table == base_id
            and j.parent_table == parent_table
            and len(j.pairs) == 1
            and j.pairs[0][1] == parent
            and not j.parent_conditions
        ),
        None,
    )
    if own is not None:
        return Tie(child, base_id, own, parent_table)
    return Tie(child, parent_table, parent, parent_table)


def tie_or_refuse(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    other_id: str,
    subject: str | None,
    counted: set[str],
    purpose: str,
) -> Tie:
    found = tie(snapshot, base_id, other_id, subject, counted, purpose)
    if found is None:
        raise CompileError(
            f"{table_label(snapshot, other_id)}의 행을 세는 대상과 이을 키가 없습니다."
            + unconfirmed_hint(snapshot, base_id, other_id)
            + tie_hint(snapshot, other_id)
        )
    return found


def unconfirmed_hint(snapshot: KnowledgeSnapshot, base_id: str, other_id: str) -> str:
    """The pairs of shared values between the two tables the analysis left unconfirmed,
    by their code: why they tie nothing until the steward confirms one."""
    held = sorted(
        {
            p.reason
            for p in snapshot.unconfirmed_pairs
            if {p.table, p.other_table} == {base_id, other_id}
        }
    )
    if not held:
        return ""
    return (
        " 두 테이블의 같은 값은 각자의 행 번호일 수 있어 같은 대상으로 보지 않았습니다"
        f" ({', '.join(held)}). 같은 대상이면 지식에서 확인해 주세요."
    )


def name_lookup(
    snapshot: KnowledgeSnapshot, table_id: str, column: str, grouped: set[str]
) -> tuple[JoinKnowledge, str] | None:
    """(the join, the parent's name column) when `column` joins a reference table's key
    whose names the analysis measured.

    A name through a composite key (a server within a game) is the name of the whole key:
    beside the code alone it would split one code into as many groups as it has names.
    It is shown only when the rows are grouped by every other part too (`grouped`: the
    table's columns the rows are grouped by).
    """
    for join in snapshot.joins:
        if join.child_table != table_id or join.parent_conditions:
            continue
        keys = dict(join.pairs)
        if column not in keys or not set(keys) - {column} <= grouped:
            continue
        parent = snapshot.table(join.parent_table)
        if parent.role not in {"dictionary", "dimension"}:
            continue
        name = parent.names.get(keys[column])
        if name:
            return join, name
    return None


def own_name(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str | None:
    """The name column of what `column` identifies, when it is the table's own key (a
    guild's id and its name on the same row)."""
    table = snapshot.table(table_id)
    keyed = column in table.key_columns or any(
        j.parent_table == table_id and column in dict(j.pairs).values() for j in snapshot.joins
    )
    return table.names.get(column) if keyed else None


def may_be_empty(table: TableKnowledge, column: str) -> bool:
    """Whether rows may hold no value in `column`: any but a dated partition's or a
    verified key's."""
    found = next((c for c in table.columns if c.name == column), None)
    if found is None or found.partition_key or column in table.temporal_partition_keys:
        return False
    return not (table.key_verified and column in table.key_columns)


def kept_without_value(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """What each "is not" condition of the question keeps: the rows with no value in its
    column, which are not the value either."""
    found: list[Condition] = []

    def walk(value: object) -> None:
        if isinstance(value, Condition):
            found.append(value)
        elif isinstance(value, BaseModel):
            for field in type(value).model_fields:
                walk(getattr(value, field))
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    walk(spec)
    tables = {t.id: t for t in snapshot.tables}
    notes: list[Note] = []
    for c in found:
        table = tables.get(c.table)
        if c.op not in NEGATIVE or table is None or not may_be_empty(table, c.column):
            continue
        said = note(
            "filter.null_kept",
            column=column_label(snapshot, c.table, c.column),
            op=c.op,
            value=", ".join(c.value) if isinstance(c.value, list) else c.value,
        )
        if said not in notes:
            notes.append(said)
    return notes
