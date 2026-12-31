"""A period named on a date that no figure it is of is counted by, as the condition it is.

A metric has a date of its own: a library counts its loans by the day each was made. "How many of
the loans returned in March were renewals?" names that metric and lays March on the day of return,
which nothing is counted by there. The plan refuses it (period.column_unused) and says both ways
out: the metric's own date, or a condition on the date named. Every reading told so on record kept
the date it had named (20 of 20, of four questions; 2026-12-31): it was written again, in some
twelve seconds, to say as a condition what it had said as a period.

So the code says it so, of a reading refused for nothing else, where the condition keeps the rows
the period would. The days are those of the rows counted alone: nothing else of the question is
read in its period (rows elsewhere within it, the period before it, a bucket of time). The rows are
of one table and are no state taken each day, of which a period reads one. And the data holds every
day of it: of the others a period says so, where a condition counts none. Any other is its writer's
to write again, as before. The answer says which date its figures were counted by.
"""

from dataclasses import dataclass

from core.knowledge.chosen_dates import among_of, chosen_column
from core.knowledge.days import earliest_day, newest_day
from core.knowledge.identifiers import canonical_tables
from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import coverage
from core.query.asked_words import READER
from core.query.held import days_open
from core.query.notes import Note, note
from core.query.plan.resolve import tables_counted
from core.query.spec import Condition, QuerySpec, RowsIn, one_rows, things_asked
from core.query.subjects import names_another

# The refusal of a period whose date no figure is counted by (plan/resolve_fields).
UNUSED = "period.column_unused"

# What of a question, of a figure and of a breakdown is read in the question's period too, or is
# of another question's rows.
_OF_A_QUESTION = ("over", "parts", "records_from", "funnel", "during", "windows", "near")
_OF_A_FIGURE = ("reading", "gap", "between", "window", "period_shift")
_OF_A_BREAKDOWN = ("time_grain", "rows_in", "membership")


@dataclass(frozen=True)
class AsCondition:
    """A period as the condition that keeps its rows, and what the answer says of them."""

    kept: Condition
    said: Note

    def of(self, spec: QuerySpec) -> QuerySpec:
        return spec.model_copy(update={"period": None, "filters": [*spec.filters, self.kept]})


def as_condition(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> AsCondition | None:
    """The period of `spec`, refused as UNUSED, as a condition on the date it names; None where
    that could keep other rows (module doc)."""
    asked = canonical_tables(spec, snapshot.table_aliases)
    period = asked.period
    if period is None or period.column is None or _else_in_time(snapshot, asked):
        return None
    on, tables = period.column, {t.id: t for t in snapshot.tables}
    dated, counted = tables.get(on.table), [tables.get(t) for t in tables_counted(snapshot, asked)]
    if dated is None or len(counted) != 1 or counted[0] is None or not _of_events(counted[0]):
        return None
    if any(d.fill and d.table == on.table for d in asked.dimensions):
        return None  # each of the things of that date, or each of those dated so
    if coverage(period.start, period.end, newest_day(dated), earliest_day(dated)) is not None:
        return None
    first, last = str(period.start), str(period.end)
    kept = Condition(
        table=on.table, column=on.column, via=on.via, op="between", value=[first, last]
    )
    figures = [m.label for m in asked.measures if m.derive is None and m.labels is None]
    said = note(
        "sense.dated_by",
        measure=", ".join(figures),
        column=_called(snapshot, dated, on.column),
        days=first if first == last else note("days.range", start=first, end=last),
    )
    return AsCondition(kept, said)


def _called(snapshot: KnowledgeSnapshot, table: TableKnowledge, name: str) -> str:
    """A date as a person reads it, one chosen among several too (knowledge/chosen_dates.py)."""
    among = among_of(table, name)
    if among is None:
        return labelled(snapshot, table.id, name)
    return chosen_column(*among, READER.get()).label


def _of_events(table: TableKnowledge) -> bool:
    """Whether every row a condition keeps of a table is counted with no period asked: not one a
    day of a state taken each day, nor, of a table cut by day, those of its newest day alone, which
    is what a condition on a date reads of any but what happened (definition table days.said)."""
    return table.role == "event" or not table.temporal_partition_keys


def _else_in_time(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> bool:
    """Whether anything but the rows counted is read in the period of `spec`."""
    elsewhere = [*spec.rows_in, *(r for m in spec.measures for r in m.rows_in)]
    return (
        any(getattr(spec, name) for name in _OF_A_QUESTION)
        or any(getattr(m, name) for m in spec.measures for name in _OF_A_FIGURE)
        or any(getattr(d, name) for d in spec.dimensions for name in _OF_A_BREAKDOWN)
        or any(days_open(r) and not _of_every_day(snapshot, r) for r in elsewhere)
        # The one row kept of each thing, and what a row's thing has elsewhere.
        or any(True for _ in one_rows(spec))
        or any(True for _ in things_asked(spec))
    )


def _of_every_day(snapshot: KnowledgeSnapshot, rows: RowsIn) -> bool:
    """Whether what is asked is which rows of a table others of it name, which is read of every
    one that may name it, whatever the question's days (definition table rows_in.naming)."""
    table = next((t for t in snapshot.tables if t.id == rows.table), None)
    if table is None or rows.subject != table.id or rows.having is not None:
        return False
    return names_another(snapshot, table) is not None
