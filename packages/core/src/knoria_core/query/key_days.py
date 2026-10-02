"""A condition that fixes a table's dated partition key to its days is the figures' day
(D4a, e5 2026-10-02; customer adv-008): read as the question's period on the key, never
ANDed with the newest partition a table is read on when no period is asked. ANDed, the
two literals contradict and the figure is 0, silently. Of a daily snapshot (the day's
state) or of an event table (the day's events) alike.

One decision, read by both compilers at their entry (compile_spec, compile_plan): `=` or
`between` on a dated partition key, in a question of no period, becomes the period of
those days on the key; the condition goes. A condition of one figure is lifted only when
every figure of the question carries it (each figure's day is then the question's). With
a period asked, an event table's key condition narrows the period's rows as any does; a
snapshot's would meet the one day the period's figure reads (D5): refused. Any other key
condition with no period (a list of days, a day for some figures) cannot be said as a
period and would meet the newest pin: refused, with what to write.
"""

from datetime import date

from knoria_core.knowledge.days import day_of
from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.query.spec import ColumnRef, Condition, InnerQuery, Measure, Period, QuerySpec

CODE = "period.key_condition"


class KeyConditionRefused(ValueError):
    """A dated partition key fixed by a condition no period can say."""

    code = CODE


def _on_key(snapshot: KnowledgeSnapshot, c: Condition) -> TableKnowledge | None:
    table = next((t for t in snapshot.tables if t.id == c.table), None)
    if table is None or not table.temporal_partition_keys:
        return None
    return table if c.column == table.temporal_partition_keys[0] else None


def _fixing(c: Condition) -> bool:
    """A condition that fixes the key to days: no other partition can meet it."""
    return c.op in ("=", "in", "between")


def _days(c: Condition) -> tuple[date, date] | None:
    """The days a key condition fixes, as a period's start and end (None: no period)."""
    values = c.value if isinstance(c.value, list) else [c.value]
    days = [day_of(str(v)) for v in values]
    if any(d is None for d in days):
        return None
    if c.op in ("=", "in") and len(days) == 1:
        return days[0], days[0]  # type: ignore[return-value]
    if c.op == "between" and len(days) == 2 and days[0] <= days[1]:  # type: ignore[operator]
        return days[0], days[1]  # type: ignore[return-value]
    return None


def _refuse(c: Condition, why: str) -> KeyConditionRefused:
    return KeyConditionRefused(
        f"[{CODE}] {c.table}.{c.column}은(는) 날짜로 나뉜 파티션의 기준일입니다: {why}"
        " 기준일은 조건이 아니라 period(start·end, column은 그 기준일)로 적으세요."
    )


def as_period(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """The spec with a dated partition key's day written as a condition read as its
    period (the question asks no period); so too of the inner query it is over, which
    reads its own rows by its own period."""
    if spec.over is not None:
        spec = spec.model_copy(update={"over": _lifted(snapshot, spec.over)})
    return _lifted(snapshot, spec)


def _lifted[Q: (QuerySpec, InnerQuery)](snapshot: KnowledgeSnapshot, spec: Q) -> Q:
    keyed = [c for c in spec.filters if _on_key(snapshot, c) and _fixing(c)]
    own = [[c for c in m.filters if _on_key(snapshot, c) and _fixing(c)] for m in spec.measures]
    if not keyed and not any(own):
        return spec
    if spec.period is not None:
        first = (keyed or [c for cs in own for c in cs])[0]
        table = _on_key(snapshot, first)
        if table is not None and table.role == "snapshot":
            raise _refuse(first, "질문의 기간이 고른 하루와 이 기준일이 서로 맞지 않습니다.")
        return spec
    if any(own):
        # A figure's own day is the question's only when every figure says the same day.
        said = {tuple(c.model_dump_json() for c in cs) for cs in own}
        if any(not cs for cs in own) or len(said) > 1:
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
        m.model_copy(update={"filters": [f for f in m.filters if f != c]}) for m in spec.measures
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
