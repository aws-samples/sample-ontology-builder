"""Compile a QuerySpec to one SQL statement, deterministically.

- The base table is the table of the measures; all measures share it.
- Dimensions and filters on other tables are reached through measured N:1 joins
  only (child -> parent), so a join never multiplies base rows. A join into one
  code group carries that group's condition.
- A period restricts the measure's time column, and the temporal partition key
  too, so the engine reads only the partitions in range. Without a period a
  snapshot table is read at its newest partition (a state, not a sum over days);
  an event table at its newest partition as well, and the answer says so.
"""

import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

import sqlglot

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import (
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.knowledge.sql import (
    AGGREGATES,
    LiteralError,
    column_type,
    condition_sql,
    exclusion_sql,
    inherited_exclusion_sql,
    inherited_exclusions,
    typed_literal,
)
from knoria_core.query.spec import (
    Between,
    Condition,
    During,
    Gap,
    Measure,
    Membership,
    Period,
    Presence,
    QuerySpec,
    Window,
)

_AGG = AGGREGATES


class CompileError(ValueError):
    """The spec cannot be compiled; the message says why, for the user."""


@dataclass
class Compiled:
    sql: str
    base_table: str
    notes: list[str] = field(default_factory=list)
    # Output column -> code domain id, so results can carry names next to codes.
    code_columns: dict[str, str] = field(default_factory=dict)
    # Output column -> name column selected beside it (as `<column>_name`).
    name_columns: dict[str, str] = field(default_factory=dict)
    # The columns' names, for a query whose rows are not the spec's breakdown and
    # measures (a funnel's steps): the answer shows them as they are.
    labels: list[str] = field(default_factory=list)


def _alias(index: int) -> str:
    return f"t{index}"


def _metric(snapshot: KnowledgeSnapshot, measure: Measure) -> MetricKnowledge | None:
    return None if measure.metric is None else _metric_by_id(snapshot, measure.metric)


def _metric_by_id(snapshot: KnowledgeSnapshot, metric_id: str) -> MetricKnowledge:
    for metric in snapshot.metrics:
        if metric.id == metric_id:
            if metric.status != "valid":
                raise CompileError(
                    f"지표 {metric.label}은(는) 검증되지 않았습니다: {metric.problems}"
                )
            return metric
    raise CompileError(f"없는 지표 {metric_id}")


def _denominator(measure: Measure, metric: MetricKnowledge | None) -> str | None:
    """The metric a measure is divided by: asked for in the question, or part of the metric
    itself (ARPPU is revenue over paying users)."""
    return measure.divide_by or (metric.divide_by if metric else None)


def measure_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The tables the measures are computed on, a ratio's denominator included, in order."""
    tables: list[str] = []
    for measure in spec.measures:
        if measure.derive is not None:
            continue  # made from the others after they are aggregated
        metric = _metric(snapshot, measure)
        table = metric.table if metric else measure.table
        if not table:
            raise CompileError("지표도 테이블도 없는 측정값")
        tables.append(table)
        denominator = _denominator(measure, metric)
        if denominator:
            if metric is None:
                raise CompileError("비율은 등록된 지표끼리만 계산합니다.")
            tables.append(_metric_by_id(snapshot, denominator).table)
    return list(dict.fromkeys(tables))


def join_path(snapshot: KnowledgeSnapshot, start: str, goal: str) -> list[JoinKnowledge]:
    """Shortest chain of N:1 joins from `start` to `goal`."""
    if start == goal:
        return []
    outgoing: dict[str, list[JoinKnowledge]] = {}
    for join in snapshot.joins:
        outgoing.setdefault(join.child_table, []).append(join)
    queue: deque[tuple[str, list[JoinKnowledge]]] = deque([(start, [])])
    seen = {start}
    while queue:
        table, path = queue.popleft()
        for join in outgoing.get(table, []):
            if join.parent_table in seen:
                continue
            if join.parent_table == goal:
                return [*path, join]
            seen.add(join.parent_table)
            queue.append((join.parent_table, [*path, join]))
    raise CompileError(f"{start}에서 {goal}(으)로 이어지는 확인된 조인이 없습니다.")


def _time_column(table: TableKnowledge, metric: MetricKnowledge | None) -> str | None:
    if metric and metric.time_column:
        return metric.time_column
    times = [c.name for c in table.columns if c.role == "time"]
    return times[0] if times else (table.temporal_partition_keys or [None])[0]


def _partition_value(example: str, day: date) -> str:
    """Render a date the way the partition key writes it (2026-07-29, 20260729, 202607)."""
    if re.fullmatch(r"\d{8}", example):
        return day.strftime("%Y%m%d")
    if re.fullmatch(r"\d{6}", example):
        return day.strftime("%Y%m")
    if re.fullmatch(r"\d{4}-\d{2}", example):
        return day.strftime("%Y-%m")
    return day.isoformat()


def _period_sql(table: TableKnowledge, alias: str, column: str, start: date, end: date) -> str:
    kind = column_type(table, column).lower()
    ref = f"{alias}.{ident(column)}"
    if kind.startswith("date"):
        return f"{ref} BETWEEN DATE '{start}' AND DATE '{end}'"
    if kind.startswith("timestamp"):
        return (
            f"{ref} >= TIMESTAMP '{start} 00:00:00' "
            f"AND {ref} < TIMESTAMP '{end} 00:00:00' + INTERVAL '1' DAY"
        )
    # Text dates and times compare as text on their date prefix.
    example = table.latest_partition.get(column, "")
    if example and not re.match(r"\d{4}-\d{2}-\d{2}", example):
        low = literal(_partition_value(example, start))
        high = literal(_partition_value(example, end))
        return f"{ref} BETWEEN {low} AND {high}"
    return f"substr({ref}, 1, 10) BETWEEN '{start}' AND '{end}'"


def _as_day(table: TableKnowledge, column: str, ref: str) -> str:
    """A date or time column as a DATE, whatever it is written as."""
    kind = column_type(table, column).lower()
    if kind.startswith("date"):
        return ref
    if kind.startswith("timestamp"):
        return f"CAST({ref} AS DATE)"
    # Written as text: a value that is no date (a "_" for none) reads as no date.
    if re.fullmatch(r"\d{8}", table.latest_partition.get(column, "")):
        return f"try(CAST(date_parse({ref}, '%Y%m%d') AS DATE))"
    return f"try(date(substr(CAST({ref} AS VARCHAR), 1, 10)))"


def _as_time(table: TableKnowledge, column: str, ref: str) -> str:
    """A date or time column as a TIMESTAMP, for differences in hours or minutes."""
    kind = column_type(table, column).lower()
    if kind.startswith("timestamp"):
        return ref
    if kind.startswith("date"):
        return f"CAST({ref} AS TIMESTAMP)"
    return f"try(CAST(CAST({ref} AS VARCHAR) AS TIMESTAMP))"


def _grain_sql(table: TableKnowledge, ref: str, column: str, grain: str) -> str:
    """The day, week, month or year a row falls in, as a DATE whatever the column is
    written as: a bucket of a TIMESTAMP and one of a DATE are then the same value, as two
    tables' figures meet on it."""
    return f"date_trunc('{grain}', {_as_day(table, column, ref)})"


_NAME_SUFFIXES = ("kr_nm", "ko_nm", "_nm", "_name", "name")


def _bins_sql(ref: str, edges: list[float]) -> str:
    """A number as the range it falls in: '< 10', '10~50', '≥ 100'."""
    edges = sorted(set(edges))
    show = [f"{e:g}" for e in edges]
    cases = [f"WHEN {ref} < {show[0]} THEN '< {show[0]}'"]
    cases += [
        f"WHEN {ref} < {show[i + 1]} THEN '{show[i]}~{show[i + 1]}'" for i in range(len(edges) - 1)
    ]
    return f"CASE WHEN {ref} IS NULL THEN NULL {' '.join(cases)} ELSE '≥ {show[-1]}' END"


def _table_label(snapshot: KnowledgeSnapshot, table_id: str) -> str:
    table = snapshot.table(table_id)
    return table.label if table.label and len(table.label) <= 24 else table.name


def _tie_hint(snapshot: KnowledgeSnapshot, other_id: str) -> str:
    """The tables of the same source the other table can be tied to (by a join, or by an
    identifier both name alike), for the question to be read again from one of them."""
    other = snapshot.table(other_id)
    mine = {c.name for c in other.columns if c.role == "identifier" and not c.partition_key}
    ties = []
    for table in snapshot.tables:
        if table.id == other_id or table.source_id != other.source_id:
            continue
        alike = sorted(
            c.name
            for c in table.columns
            if c.name in mine and c.role == "identifier" and not c.partition_key
        )
        joined = any(
            {j.child_table, j.parent_table} == {table.id, other_id} for j in snapshot.joins
        )
        if alike or joined:
            ties.append(f"{table.id}({', '.join(alike) or '조인'})")
    return f" 이을 수 있는 테이블: {', '.join(ties[:6])}." if ties else ""


def _subject_key(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    other_id: str,
    subject: str | None,
    counted: set[str],
    purpose: str,
) -> tuple[str, str, str] | None:
    """How rows of another table belong to the counted rows' subject: (the other
    table's column, the subject table, its column). None when nothing ties them.

    The subject is the one asked for, else the one the counted columns name (a count of
    distinct players: the player), else the nearest. Two left equally near (a player and
    a game both tie the two tables) are not chosen between: it says so.
    """
    base = snapshot.table(base_id)
    other = snapshot.table(other_id)

    def identifiers(table: TableKnowledge) -> set[str]:
        return {c.name for c in table.columns if c.role == "identifier" and not c.partition_key}

    # The counted rows' own subject, named alike in the other table (a player's id in both):
    # tied on it directly, whatever else the two join through.
    direct = sorted(identifiers(base) & identifiers(other) & counted)
    if not subject and len(direct) == 1:
        [column] = direct
        # Named, when the knowledge knows its entity, as that entity (the players).
        entity = next(
            (
                (j.parent_table, dict(j.pairs)[column])
                for j in snapshot.joins
                if j.child_table == base_id and len(j.pairs) == 1 and column in dict(j.pairs)
            ),
            (base_id, column),
        )
        return column, *entity
    named = {
        join.parent_table
        for join in snapshot.joins
        if join.child_table == base_id and any(c in counted for c, _ in join.pairs)
    }
    if set(snapshot.table(base_id).key_columns) & counted:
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
        # No join between them: an identifier both tables name alike (guid and guid).
        alike = sorted(identifiers(base) & identifiers(other))
        # The one the figures count, else the one the knowledge knows as an entity's key
        # (it joins the counted rows to a table of that entity).
        keyed = {c for j in snapshot.joins if j.child_table == base_id for c, _ in j.pairs}
        preferred = [c for c in alike if c in counted] or [c for c in alike if c in keyed] or alike
        if subject or not preferred:
            return None
        if len(preferred) > 1:
            raise CompileError(
                f"{_table_label(snapshot, other_id)}와(과) 이을 식별자가 여럿입니다("
                + ", ".join(preferred)
                + "). 세는 컬럼이나 나누는 기준으로 어느 대상인지 정해 주세요."
            )
        return preferred[0], base_id, preferred[0]
    nearest = min(c[0] for c in candidates)
    entities = sorted({c[2] for c in candidates if c[0] == nearest})
    if len(entities) > 1:
        raise CompileError(
            f"{_table_label(snapshot, other_id)}의 {purpose} 대상이 여럿입니다("
            + ", ".join(_table_label(snapshot, e) for e in entities)
            + "). 어느 대상 기준인지 정해 주세요."
        )
    _, child, parent_table, parent = min(c for c in candidates if c[0] == nearest)
    return child, parent_table, parent


def _membership_sql(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    membership: Membership,
    column_of: Callable[[str, str], str],
    counted: set[str],
) -> tuple[str, str]:
    """EXISTS (or NOT EXISTS) over another table, matched on the subject both refer to."""
    other = snapshot.table(membership.table)
    found = _subject_key(snapshot, base_id, other.id, membership.subject, counted, "행이 있는지 볼")
    if found is None:
        raise CompileError(
            f"{_table_label(snapshot, other.id)}의 행을 세는 대상과 이을 키가 없습니다."
            + _tie_hint(snapshot, other.id)
        )
    child, parent_table, parent = found
    alias = "e0"
    on = [f"{alias}.{ident(child)} = {column_of(parent_table, parent)}"]
    for condition in membership.filters:
        if condition.table != other.id:
            raise CompileError(
                f"{_table_label(snapshot, other.id)}의 조건은 그 테이블의 컬럼이어야 합니다."
            )
        on.append(
            condition_sql(
                other,
                condition.column,
                condition.op,
                condition.value,
                ref=f"{alias}.{ident(condition.column)}",
            )
        )
    exists = "EXISTS" if membership.present else "NOT EXISTS"
    sql = (
        f"{exists} (SELECT 1 FROM {ident(other.database)}.{ident(other.name)} {alias} "
        f"WHERE {' AND '.join(on)})"
    )
    return sql, parent_table


def _membership_group(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    membership: Membership,
    column_of: Callable[[str, str], str],
    counted: set[str],
    joins_sql: list[str],
    index: int,
) -> str:
    """'있음' or '없음' for each row: whether its subject has rows in another table."""
    other = snapshot.table(membership.table)
    found = _subject_key(snapshot, base_id, other.id, membership.subject, counted, "행이 있는지 볼")
    if found is None:
        raise CompileError(
            f"{_table_label(snapshot, other.id)}의 행을 세는 대상과 이을 키가 없습니다."
            + _tie_hint(snapshot, other.id)
        )
    child, parent_table, parent = found
    key = column_of(parent_table, parent)
    alias = f"g{index}"
    conditions = [f"{ident(child)} IS NOT NULL"]
    for condition in membership.filters:
        if condition.table != other.id:
            raise CompileError(
                f"{_table_label(snapshot, other.id)}의 조건은 그 테이블의 컬럼이어야 합니다."
            )
        conditions.append(condition_sql(other, condition.column, condition.op, condition.value))
    joins_sql.append(
        f"LEFT JOIN (SELECT DISTINCT {ident(child)} AS k FROM "
        f"{ident(other.database)}.{ident(other.name)} WHERE {' AND '.join(conditions)}) "
        f"{alias} ON {alias}.k = {key}"
    )
    return f"CASE WHEN {alias}.k IS NOT NULL THEN '있음' ELSE '없음' END"


_GRAIN_WORD = {"day": "일", "week": "주", "month": "달"}


def _grain_start(day: date, grain: str, after: int) -> date:
    """The first day of the period `after` grains past the one `day` is in."""
    if grain == "day":
        return day + timedelta(days=after)
    if grain == "week":
        monday = day - timedelta(days=day.weekday())
        return monday + timedelta(days=7 * after)
    index = day.year * 12 + day.month - 1 + after
    return date(index // 12, index % 12 + 1, 1)


def _presence_sql(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    presence: Presence,
    column_of: Callable[[str, str], str],
    counted: set[str],
    index: int,
    period: Period | None = None,
) -> tuple[str, str, str]:
    """The join to the subjects (and periods) a table holds rows for, the condition a
    measure keeps its rows by, and how the answer says it."""
    other = snapshot.table(presence.table)
    newest = _newest_day(other)
    if presence.date and period and newest:
        # The period after the question's has no rows yet: nothing could come back.
        after = _grain_start(period.start, presence.grain, presence.after)
        if after > newest:
            raise CompileError(
                f"{_table_label(snapshot, other.id)}의 데이터가 {newest}까지라, {period.start}~"
                f"{period.end}의 {presence.after}{_GRAIN_WORD[presence.grain]} 뒤({after}~)는 "
                "아직 없습니다. 끝난 기간으로 답하고 그렇다고 말하세요."
            )
    found = _subject_key(snapshot, base_id, other.id, presence.subject, counted, "행이 있는지 볼")
    if found is None:
        raise CompileError(
            f"{_table_label(snapshot, other.id)}의 행을 세는 대상과 이을 키가 없습니다."
            + _tie_hint(snapshot, other.id)
        )
    child, subject, key = found
    alias = f"h{index}"
    keys = [f"{ident(child)} AS k"]
    on = [f"{alias}.k = {column_of(subject, key)}"]
    later = ""
    if presence.date:
        if presence.of is None:
            raise CompileError("다음 기간을 보려면 이 행의 날짜(of)가 필요합니다.")
        grain = presence.grain
        theirs = _as_day(other, presence.date, ident(presence.date))
        keys.append(f"date_trunc('{grain}', {theirs}) AS p")
        own = presence.of
        mine = _as_day(snapshot.table(own.table), own.column, column_of(own.table, own.column))
        on.append(
            f"{alias}.p = date_add('{grain}', {presence.after}, date_trunc('{grain}', {mine}))"
        )
        unit = {"day": "일", "week": "주", "month": "달"}[grain]
        later = f" {presence.after}{unit} 뒤에"
    kept = [f"{ident(child)} IS NOT NULL"] + [
        condition_sql(other, c.column, c.op, c.value) for c in presence.filters
    ]
    joined = (
        f"LEFT JOIN (SELECT DISTINCT {', '.join(keys)} FROM "
        f"{ident(other.database)}.{ident(other.name)} WHERE {' AND '.join(kept)}) {alias} "
        f"ON {' AND '.join(on)}"
    )
    state = "있는" if presence.present else "없는"
    condition = f"{alias}.k IS {'NOT ' if presence.present else ''}NULL"
    return (
        joined,
        condition,
        f"{_table_label(snapshot, other.id)}에{later} 행이 {state} 대상만 셌습니다.",
    )


_DURING = "p0"


def _during_sql(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    during: During,
    column_of: Callable[[str, str], str],
    counted: set[str],
) -> tuple[str, list[str], str]:
    """The periods table, the conditions a counted row falls in one of its periods on, and
    how the answer says it."""
    periods = snapshot.table(during.table)
    for column in (during.start, during.end):
        if not any(c.name == column for c in periods.columns):
            raise CompileError(f"{during.table}에 없는 컬럼 {column}")
    alias = _DURING
    own = during.column
    day = _as_day(snapshot.table(own.table), own.column, column_of(own.table, own.column))
    on = []
    found = _subject_key(snapshot, base_id, periods.id, during.per, counted, "기간을 이을")
    if found:
        child, subject, key = found
        on.append(f"{alias}.{ident(child)} = {column_of(subject, key)}")
    on += [
        f"{day} >= {_as_day(periods, during.start, f'{alias}.{ident(during.start)}')}",
        f"{day} <= {_as_day(periods, during.end, f'{alias}.{ident(during.end)}')}",
    ]
    for condition in during.filters:
        if condition.table != periods.id:
            raise CompileError(
                f"{_table_label(snapshot, periods.id)}의 조건은 그 테이블의 컬럼이어야 합니다."
            )
        on.append(
            condition_sql(
                periods,
                condition.column,
                condition.op,
                condition.value,
                ref=f"{alias}.{ident(condition.column)}",
            )
        )
    whose = f"같은 {_table_label(snapshot, found[1])}의 " if found else ""
    said = (
        f"{_labelled(snapshot, own.table, own.column)}이(가) {whose}"
        f"{_table_label(snapshot, periods.id)} 기간({during.start}~{during.end}) 안에 든 행만 "
        "셌습니다."
    )
    return f"{ident(periods.database)}.{ident(periods.name)}", on, said


def _labelled(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    found = next((c for c in snapshot.table(table_id).columns if c.name == column), None)
    return found.label if found and found.label else column


def _name_lookup(
    snapshot: KnowledgeSnapshot, table_id: str, column: str
) -> tuple[JoinKnowledge, str] | None:
    """(the join, the parent's name column) when `column` joins a reference table's key."""
    for join in snapshot.joins:
        if join.child_table != table_id or join.parent_conditions:
            continue
        keys = dict(join.pairs)
        if column not in keys:
            continue
        parent = snapshot.table(join.parent_table)
        if parent.role not in {"dictionary", "dimension"}:
            continue
        key = keys[column]
        # The name of what the key identifies shares its leading word:
        # col_04 -> col_06, not col_03.
        stem = key.split("_")[0]
        if len(join.pairs) > 1:
            # In a composite key (server_cd, game_id) only a column named for exactly
            # this key names it: server_nm for server_cd, nothing for game_id.
            exact = re.compile(rf"{re.escape(stem)}(_kr|_ko)?_(nm|name)")
            names = [c.name for c in parent.columns if exact.fullmatch(c.name)]
            if names:
                return join, sorted(names, key=lambda n: ("_kr_" not in n, n))[0]
            continue
        ranked = sorted(
            (
                (not candidate.name.startswith(stem), rank, candidate.name)
                for candidate in parent.columns
                if candidate.name != key
                for rank, suffix in enumerate(_NAME_SUFFIXES)
                if candidate.name.endswith(suffix)
            ),
        )
        if ranked:
            return join, ranked[0][2]
    return None


def _own_name(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str | None:
    """The name column of what `column` identifies, when it is the table's own key (a
    guild's id and its name on the same row)."""
    table = snapshot.table(table_id)
    keyed = column in table.key_columns or any(
        j.parent_table == table_id and column in dict(j.pairs).values() for j in snapshot.joins
    )
    if not keyed:
        return None
    stem = column.split("_")[0]
    ranked = sorted(
        (rank, c.name)
        for c in table.columns
        if c.name != column and c.name.startswith(stem)
        for rank, suffix in enumerate(_NAME_SUFFIXES)
        if c.name.endswith(suffix)
    )
    return ranked[0][1] if ranked else None


def _newest_day(table: TableKnowledge) -> date | None:
    """The newest day the table holds: its dated partition's, or its time column's."""
    for key in table.temporal_partition_keys:
        value = table.latest_partition.get(key, "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        if re.fullmatch(r"\d{8}", value):
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    if table.newest_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", table.newest_date[:10]):
        return date.fromisoformat(table.newest_date[:10])
    return None


def compile_spec(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    try:
        return _compile(snapshot, spec)
    except LiteralError as error:
        # A value that does not fit its column (a word for a number): sent back, not run.
        raise CompileError(f"조건 값이 컬럼의 타입에 맞지 않습니다: {error}") from error


def _compile(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    if spec.answerable and spec.funnel is not None:
        from knoria_core.query.funnel import compile_funnel

        return compile_funnel(snapshot, spec)
    if not spec.answerable or not (spec.measures or spec.dimensions):
        raise CompileError(spec.reason or "무엇을 계산할지 정하지 못했습니다.")
    if not spec.measures:
        # Which ones, not how many: the breakdown's own values, listed.
        if spec.over is not None:
            raise CompileError("안쪽 질의 위에서는 목록만 뽑는 것을 아직 지원하지 않습니다.")
        return compile_single(snapshot, spec, spec.dimensions[0].table)
    computed = [m.model_dump(exclude={"label"}) for m in spec.measures]
    if any(m in computed[:i] for i, m in enumerate(computed)):
        raise CompileError(
            "이름만 다르고 계산이 같은 측정값이 있습니다. 조건은 질문 전체에 걸리니, 대상을 "
            "나눠 비교하려면 측정값이 아니라 기준(dimension)으로 나누세요."
        )
    from knoria_core.query.post import compile_post, needs_post

    if spec.over is not None and not needs_post(spec):
        # A query over another: the inner one first, its rows aggregated again.
        from knoria_core.query.compose import compile_over

        return compile_over(snapshot, spec)

    if needs_post(spec):
        # Figures made after aggregating: derived, moved in time, compared, n per group.
        return compile_post(snapshot, spec)
    tables = measure_tables(snapshot, spec)
    if len(tables) > 1:
        # Figures kept in different tables meet on their breakdown (drill-across).
        from knoria_core.query.across import compile_across

        return compile_across(snapshot, spec, tables)
    return compile_single(snapshot, spec, tables[0])


def compile_single(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, base_id: str, *, part: bool = False
) -> Compiled:
    """Every measure over one table. `part`: one side of a drill-across, left unordered
    and unlimited, the whole query ranks and limits what they make together."""
    base = snapshot.table(base_id)
    notes: list[str] = []

    base_alias = _alias(0)
    # One alias per join, not per table: a user's first and last country are two joins
    # into the same country table.
    joined: dict[str, str] = {}
    joins_sql: list[str] = []

    def via(path: list[JoinKnowledge]) -> str:
        current = base_alias
        for join in path:
            if join.id in joined:
                current = joined[join.id]
                continue
            child, parent = current, _alias(len(joined) + 1)
            joined[join.id] = current = parent
            parent_table = snapshot.table(join.parent_table)
            on = [f"{child}.{ident(c)} = {parent}.{ident(p)}" for c, p in join.pairs]
            on += [
                f"{parent}.{ident(c)} = {typed_literal(column_type(parent_table, c), v)}"
                for c, v in join.parent_conditions
            ]
            if join.aligned_on:
                # Both daily: each child row meets its own day's parent row.
                day_child, day_parent = join.aligned_on
                on.append(
                    f"CAST({child}.{ident(day_child)} AS VARCHAR) = "
                    f"CAST({parent}.{ident(day_parent)} AS VARCHAR)"
                )
            else:
                on += [
                    f"{parent}.{ident(k)} = {typed_literal(column_type(parent_table, k), v)}"
                    for k, v in parent_table.latest_partition.items()
                ]
            joins_sql.append(
                f"LEFT JOIN {ident(parent_table.database)}.{ident(parent_table.name)} {parent} "
                f"ON {' AND '.join(on)}"
            )
        return current

    def column_of(table_id: str, column: str, path: list[JoinKnowledge] | None = None) -> str:
        table = snapshot.table(table_id)
        if not any(c.name == column for c in table.columns):
            raise CompileError(f"{table_id}에 없는 컬럼 {column}")
        if spec.during and table_id == spec.during.table and table_id != base_id and not path:
            # The period each row falls in, joined beside it.
            return f"{_DURING}.{ident(column)}"
        if path is None:
            path = join_path(snapshot, base_id, table_id)
        return f"{via(path)}.{ident(column)}"

    # The columns the figures count: what "players with no purchase" is about.
    counted = {d.column for d in spec.dimensions if d.table == base_id and d.column} | {
        column
        for measure in spec.measures
        if (
            column := (
                measure.column
                if measure.metric is None
                else (m.target_column if (m := _metric(snapshot, measure)) else None)
            )
        )
    }

    # Rows during another table's periods: joined to each period they fall in when the
    # answer reads the periods (by event), kept once each when it does not (a row in two
    # overlapping periods is one row).
    during_exists: str | None = None
    if spec.during:
        periods, on, said = _during_sql(snapshot, base_id, spec.during, column_of, counted)
        if any(d.table == spec.during.table for d in spec.dimensions) or any(
            m.table == spec.during.table for m in spec.measures
        ):
            joins_sql.append(f"JOIN {periods} {_DURING} ON {' AND '.join(on)}")
            notes.append(f"{said} 기간이 겹치면 기간마다 한 번씩 셉니다.")
        else:
            on += [
                condition_sql(
                    snapshot.table(c.table),
                    c.column,
                    c.op,
                    c.value,
                    ref=column_of(c.table, c.column),
                )
                for c in spec.filters
                if c.table == spec.during.table
            ]
            during_exists = f"EXISTS (SELECT 1 FROM {periods} {_DURING} WHERE {' AND '.join(on)})"
            notes.append(f"{said} 여러 기간에 든 행도 한 번만 셉니다.")

    gaps: list[tuple[str, Gap]] = []
    select, group = [], []
    code_columns: dict[str, str] = {}
    name_columns: dict[str, str] = {}
    positions: list[int] = []  # SELECT position of each dimension (name columns interleave)
    bin_order = ""
    for index, dimension in enumerate(spec.dimensions):
        if dimension.membership:
            # Two groups, those with rows in the other table and those without: its
            # subjects' keys joined beside the rows, not a subquery in the grouping.
            grouped = _membership_group(
                snapshot, base_id, dimension.membership, column_of, counted, joins_sql, index
            )
            select.append(f"{grouped} AS {ident(f'd{index}')}")
            group.append(str(len(group) + 1))
            positions.append(len(group))
            notes.append(
                f"{dimension.label}: {_table_label(snapshot, dimension.membership.table)}에 "
                "행이 있는 대상과 없는 대상으로 나눴습니다."
            )
            continue
        if not dimension.column:
            raise CompileError(f"{dimension.label}: 나눌 컬럼이 없습니다.")
        ref = column_of(dimension.table, dimension.column)
        if dimension.bins:
            # Ranges read in their own order, not by the label's letters.
            bin_order = bin_order or f"min({ref})"
            ref = _bins_sql(ref, dimension.bins)
        if dimension.time_grain:
            ref = _grain_sql(
                snapshot.table(dimension.table), ref, dimension.column, dimension.time_grain
            )
        name = f"d{index}"
        select.append(f"{ref} AS {ident(name)}")
        group.append(str(len(group) + 1))
        positions.append(len(group))
        column = next(
            c for c in snapshot.table(dimension.table).columns if c.name == dimension.column
        )
        if dimension.time_grain or dimension.bins:
            continue
        if column.code_domain:
            code_columns[name] = column.code_domain
            continue
        # A code that joins a reference table shows that table's name next to it.
        named = _name_lookup(snapshot, dimension.table, dimension.column)
        if named:
            join, name_column = named
            path = [*join_path(snapshot, base_id, join.child_table), join]
            ref = column_of(join.parent_table, name_column, path)
            select.append(f"{ref} AS {ident(name + '_name')}")
            group.append(str(len(group) + 1))
            name_columns[name] = name_column
            continue
        # A breakdown by a table's own key shows the name that table holds beside it.
        own = _own_name(snapshot, dimension.table, dimension.column)
        if own:
            select.append(f"{column_of(dimension.table, own)} AS {ident(name + '_name')}")
            group.append(str(len(group) + 1))
            name_columns[name] = own

    where: list[str] = [during_exists] if during_exists else []
    metric_time: str | None = None

    def reaches(table_id: str) -> bool:
        try:
            join_path(snapshot, base_id, table_id)
        except CompileError:
            return False
        return True

    def point_sql(
        table_id: str,
        column: str,
        pick: str | None,
        filters: list[Condition],
        per: str | None,
        convert: Callable[[TableKnowledge, str, str], str],
        default_pick: str,
    ) -> tuple[str, str]:
        """A date of each counted row, and how the answer says it: a column the row
        joins to, or one picked from the rows of its subject in another table."""
        table = snapshot.table(table_id)
        said = _labelled(snapshot, table_id, column)
        if reaches(table_id) and not pick and not filters:
            return convert(table, column, column_of(table_id, column)), said
        pick = pick or default_pick
        alias = f"a{len(anchors)}"
        anchors.append(alias)
        found = _subject_key(snapshot, base_id, table.id, per, counted, "날짜를 고를")
        conditions = []
        whose = "전체"
        if found:
            child, subject, key = found
            conditions.append(f"{alias}.{ident(child)} = {column_of(subject, key)}")
            whose = f"{_table_label(snapshot, subject)}마다"
        for condition in filters:
            if condition.table != table.id:
                raise CompileError(
                    f"{_table_label(snapshot, table.id)}의 조건은 그 테이블의 컬럼이어야 합니다."
                )
            conditions.append(
                condition_sql(
                    table,
                    condition.column,
                    condition.op,
                    condition.value,
                    ref=f"{alias}.{ident(condition.column)}",
                )
            )
        value = convert(table, column, f"{alias}.{ident(column)}")
        where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        picked = "max" if pick == "latest" else "min"
        sql = (
            f"(SELECT {picked}({value}) FROM {ident(table.database)}.{ident(table.name)} "
            f"{alias}{where_sql})"
        )
        order = "가장 늦은" if pick == "latest" else "가장 이른"
        return sql, f"{whose} {order} {_table_label(snapshot, table.id)}의 {said}"

    def anchor_sql(window: Window) -> tuple[str, str]:
        """The date a window counts from."""
        anchor = window.anchor
        return point_sql(
            anchor.table,
            anchor.column,
            window.anchor_pick,
            window.anchor_filters,
            window.per,
            _as_day,
            "latest",
        )

    def between_sql(between: Between) -> tuple[str, str]:
        """The time from one date of each row to another, in its unit."""
        convert = _as_day if between.unit == "day" else _as_time
        points = [
            point_sql(p.table, p.column, p.pick, p.filters, p.per, convert, "earliest")
            for p in (between.start, between.end)
        ]
        (start, said_start), (end, said_end) = points
        unit = {"day": "일", "hour": "시간", "minute": "분"}[between.unit]
        return (
            f"date_diff('{between.unit}', {start}, {end})",
            f"{said_start}부터 {said_end}까지 {unit} 수",
        )

    anchors: list[str] = []

    def window_sql(window: Window) -> tuple[str, str]:
        """Rows whose own date falls within the window's days of its anchor."""
        own = window.column
        day = _as_day(snapshot.table(own.table), own.column, column_of(own.table, own.column))
        start, anchor = anchor_sql(window)
        condition = (
            f"{day} >= date_add('day', {window.start_days}, {start}) "
            f"AND {day} < date_add('day', {window.end_days}, {start})"
        )
        low, high = window.start_days, window.end_days
        if high <= 0:
            span = f"{anchor} 전 {-low}일" + ("" if high == 0 else f"~{-high}일")
        elif low == 0:
            span = f"{anchor}부터 {high}일 이내"
        else:
            span = f"{anchor} 기준 {low}일 이상 {high}일 미만"
        return condition, f"{_labelled(snapshot, own.table, own.column)}이(가) {span}"

    def denominator_of(measure: Measure, metric: MetricKnowledge | None) -> str | None:
        # A side of a drill-across leaves a denominator of another table to the whole.
        found = _denominator(measure, metric)
        if found and part and _metric_by_id(snapshot, found).table != base_id:
            return None
        return found

    single = len(spec.measures) == 1 and not denominator_of(
        spec.measures[0], _metric(snapshot, spec.measures[0])
    )

    def metric_expression(metric: MetricKnowledge, own: list[str]) -> str:
        nonlocal metric_time
        target = column_of(base_id, metric.target_column) if metric.target_column else "*"
        conditions = [
            condition_sql(base, f.column, f.op, f.value, ref=column_of(base_id, f.column))
            for f in metric.filters
        ]
        metric_time = metric_time or metric.time_column
        notes.extend(f"{metric.label}: {u}" for u in metric.unknowns)
        if own:
            # A measure's own window stays inside its aggregate, beside the others.
            conditions += own
        elif single or not conditions:
            where.extend(conditions)
            return _AGG[metric.aggregation].format(target)
        # Beside other metrics, a metric keeps its filters to itself.
        value = target if target != "*" else "1"
        return _AGG[metric.aggregation].format(
            f"CASE WHEN {' AND '.join(conditions)} THEN {value} END"
        )

    for index, measure in enumerate(spec.measures):
        metric = _metric(snapshot, measure)
        own: list[str] = [
            condition_sql(
                snapshot.table(c.table),
                c.column,
                c.op,
                c.value,
                ref=column_of(c.table, c.column),
            )
            for c in measure.filters
        ]
        for presence in measure.presence:
            joined, condition, said = _presence_sql(
                snapshot, base_id, presence, column_of, counted, len(joins_sql), spec.period
            )
            joins_sql.append(joined)
            own.append(condition)
            notes.append(f"{measure.label}: {said}")
        if measure.window:
            condition, said = window_sql(measure.window)
            own.append(condition)
            notes.append(f"{measure.label}: {said}인 행만 셌습니다.")
        if metric:
            expression = metric_expression(metric, own)
            denominator_id = denominator_of(measure, metric)
            if denominator_id:
                denominator = metric_expression(_metric_by_id(snapshot, denominator_id), own)
                expression = f"CAST({expression} AS DOUBLE) / nullif({denominator}, 0)"
        else:
            if measure.aggregation is None:
                raise CompileError("임시 집계에는 집계 방법이 필요합니다.")
            target = column_of(base_id, measure.column) if measure.column else "*"
            if measure.gap:
                # Read from the rows below, each carrying its time since the one before.
                if measure.table != base_id:
                    raise CompileError(
                        f"{measure.label}: 간격은 측정값 테이블의 행 사이에서 셉니다."
                    )
                name = f"gap{len(gaps)}"
                gaps.append((name, measure.gap))
                target = f"{base_alias}.{ident(name)}"
                unit = {"day": "일", "hour": "시간", "minute": "분"}[measure.gap.unit]
                notes.append(
                    f"{measure.label}: 같은 {measure.gap.per}의 직전 행부터 이 행까지 {unit} 수를 "
                    "행마다 계산했습니다 (대상의 첫 행은 빼고)."
                )
            if measure.between:
                target, said = between_sql(measure.between)
                notes.append(f"{measure.label}: {said}를 행마다 계산했습니다.")
            if own:
                value = target if target != "*" else "1"
                target = f"CASE WHEN {' AND '.join(own)} THEN {value} END"
            if measure.aggregation in {"first", "last"}:
                # The value on the earliest (latest) row of each group: its first purchase's type.
                if not measure.column or not measure.by:
                    raise CompileError(f"{measure.label}: first·last에는 column과 by가 필요합니다.")
                order = column_of(base_id, measure.by)
                picked = "min_by" if measure.aggregation == "first" else "max_by"
                expression = f"{picked}({target}, {order})"
            else:
                expression = _AGG[measure.aggregation].format(target)
        select.append(f"{expression} AS {ident(f'm{index}')}")

    # A table-wide rule, not a choice per question: every figure leaves these rows out.
    where += exclusion_sql(base, base_alias)
    notes += [
        f"{c.label or c.name} = {c.excludes_rows_when}인 행은 집계에서 뺐습니다."
        for c in base.columns
        if c.excludes_rows_when is not None
    ]
    where += inherited_exclusion_sql(snapshot, base, base_alias)
    for join in inherited_exclusions(snapshot, base):
        parent = snapshot.table(join.parent_table)
        rule = ", ".join(
            f"{c.label or c.name} = {c.excludes_rows_when}"
            for c in parent.columns
            if c.excludes_rows_when is not None
        )
        notes.append(f"{parent.label or parent.name}에서 {rule}인 대상의 행은 집계에서 뺐습니다.")

    for condition in spec.filters:
        if during_exists and spec.during and condition.table == spec.during.table:
            continue  # a condition on the periods, inside their EXISTS
        table = snapshot.table(condition.table)
        ref = column_of(condition.table, condition.column)
        where.append(condition_sql(table, condition.column, condition.op, condition.value, ref=ref))

    kept = {(m.table, m.subject, repr(m.filters), m.present) for m in spec.memberships}
    if any((t, sub, f, not p) in kept for t, sub, f, p in kept):
        raise CompileError(
            "같은 대상에 행이 있음과 없음을 함께 걸면 남는 행이 없습니다. 둘을 비교하려면 "
            "그 테이블의 membership으로 나누는 기준(dimension)을 쓰세요."
        )
    for membership in spec.memberships:
        if membership.table == base_id and membership.present and not membership.filters:
            continue  # every counted row has its own
        sql, entity = _membership_sql(snapshot, base_id, membership, column_of, counted)
        where.append(sql)
        state = "있는" if membership.present else "없는"
        notes.append(
            f"{_table_label(snapshot, membership.table)}에 행이 {state} "
            f"{_table_label(snapshot, entity)}만 셌습니다."
        )

    for window in spec.windows:
        # Each row's own period: its date from its anchor's date (a purchase from signup).
        condition, said = window_sql(window)
        where.append(condition)
        notes.append(
            f"{said}인 행만 셌습니다."
            + (
                " 그 기간이 아직 다 지나지 않은 대상은 지난 만큼만 들어갑니다."
                if window.end_days > 0
                else ""
            )
        )

    time_column = metric_time or _time_column(base, None)
    alias = base_alias
    if spec.period:
        if time_column:
            where.append(_period_sql(base, alias, time_column, spec.period.start, spec.period.end))
        for key in base.temporal_partition_keys:
            if key != time_column:
                example = base.latest_partition.get(key, "")
                where.append(
                    f"{alias}.{ident(key)} BETWEEN "
                    f"{literal(_partition_value(example, spec.period.start))} AND "
                    f"{literal(_partition_value(example, spec.period.end))}"
                )
        if base.role == "snapshot":
            notes.append("스냅샷 테이블을 기간으로 읽어 기준일마다 중복될 수 있습니다.")
        newest = _newest_day(base)
        if newest and spec.period.start > newest:
            notes.append(
                f"요청 기간({spec.period.start}~{spec.period.end})에는 데이터가 없습니다. "
                f"최신 데이터는 {newest}까지입니다."
            )
    elif base.latest_partition and any(
        d.time_grain and d.table == base_id for d in spec.dimensions
    ):
        # A trend without a period is a trend over everything there is.
        notes.append("기간을 지정하지 않아 전체 기간을 읽었습니다.")
    elif base.latest_partition:
        where += [
            f"{alias}.{ident(k)} = {typed_literal(column_type(base, k), v)}"
            for k, v in base.latest_partition.items()
        ]
        latest = ", ".join(f"{k}={v}" for k, v in base.latest_partition.items())
        notes.append(f"기간을 지정하지 않아 최신 데이터({latest}) 기준입니다.")

    source = f"{ident(base.database)}.{ident(base.name)}"
    if gaps:
        # The table's rows, each with the time since its subject's row before.
        between = []
        for name, gap in gaps:
            for column in (gap.by, gap.per):
                if not any(c.name == column for c in base.columns):
                    raise CompileError(f"{base_id}에 없는 컬럼 {column}")
            convert = _as_day if gap.unit == "day" else _as_time
            moment = convert(base, gap.by, f"g.{ident(gap.by)}")
            between.append(
                f"date_diff('{gap.unit}', lag({moment}) OVER (PARTITION BY g.{ident(gap.per)} "
                f"ORDER BY {moment}), {moment}) AS {ident(name)}"
            )
        source = f"(SELECT g.*, {', '.join(between)} FROM {source} g)"
    sql = f"SELECT {', '.join(select)} FROM {source} {alias}"
    if joins_sql:
        sql += " " + " ".join(joins_sql)
    if where:
        sql += " WHERE " + " AND ".join(where)
    if group:
        sql += " GROUP BY " + ", ".join(group)
    time_positions = [positions[i] for i, d in enumerate(spec.dimensions) if d.time_grain]
    if part:
        pass
    elif time_positions:
        # A time series always reads in time order.
        sql += f" ORDER BY {time_positions[0]} ASC"
    elif bin_order:
        sql += f" ORDER BY {bin_order} ASC"
    elif not spec.measures:
        sql += " ORDER BY 1 ASC"
    elif spec.order != "none" and spec.dimensions:
        # Rank by the first measure, which follows every dimension and name column.
        sql += f" ORDER BY {len(group) + 1} {spec.order.upper()}"
    if not part:
        sql += f" LIMIT {spec.limit}"
    try:
        sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    return Compiled(
        sql=sql,
        base_table=base_id,
        notes=notes,
        code_columns=code_columns,
        name_columns=name_columns,
    )
