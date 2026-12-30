"""A date chosen among several a row holds, as one column of its table, for the QuerySpec path
(definition table date.chosen).

What a row is counted by is not always one column of it. A delivery is due on the day it was put
off to, where it was put off, and else on the day it was promised for; a claim is of the later of
the day it was made and the day it was completed. How long it is between two dates says so already
(spec.Moment); a period, a bucket of time and a condition name a column. So each choice among
dates of a table is a column of it too, `first_of(put_off_to,promised_for)`: the first of them, in
that order, that has a value. `latest_of` and `earliest_of` are the latest and the earliest of
them, of no value where one of them has none.

They are in no catalog and no stored knowledge, as the parts of a date are (date_parts.py): a spec
that names one is compiled over a view of the knowledge that holds it (with_chosen), so a person
kept from one of the columns has no choice among them. Nor is one a date of its table where no one
names it: what a table's rows are counted by, unsaid, is among the dates it holds.

It is a time where each of them is of one TIMESTAMP type, and a day where any is not.
"""

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from core.knowledge.json_columns import FieldColumn, own_columns
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import date_form, is_time

# How one is chosen, and its name in each language ({among}: the dates' own, in order).
CHOICES: Mapping[str, Mapping[str, str]] = {
    "first_of": {
        "ko": "{among} 중 값이 있는 첫 번째",
        "en": "the first of {among} that has a value",
        "ja": "{among}のうち値がある最初のもの",
    },
    "latest_of": {
        "ko": "{among} 중 가장 늦은 것",
        "en": "the latest of {among}",
        "ja": "{among}のうち最も遅いもの",
    },
    "earliest_of": {
        "ko": "{among} 중 가장 이른 것",
        "en": "the earliest of {among}",
        "ja": "{among}のうち最も早いもの",
    },
}
MOST = 8  # the dates one is chosen among, as many as a moment is (spec.MOMENTS)

_WRITTEN = re.compile(rf"\s*({'|'.join(CHOICES)})\s*\(([^()]*)\)\s*")


class ChosenColumn(FieldColumn):
    """A date chosen among others in a question's view of the knowledge: no column of its source
    (json_columns.own_columns leaves it out)."""


@dataclass(frozen=True)
class Chosen:
    """How a date is chosen (a key of CHOICES), and among which columns."""

    kind: str
    among: tuple[str, ...]

    @property
    def name(self) -> str:
        """Its column's name. Which comes first is of `first_of` alone: of the others one order
        is written, so that one choice has one name."""
        among = self.among if self.kind == "first_of" else tuple(sorted(self.among))
        return f"{self.kind}({','.join(among)})"


def split(name: str) -> Chosen | None:
    """The choice a column's name writes; None for any other name."""
    if (found := _WRITTEN.fullmatch(name)) is None:
        return None
    among = tuple(part.strip() for part in found[2].split(","))
    if not (2 <= len(among) <= MOST and all(among) and len({*among}) == len(among)):
        return None
    return Chosen(found[1], among)


def as_named(name: str) -> str:
    """A column's name as the view has it: a choice written with blanks, or its dates in another
    order where none is meant, by its one name."""
    chosen = split(name) if "(" in name else None
    return chosen.name if chosen is not None else name


def among_of(table: TableKnowledge, name: str) -> tuple[Chosen, list[ColumnKnowledge]] | None:
    """The choice that `name` is of the dates of `table`, and their columns in its order; None for
    a name the table holds itself, and for one of what are not all dates it holds."""
    if (chosen := split(name)) is None or name in (own := own_columns(table)):
        return None
    if not {*chosen.among} <= {*own}:
        return None
    columns = {c.name: c for c in table.columns}
    among = [columns[of] for of in chosen.among]
    return (chosen, among) if all(_read_as_day(table, c) for c in among) else None


def _read_as_day(table: TableKnowledge, column: ColumnKnowledge) -> bool:
    """Whether a day can be read of a column: a date, a time, or a text of one that writes it in
    a form that is read."""
    kind = column.type.lower()
    dated = kind.startswith(("date", "timestamp"))
    return dated or (is_time(column) and date_form(table, column) is not None)


def chosen_column(
    chosen: Chosen, among: list[ColumnKnowledge], language: str = "ko"
) -> ChosenColumn:
    """A choice among dates as a column: a time where all are of one TIMESTAMP type, else a day."""
    said = CHOICES[chosen.kind]
    [kind, *others] = {c.type.lower() for c in among}
    return ChosenColumn(
        name=chosen.name,
        type=kind if kind.startswith("timestamp") and not others else "date",
        label=said.get(language, said["ko"]).format(
            among=", ".join(c.label or c.name for c in among)
        ),
        role="time",
    )


def with_chosen(
    snapshot: KnowledgeSnapshot, names: Collection[str], language: str = "ko"
) -> KnowledgeSnapshot:
    """The knowledge with the choices among dates that `names` write as columns of every table that
    holds those dates, after its own, and none that another question named; itself where that is
    what it is."""
    asked = sorted({chosen.name for n in names if (chosen := split(n)) is not None})
    tables, changed = [], False
    for table in snapshot.tables:
        kept = [c for c in table.columns if not isinstance(c, ChosenColumn) or c.name in asked]
        held = {c.name for c in kept}
        added = [
            chosen_column(*found, language)
            for name in asked
            if name not in held and (found := among_of(table, name)) is not None
        ]
        same = not added and len(kept) == len(table.columns)
        changed = changed or not same
        tables.append(table if same else table.model_copy(update={"columns": [*kept, *added]}))
    return snapshot.model_copy(update={"tables": tables}) if changed else snapshot
