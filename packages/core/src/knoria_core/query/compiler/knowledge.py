"""What the knowledge says a spec's names are: metrics, the tables they are read on,
the joins between tables, time columns, labels, and how another table's rows belong to
the counted rows' subject."""

import re
from collections import deque
from datetime import date

from sqlglot import exp

from knoria_core.knowledge.model import (
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.knowledge.sql import condition
from knoria_core.query.compiler.result import CompileError
from knoria_core.query.spec import Condition, Measure, QuerySpec
from knoria_core.sqltree import column as col

# A label longer than this is a description written as a label: the table's name reads better.
_SHORT_LABEL = 24


def metric_of(snapshot: KnowledgeSnapshot, measure: Measure) -> MetricKnowledge | None:
    return None if measure.metric is None else metric_by_id(snapshot, measure.metric)


def metric_by_id(snapshot: KnowledgeSnapshot, metric_id: str) -> MetricKnowledge:
    for metric in snapshot.metrics:
        if metric.id == metric_id:
            if metric.status != "valid":
                raise CompileError(
                    f"지표 {metric.label}은(는) 검증되지 않았습니다: {metric.problems}"
                )
            return metric
    raise CompileError(f"없는 지표 {metric_id}")


def denominator(measure: Measure, metric: MetricKnowledge | None) -> str | None:
    """The metric a measure is divided by: asked for in the question, or part of the metric
    itself (ARPPU is revenue over paying users)."""
    return measure.divide_by or (metric.divide_by if metric else None)


def measure_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The tables the measures are computed on, a ratio's denominator included, in order."""
    tables: list[str] = []
    for measure in spec.measures:
        if measure.derive is not None:
            continue  # made from the others after they are aggregated
        metric = metric_of(snapshot, measure)
        table = metric.table if metric else measure.table
        if not table:
            raise CompileError("지표도 테이블도 없는 측정값")
        tables.append(table)
        below = denominator(measure, metric)
        if below:
            if metric is None:
                raise CompileError("비율은 등록된 지표끼리만 계산합니다.")
            tables.append(metric_by_id(snapshot, below).table)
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


def reaches(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    try:
        join_path(snapshot, start, goal)
    except CompileError:
        return False
    return True


def time_column(table: TableKnowledge, metric: MetricKnowledge | None) -> str | None:
    if metric and metric.time_column:
        return metric.time_column
    times = [c.name for c in table.columns if c.role == "time"]
    return times[0] if times else (table.temporal_partition_keys or [None])[0]


def newest_day(table: TableKnowledge) -> date | None:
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


def table_label(snapshot: KnowledgeSnapshot, table_id: str) -> str:
    table = snapshot.table(table_id)
    return table.label if table.label and len(table.label) <= _SHORT_LABEL else table.name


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
    """The tables of the same source the other table can be tied to (by a join, or by an
    identifier both name alike), for the question to be read again from one of them."""
    other = snapshot.table(other_id)
    mine = _identifiers(other)
    ties = []
    for table in snapshot.tables:
        if table.id == other_id or table.source_id != other.source_id:
            continue
        alike = sorted(_identifiers(table) & mine)
        joined = any(
            {j.child_table, j.parent_table} == {table.id, other_id} for j in snapshot.joins
        )
        if alike or joined:
            ties.append(f"{table.id}({', '.join(alike) or '조인'})")
    return f" 이을 수 있는 테이블: {', '.join(ties[:6])}." if ties else ""


def _identifiers(table: TableKnowledge) -> set[str]:
    return {c.name for c in table.columns if c.role == "identifier" and not c.partition_key}


def tie(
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
    # The counted rows' own subject, named alike in the other table (a player's id in both):
    # tied on it directly, whatever else the two join through.
    direct = sorted(_identifiers(base) & _identifiers(other) & counted)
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
        # No join between them: an identifier both tables name alike (guid and guid).
        alike = sorted(_identifiers(base) & _identifiers(other))
        # The one the figures count, else the one the knowledge knows as an entity's key
        # (it joins the counted rows to a table of that entity).
        keyed = {c for j in snapshot.joins if j.child_table == base_id for c, _ in j.pairs}
        preferred = [c for c in alike if c in counted] or [c for c in alike if c in keyed] or alike
        if subject or not preferred:
            return None
        if len(preferred) > 1:
            raise CompileError(
                f"{table_label(snapshot, other_id)}와(과) 이을 식별자가 여럿입니다("
                + ", ".join(preferred)
                + "). 세는 컬럼이나 나누는 기준으로 어느 대상인지 정해 주세요."
            )
        return preferred[0], base_id, preferred[0]
    nearest = min(c[0] for c in candidates)
    entities = sorted({c[2] for c in candidates if c[0] == nearest})
    if len(entities) > 1:
        raise CompileError(
            f"{table_label(snapshot, other_id)}의 {purpose} 대상이 여럿입니다("
            + ", ".join(table_label(snapshot, e) for e in entities)
            + "). 어느 대상 기준인지 정해 주세요."
        )
    _, child, parent_table, parent = min(c for c in candidates if c[0] == nearest)
    return child, parent_table, parent


def tie_or_refuse(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    other_id: str,
    subject: str | None,
    counted: set[str],
    purpose: str,
) -> tuple[str, str, str]:
    found = tie(snapshot, base_id, other_id, subject, counted, purpose)
    if found is None:
        raise CompileError(
            f"{table_label(snapshot, other_id)}의 행을 세는 대상과 이을 키가 없습니다."
            + tie_hint(snapshot, other_id)
        )
    return found


_NAME_SUFFIXES = ("kr_nm", "ko_nm", "_nm", "_name", "name")


def name_lookup(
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
            (not candidate.name.startswith(stem), rank, candidate.name)
            for candidate in parent.columns
            if candidate.name != key
            for rank, suffix in enumerate(_NAME_SUFFIXES)
            if candidate.name.endswith(suffix)
        )
        if ranked:
            return join, ranked[0][2]
    return None


def own_name(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str | None:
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
