"""The state of a day, asked of the newest row of each thing (definition table sense.state_row).

A document grades each ship by its latest survey. Asked how many ships there were of each grade at
the end of June, a question asks a day's state, and what it counts are surveys, which happened: read
as one day of what happened, it counted the few ships surveyed on 30 June. What a ship was on a day
is what its newest survey up to that day says. So where each row a question asks to be the one of
its thing is the newest by a day of its own, the state asked for is said of those rows
(`OneRow.as_of`): each is picked among the rows up to the day (plan/as_of.py), and no figure is
asked to be a state besides.

The day is the last of the question's period. With no period it is the last day that its own
conditions keep of a date of those rows ("surveys up to 30 June"), and with none said it is now, the
newest row of all. A question that lists a period which nothing in it holds is left as it was, and
so is one whose days are told otherwise: two last days, one inside an alternative, one of a single
figure's own.

Nothing else of the question is changed. Its writer is shown it again when the next question edits
it, so it keeps the sense it states and the conditions that say its day.
"""

from datetime import date

from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.key_days import (
    _asked,
    _asks_days,
    _each,
    _is_date,
    _kept,
    _own,
    _rows_of,
    _says_a_day,
)
from core.query.spec import InnerQuery, OneRow, QuerySpec, as_states, one_rows


def of_its_day(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """`spec` with the day's state it asks for as that of the rows it picks one of each thing of;
    as it is where it asks none of such rows, or where which day it is cannot be told."""
    level = spec.over or spec
    picked = list(one_rows(spec))
    if spec.time_sense != "day_state" or not picked:
        return spec
    counted = _rows_of(snapshot, level)
    if counted is None or not all(_newest(counted[0], x) for x in picked):
        return spec
    if not (_asks_days(spec) or _asks_days(level)):
        last = last_days(counted[0], level)
        listed = any(x.kind == "period" for x in spec.stated)
        if last is None or len(last) > 1 or (listed and not last):
            return spec
    asked = as_states(spec)
    # (The sense a listing states is read of its rows: a figure reads its own, settle.by_sense.)
    return asked if level.measures else asked.model_copy(update={"time_sense": "unstated"})


def _newest(table: TableKnowledge, x: OneRow) -> bool:
    """Whether a row is picked as the newest of its thing by a day of the counted table's own."""
    days = {c.name for c in table.columns if c.type.lower().startswith(("date", "timestamp"))}
    own = x.table == table.id and not x.via and not table.temporal_partition_keys
    return own and not x.earliest and x.by in days


def last_days(table: TableKnowledge, level: QuerySpec | InnerQuery) -> list[date] | None:
    """The last days that the question's own conditions keep of the dates of the rows it counts,
    each once; None where one says a day in another way."""
    dates = {c.name: c for c in table.columns if _is_date(c)}
    asked = _asked(level.filters)
    said = [c for c in _each(asked, placed=False) if _says_a_day(c, table, dates)]
    own = [c for m in level.measures for c in _each(m.filters, placed=False)]
    if any(c not in _own(asked) for c in said) or any(_says_a_day(c, table, dates) for c in own):
        return None
    kept = [_kept(table, dates[c.column], c) for c in said]
    if any(not days for days in kept):
        return None
    return sorted({days[-1][1] for days in kept if days} - {date.max})
