"""A condition that fixes a dated snapshot's partition key to its days is that figure's day
(e5, 2026-10-02; customer adv-008): read as the question's period on the key, never ANDed
with the newest partition a snapshot is otherwise read on. ANDed, the two literals
contradict and the figure is 0, silently.

One decision, read by both compilers at their entry (compile_spec, compile_plan): `=` or
`between` on the key of a dated snapshot, in a question with no period, becomes the
period of those days on the key; the condition goes. A condition of one figure is lifted
only when every figure of the question carries it (each figure's day is then the
question's). Any other key condition with no period (a list of days, a day for some
figures, an open bound) cannot be said as a period: refused, with what to write instead.
"""

from datetime import date

from knoria_core.knowledge.days import day_of
from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.query.spec import ColumnRef, Condition, Measure, Period, QuerySpec

CODE = "snapshot.day_condition"


class DayConditionRefused(ValueError):
    """A dated snapshot's key fixed by a condition no period can say."""

    code = CODE


def _dated_snapshot(snapshot: KnowledgeSnapshot, table_id: str) -> TableKnowledge | None:
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    if table is None or table.role != "snapshot" or not table.temporal_partition_keys:
        return None
    return table


def _on_key(snapshot: KnowledgeSnapshot, c: Condition) -> TableKnowledge | None:
    table = _dated_snapshot(snapshot, c.table)
    return table if table is not None and c.column == table.temporal_partition_keys[0] else None


def _days(c: Condition) -> tuple[date, date] | None:
    """The days a key condition fixes, as a period's start and end (None: no period)."""
    values = c.value if isinstance(c.value, list) else [c.value]
    days = [day_of(str(v)) for v in values]
    if any(d is None for d in days):
        return None
    if c.op == "=" and len(days) == 1:
        return days[0], days[0]  # type: ignore[return-value]
    if c.op == "between" and len(days) == 2 and days[0] <= days[1]:  # type: ignore[operator]
        return days[0], days[1]  # type: ignore[return-value]
    if c.op == "in" and len(days) == 1:
        return days[0], days[0]  # type: ignore[return-value]
    return None


def _refuse(c: Condition, why: str) -> DayConditionRefused:
    return DayConditionRefused(
        f"[{CODE}] {c.table}.{c.column}은(는) 스냅샷의 기준일입니다: {why} 기준일은 조건이"
        " 아니라 period(start·end, column은 그 기준일)로 적으세요."
    )


def as_period(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """The spec with a dated snapshot's day written as a condition read as its period."""
    keyed = [c for c in spec.filters if _on_key(snapshot, c)]
    own = [[c for c in m.filters if _on_key(snapshot, c)] for m in spec.measures]
    if not keyed and not any(own):
        return spec
    if spec.period is not None:
        first = (keyed or [c for cs in own for c in cs])[0]
        raise _refuse(first, "질문에 이미 기간이 있어 두 날짜가 서로 맞지 않습니다.")
    if own and any(own):
        # A figure's own day is the question's only when every figure says the same day.
        if (
            any(not cs for cs in own)
            or len({tuple(c.model_dump_json() for c in cs) for cs in own}) > 1
        ):
            first = next(c for cs in own for c in cs)
            raise _refuse(first, "한 수치에만 붙은 기준일은 다른 수치의 기준일과 섞입니다.")
        keyed = keyed + own[0]
    if len(keyed) != 1:
        raise _refuse(keyed[0], "기준일 조건이 여럿입니다.")
    c = keyed[0]
    days = _days(c)
    if days is None:
        raise _refuse(c, "하루(=) 또는 이어진 날들(between)이 아닙니다.")
    start, end = days
    measures: list[Measure] = [
        m.model_copy(update={"filters": [f for f in m.filters if f is not c and f != c]})
        for m in spec.measures
    ]
    return spec.model_copy(
        update={
            "filters": [f for f in spec.filters if f != c],
            "measures": measures,
            "period": Period(
                start=start, end=end, column=ColumnRef(table=c.table, column=c.column)
            ),
        }
    )
