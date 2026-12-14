"""A join a person names, measured as the analysis measures the joins it finds
(link_relationships.fanout_sql, judge) before it is kept: how many child rows find a
parent, whether a parent key repeats. Decided 2026-11-20 (BRIEF U6): a person's join is
used only once the data bears it out; one it does not is refused, with what was
measured, so the person sees why."""

import os
from collections.abc import Callable
from datetime import datetime

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.link_relationships import Measurement, Pair, Relationship, fanout_sql, judge
from core.knowledge.edit import EditError, JoinAdd, JoinMeasured
from core.knowledge.model import KnowledgeSnapshot
from core.query.join_contract import comparison_supported, measured_coverage

# Written once the release a rollback goes to reads the kind (change_store).
WRITES = "KNORIA_JOIN_WRITES"
# Of the child rows naming a key, the share that must find their parent.
FOUND = 0.9


def writes_enabled() -> bool:
    return os.environ.get(WRITES) == "1"


def _placed(snapshot: KnowledgeSnapshot, change: JoinAdd) -> Relationship:
    """The join as the link stage's SQL names tables (database.table)."""
    child, parent = snapshot.table(change.child_table), snapshot.table(change.parent_table)
    return Relationship(
        child_table=f"{child.database}.{child.name}",
        parent_table=f"{parent.database}.{parent.name}",
        pairs=[Pair(child=c, parent=p) for c, p in change.pairs],
        evidence=[],
    )


def measure(
    snapshot: KnowledgeSnapshot,
    change: JoinAdd,
    query: Callable[[str], QueryResult],
    now: datetime,
) -> JoinAdd:
    """`change` with what the data says of it, or EditError saying why it is not a join
    (its numbers in the words)."""
    for child_column, parent_column in change.pairs:
        names = {c.name: c for c in snapshot.table(change.child_table).columns}
        parents = {c.name: c for c in snapshot.table(change.parent_table).columns}
        if child_column not in names or parent_column not in parents:
            raise EditError(f"[join.column] 없는 컬럼입니다: {child_column} → {parent_column}")
        a, b = names[child_column].type, parents[parent_column].type
        if not (comparison_supported(a, b) and comparison_supported(b, a)):
            raise EditError(
                f"[join.types] 두 컬럼의 타입이 달라 이을 수 없습니다: {child_column}({a}) → "
                f"{parent_column}({b})"
            )
    rel = _placed(snapshot, change)
    try:
        row = query(fanout_sql(rel, "", "")).rows[0]
    except QueryFailed as error:
        raise EditError(f"[join.unmeasured] 조인을 측정하지 못했습니다: {error}") from error
    values = [int(v or 0) for v in row]
    m = Measurement(
        child_rows=values[0],
        parent_rows=values[1],
        child_matched_rows=values[2],
        parent_matched_rows=values[3],
        joined_rows=values[4],
        max_parent_rows_per_child_key=values[5],
        max_child_rows_per_parent_key=values[6],
        child_null_key_rows=values[7],
        max_rows_per_parent_key=values[8],
        parent_duplicate_keys=values[9],
    )
    judge(rel, m)
    named = max(m.child_rows - m.child_null_key_rows, 0)
    found = m.child_matched_rows / named if named else 0.0
    said = f"(자식 행 {named:,}개 중 {m.child_matched_rows:,}개가 부모를 찾음, {found:.0%})"
    if (m.max_rows_per_parent_key or 0) > 1 or rel.cardinality in {"N:M", "unknown"}:
        raise EditError(
            f"[join.parent_repeats] 부모 쪽 키가 한 행이 아닙니다: 한 키에 최대 "
            f"{m.max_rows_per_parent_key or m.max_parent_rows_per_child_key}행 {said}"
        )
    if rel.status != "join" or found < FOUND:
        raise EditError(f"[join.not_found] 대부분의 행이 부모를 찾지 못했습니다 {said}")
    return change.model_copy(
        update={
            "measured": JoinMeasured(
                cardinality="1:1" if rel.cardinality == "1:1" else "N:1",
                inner_safe=bool(rel.inner_safe),
                coverage=measured_coverage(m.child_matched_rows, named),
                child_rows=named,
                matched_rows=m.child_matched_rows,
                measured_at=now,
            )
        }
    )
