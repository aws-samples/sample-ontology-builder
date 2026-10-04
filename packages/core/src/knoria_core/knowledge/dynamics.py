"""What holding a code's value is in time, measured: a state held on, or a day's change.

A daily snapshot writes each entity's code every day. Some values are states an entity
stays in once it is in them (a churned user is CHURN day after day); others mark the day
something happened (a returning user is RETURN on the day it returned, then something
else). A question asking an event over the first ("이탈한 유저") asks who entered it that
day, not who holds it; over the second, those holding it are the event. Which one a
value is, is not in its name: measured over the newest PAIRS consecutive partition pairs,
as the movement of a snapshot's metrics is (knowledge/semantics.py), of the entities
holding a value on a day, the share that held it on the day before.

The values measured are the column's code dictionary's (its code domain's codes), with
any the profile saw besides: a profile's sample may miss a rare value (a day's change is
rare by what it is), and a measured fact does not come and go with a sample (2026-10-04:
two of four tables of one template lost RETURN from their sample, and with it their
lifecycle). A column of no dictionary is measured on its profiled values.
"""

from collections.abc import Iterable
from itertools import pairwise
from math import sqrt

from sqlglot import exp

from knoria_core.knowledge.model import CodeDomain, ColumnKnowledge, TableKnowledge, ValueDynamics
from knoria_core.knowledge.sql import LiteralError, column_type, typed
from knoria_core.sqltree import all_of, render
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

# A column with more values than this is not a code of states and changes.
MAX_VALUES = 30
# Wilson's 95% bounds of the share held the day before: a state held on at least STICKY
# (its lower bound), a day's change at most TRANSITION (its upper bound).
STICKY = 0.90
TRANSITION = 0.10
_Z = 1.96


def wilson(held: int, holders: int) -> tuple[float, float]:
    """Wilson's 95% interval of held / holders (holders > 0)."""
    p = held / holders
    centre = p + _Z * _Z / (2 * holders)
    spread = _Z * sqrt(p * (1 - p) / holders + _Z * _Z / (4 * holders * holders))
    scale = 1 + _Z * _Z / holders
    return max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale)


def kind_of(pairs: list[tuple[int, int]]) -> ValueDynamics:
    """One value's dynamics from its day pairs ((holders, of them held the day before),
    pairs with no holder left out): sticky, transition, mixed, or unknown with fewer than
    two pairs."""
    counted = [(n, k) for n, k in pairs if n]
    if len(counted) < 2:
        return ValueDynamics(kind="unknown", pairs=len(counted))
    holders = sum(n for n, _ in counted)
    held = sum(k for _, k in counted)
    low, high = wilson(held, holders)
    kind = "sticky" if low >= STICKY else "transition" if high <= TRANSITION else "mixed"
    return ValueDynamics(kind=kind, held_share=round(held / holders, 6), pairs=len(counted))


def _entity(table: TableKnowledge) -> tuple[str | None, list[str]]:
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    return key, [k for k in table.key_columns if k != key]


def dynamics_columns(
    table: TableKnowledge, domains: Iterable[CodeDomain] = ()
) -> list[ColumnKnowledge]:
    """The columns whose values' dynamics are measured: a daily snapshot's codes, followed
    per entity (a verified key beyond the partition), with every value known and few;
    each with the values it is measured on (`values`: its dictionary's codes, then those
    profiled besides), for this read alone."""
    key, entity = _entity(table)
    if table.role != "snapshot" or key is None or not entity or not table.key_verified:
        return []
    codes = {d.id: list(d.values) for d in domains}
    found = []
    for c in table.columns:
        if not (c.role == "code" or c.code_domain) or c.partition_key or c.name in entity:
            continue
        listed = codes.get(c.code_domain or "", [])
        values = [*listed, *(v for v in c.values if v not in listed)]
        if not values or len(values) > MAX_VALUES:
            values = c.values  # a dictionary of many codes is not this column's few
        measured = c.model_copy(update={"values": values})
        if 0 < len(values) <= MAX_VALUES and _typed(table, measured):
            found.append(measured)
    return found


def _typed(table: TableKnowledge, column: ColumnKnowledge) -> bool:
    """Whether every value of the column is a literal of its type."""
    try:
        for value in column.values:
            typed(column_type(table, column.name), value)
    except LiteralError:
        return False
    return True


def dynamics_query(table: TableKnowledge, columns: list[ColumnKnowledge]) -> str | None:
    """For each value of each column, on each of the newest PAIRS days after the first:
    the entities holding it (h), and of them those whose own row of the day before holds
    it too (s); and the entities followed from the day before at all (a day with none is
    not a pair). One read of the newest days (pruned by literal partition values), each
    entity's row against its own before it (`lag`); an entity new that day holds it and
    did not hold it before. None when the table cannot be followed per entity."""
    from knoria_core.knowledge.semantics import _days

    days = _days(table)
    key, entity = _entity(table)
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

    followed = (
        exp.select(
            exp.alias_(col(None, key), "day", quoted=True),
            exp.alias_(before(col(None, key)), "b_day", quoted=True),
            *(exp.alias_(col(None, c.name), f"v{i}", quoted=True) for i, c in enumerate(columns)),
            *(
                exp.alias_(before(col(None, c.name)), f"b{i}", quoted=True)
                for i, c in enumerate(columns)
            ),
        )
        .from_(table_ref(table.database, table.name))
        .where(exp.In(this=col(None, key), expressions=[typed(kind, d) for d in days]))
    )
    yesterday = exp.EQ(this=col("m", "b_day"), expression=col("p", "prev_day"))
    # The entities followed from the day before: none, and the day before holds no rows
    # (the oldest partition, a day missing), so the day's holders are no measure of it.
    select: list[exp.Expression] = [
        exp.alias_(col("m", "day"), "day", quoted=True),
        exp.alias_(exp.func("count_if", yesterday), "followed", quoted=True),
    ]
    for i, column in enumerate(columns):
        written = column_type(table, column.name)
        for j, value in enumerate(column.values):
            now = exp.EQ(this=col("m", f"v{i}"), expression=typed(written, value))
            then = exp.EQ(this=col("m", f"b{i}"), expression=typed(written, value))
            select += [
                exp.alias_(exp.func("count_if", now), f"h{i}_{j}", quoted=True),
                exp.alias_(
                    exp.func("count_if", all_of([now, yesterday, then])), f"s{i}_{j}", quoted=True
                ),
            ]
    query = (
        exp.select(*select)
        .from_(followed.subquery("m"))
        .join(
            pairs.subquery("p"),
            on=exp.EQ(this=col("m", "day"), expression=col("p", "cur_day")),
        )
        .group_by(col("m", "day"))
    )
    return render(query)


def read_dynamics(
    rows: list[list[str | None]], columns: list[ColumnKnowledge]
) -> dict[str, dict[str, ValueDynamics]]:
    """The query's rows (a day each) as each column's values' dynamics."""
    width = sum(len(c.values) for c in columns)
    found: dict[str, dict[str, list[tuple[int, int]]]] = {
        c.name: {v: [] for v in c.values} for c in columns
    }
    for row in rows:
        if len(row) < 2 + 2 * width:
            continue  # not the dynamics query's row: nothing is read from it
        if not int(row[1] or 0):
            continue  # nothing of the day before to compare with
        at = 2
        for column in columns:
            for value in column.values:
                holders, held = (int(v or 0) for v in row[at : at + 2])
                found[column.name][value].append((holders, held))
                at += 2
    return {
        name: {value: kind_of(pairs) for value, pairs in values.items()}
        for name, values in found.items()
    }


def lifecycle(column: ColumnKnowledge) -> bool:
    """Whether the column's values are a lifecycle, states an entity enters by events: as
    a person said it (ColumnKnowledge.lifecycle), else measured, a column holding both a
    sticky value and a transition one (its changes recorded as the day's events: RETURN
    beside CHURN). A column of sticky values alone is an attribute (a country): holding it
    is all there is to read."""
    if column.lifecycle is not None:
        return column.lifecycle
    kinds = {d.kind for d in column.value_dynamics.values()}
    return "sticky" in kinds and "transition" in kinds
