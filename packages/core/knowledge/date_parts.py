"""The parts of a date as columns of its table, for the QuerySpec path (definition table
date.part).

A question asks of days and hours by their parts: the first of every month, Saturdays, from ten
at night until six, two dates of one month. A spec names columns, so each date or time column of
a table has some more, `<column>.<part>`, as a JSON column's fields are columns of their table
(json_columns.py): a condition, a breakdown, a count of different values or two columns compared
names one as it names any column, and the compiler reads it from the date's own column. They are
in no catalog and no stored knowledge: a spec that names one is compiled over a view of the
knowledge that holds it (with_parts), so a person kept from the date's column has no part of it.

The day is the one the column's time buckets are of, as its rows write it. An hour is one of a
column that writes a time of day and says no zone: `22:15` stored as UTC's is no hour of the
people the row is about (says_zone).
"""

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from core.knowledge.json_columns import FieldColumn, own_columns
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import date_form


@dataclass(frozen=True)
class DatePart:
    """One part: what it can be (a number from `least` to `most`, or a text of one `form`) and
    its name in each language ({of}: the date's own)."""

    name: str
    said: Mapping[str, str]
    least: int = 0
    most: int = 0
    form: str = ""  # a text's, as a person writes it
    of_time: bool = False  # of the time of day; else it tells days apart

    @property
    def number(self) -> bool:
        return not self.form

    @property
    def can_be(self) -> str:
        """What it can be, as a refusal says it."""
        return self.form or f"{self.least}~{self.most}"

    def holds(self, written: str) -> bool:
        """Whether a value a condition writes is one it can be."""
        if self.number:
            whole = re.fullmatch(r"\s*[+-]?\d+(?:\.0*)?\s*", written)
            return whole is not None and self.least <= float(written) <= self.most
        if not re.fullmatch(_FORMS[self.name], written):
            return False
        if self.name != "date":
            return True
        try:
            date.fromisoformat(written)
        except ValueError:
            return False
        return True


_FORMS = {
    "date": r"\d{4}-\d{2}-\d{2}",
    "year_month": r"\d{4}-(?:0[1-9]|1[0-2])",
    "time_of_day": r"(?:[01]\d|2[0-3]):[0-5]\d",
}

PARTS: dict[str, DatePart] = {
    p.name: p
    for p in (
        DatePart(
            "date",
            {"ko": "{of}의 날짜", "en": "{of} (date)", "ja": "{of}の日付"},
            form="YYYY-MM-DD",
        ),
        DatePart(
            "year_month",
            {"ko": "{of}의 연월", "en": "{of} (year and month)", "ja": "{of}の年月"},
            form="YYYY-MM",
        ),
        DatePart("year", {"ko": "{of}의 연도", "en": "{of} (year)", "ja": "{of}の年"}, 1, 9999),
        DatePart(
            "quarter_of_year",
            {"ko": "{of}의 분기", "en": "{of} (quarter)", "ja": "{of}の四半期"},
            1,
            4,
        ),
        DatePart(
            "month_of_year",
            {"ko": "{of}의 월", "en": "{of} (month of the year)", "ja": "{of}の月"},
            1,
            12,
        ),
        DatePart(
            "day_of_month",
            {"ko": "{of}의 일", "en": "{of} (day of the month)", "ja": "{of}の日"},
            1,
            31,
        ),
        DatePart(
            "days_left_in_month",
            {
                "ko": "{of}부터 말일까지 남은 날수",
                "en": "{of} (days left in the month)",
                "ja": "{of}から月末までの残り日数",
            },
            0,
            30,
        ),
        DatePart(
            "day_of_week",
            {
                "ko": "{of}의 요일(월요일 1~일요일 7)",
                "en": "{of} (day of the week, Monday 1 to Sunday 7)",
                "ja": "{of}の曜日(月曜日1~日曜日7)",
            },
            1,
            7,
        ),
        DatePart(
            "hour_of_day",
            {"ko": "{of}의 시(0~23)", "en": "{of} (hour, 0 to 23)", "ja": "{of}の時(0~23)"},
            0,
            23,
            of_time=True,
        ),
        DatePart(
            "time_of_day",
            {"ko": "{of}의 시각", "en": "{of} (time of day)", "ja": "{of}の時刻"},
            form="HH:MM",
            of_time=True,
        ),
    )
}

# A time that ends with the zone it is of: UTC's Z, or an offset.
_ZONED = re.compile(r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|UTC|[+-]\d{2}(?::?\d{2})?)$", re.I)


class PartColumn(FieldColumn):
    """A part of a date in a question's view of the knowledge: no column of its source
    (json_columns.own_columns leaves it out)."""


def split(name: str) -> tuple[str, DatePart] | None:
    """The column and the part a name writes, `<column>.<part>`; None for any other."""
    of, dot, part = name.rpartition(".")
    return (of, PARTS[part]) if dot and of and part in PARTS else None


def says_zone(table: TableKnowledge, column: ColumnKnowledge) -> bool:
    """Whether the times a column writes say the zone they are of, by its type or by any of the
    values it was seen to hold."""
    if column.type.lower().startswith("timestamp"):
        return "zone" in column.type.lower()
    newest = table.latest_partition.get(column.name)
    return any(_ZONED.search(v) for v in ([newest] if newest else column.values) if v)


def writes_time(table: TableKnowledge, column: ColumnKnowledge) -> bool:
    """Whether a column was measured to write a time of day."""
    kind = column.type.lower()
    return kind.startswith("timestamp") or date_form(table, column) in ("iso_time", "compact_time")


def part_of(table: TableKnowledge, name: str) -> tuple[ColumnKnowledge, DatePart] | None:
    """The date's column of `table` and the part of it that `name` is; None for a name the table
    holds itself, and for one that is none of a date it holds (an hour of a day)."""
    if (found := split(name)) is None:
        return None
    of, part = found
    if name in (own := own_columns(table)) or of not in own:
        return None
    column = next(c for c in table.columns if c.name == of)
    dated = column.type.lower().startswith(("date", "timestamp"))
    if not dated and date_form(table, column) is None:
        return None  # no date, or days written in a form no bucket reads
    if part.of_time and not writes_time(table, column):
        return None
    return column, part


def own_name(table: TableKnowledge, name: str) -> str:
    """The column of `table` that `name` is read from: of a part of a date, the date's own."""
    found = part_of(table, name)
    return found[0].name if found is not None else name


def own_places(
    snapshot: KnowledgeSnapshot, places: Iterable[tuple[str, str]]
) -> set[tuple[str, str]]:
    """The columns these are read from, each by its table and name (own_name): what is known of
    a date, and who may see it, is of every part of it."""
    tables = {t.id: t for t in snapshot.tables}
    return {(of, own_name(tables[of], name) if of in tables else name) for of, name in places}


def part_column(column: ColumnKnowledge, part: DatePart, language: str = "ko") -> PartColumn:
    """A part of a date's column as a column: a number of whole ones, or a text."""
    said = part.said.get(language, part.said["ko"])
    return PartColumn(
        name=f"{column.name}.{part.name}",
        type="bigint" if part.number else "varchar",
        label=said.format(of=column.label or column.name),
        role="dimension",
    )


def with_parts(
    snapshot: KnowledgeSnapshot, names: Collection[str], language: str = "ko"
) -> KnowledgeSnapshot:
    """The knowledge with the parts of dates among `names` as columns of every table that has
    such a date, after its own; itself where it has none of them."""
    asked = sorted({n for n in names if split(n) is not None})
    if not asked:
        return snapshot
    tables, changed = [], False
    for table in snapshot.tables:
        held = {c.name for c in table.columns}
        added = [
            part_column(*found, language)
            for name in asked
            if name not in held and (found := part_of(table, name)) is not None
        ]
        changed = changed or bool(added)
        tables.append(
            table.model_copy(update={"columns": [*table.columns, *added]}) if added else table
        )
    return snapshot.model_copy(update={"tables": tables}) if changed else snapshot
