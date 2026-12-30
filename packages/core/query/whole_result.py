"""What each column an answer shows is, among those its SQL returns.

An answer keeps its first rows (spec.ROWS_SHOWN). Its SQL read again without the screen's cap
returns all of them, but as the engine does: the plan's own names (d0, m0), a code alone, a group
of no value blank. What the person saw was laid out of those once (answer._render, shown_values,
key_names). Here every row is laid out so again, from the answer as it was stored: each shown
column is one the SQL returns, or the name its value has in the knowledge or in a table of names.

It is held to the names the shown rows have, before any query runs, and what is not certain is
refused (Unproved), never guessed: all the rows under another column's title would be believed."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import NoReturn

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import Answer
from core.query.column_schema import Role, read_schema
from core.query.exact_numbers import as_short_decimal, column_types, shown_in_double
from core.query.key_names import _origins, name_of
from core.query.plan.resolve_fields import naming_domain
from core.query.shown_values import NO_VALUE, _groups, column_labels, headers_beside
from core.query.spec import Dimension
from core.sqltree import DIALECT


class Unproved(ValueError):
    """The columns shown are not proved to be those the SQL returns."""


@dataclass(frozen=True)
class Named:
    """The names of a key, in the table that names it (key_names.name_of)."""

    table: str
    key: str
    name: str


@dataclass(frozen=True)
class ShownColumn:
    """One column as it is shown, read from a row the SQL returned."""

    # The column it reads, by its place in the row.
    source: int
    # A group's value: a group of no value is said, never blank.
    group: bool = False
    # A DOUBLE made of exact numbers: the decimal it stands for (exact_numbers).
    short: bool = False
    # The name of that column's value instead of the value itself: as the knowledge has it, or
    # to be read of a table first (named_by, then `naming`).
    names: Mapping[str, str] | None = None
    named_by: Named | None = None

    def naming(self, names: Mapping[str, str]) -> ShownColumn:
        """This column with the names its table of names was read to hold."""
        return replace(self, names=names, named_by=None)

    def of(self, row: Sequence[str | None]) -> str | None:
        value = row[self.source]
        if self.short and value is not None:
            value = str(as_short_decimal(value))
        if self.names is not None:
            return self.names.get(value or "")
        return NO_VALUE if self.group and not value else value


@dataclass(frozen=True)
class _Waiting:
    """A column the SQL returns, not met among those shown yet."""

    source: int
    headers: tuple[str, ...]
    role: Role
    dimension: int | None


def returned_by(sql: str) -> list[str] | None:
    """The names of the columns `sql` returns, in order, where it says them all; an outermost
    SELECT * of one query, that query's (the plan orders a page it already chose so)."""
    try:
        query = sqlglot.parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        return None
    while isinstance(query, exp.Select) and query.is_star:
        source = query.args.get("from_")
        inner = source.this if source is not None else None
        if (
            len(query.expressions) != 1
            or not isinstance(inner, exp.Subquery)
            or query.args.get("joins")
            or inner.alias_column_names
        ):
            return None
        query = inner.this
    if not isinstance(query, exp.Query):
        return None
    names = list(query.named_selects)
    return names if names and all(names) and "*" not in names else None


def shown_columns(
    answer: Answer, snapshot: KnowledgeSnapshot, returned: Sequence[str]
) -> tuple[ShownColumn, ...]:
    """Each column of `answer`, read from the columns its SQL returns (`returned`, their names in
    order: returned_by, then as the engine says them). `snapshot`: the knowledge it was answered
    with, as its reader sees it, whose names of codes it shows. Raises Unproved."""
    if answer.engine == "queryspec":
        found = _planned(answer, snapshot, returned)
    else:
        found = _written(answer, snapshot, returned)
    _named_as_shown(answer, found)
    return tuple(found)


def _unproved(why: str) -> NoReturn:
    raise Unproved(why)


# The plan's names for a result's own columns (plan/single.grain_keys): a breakdown's value, which
# identifier it is, its name; a figure. After them come those carried beside the rows, for a note or
# to tell the rows apart (plan.answer_rows): of no breakdown or figure of the spec, shown to no one.
_OWN = re.compile(r"(?P<of>[dm])(?P<index>\d+)(?:_(?P<beside>kind|name))?")


def _planned(
    answer: Answer, snapshot: KnowledgeSnapshot, returned: Sequence[str]
) -> list[ShownColumn]:
    spec = answer.spec
    if spec is None:
        _unproved("no spec")
    waiting: list[_Waiting] = []
    joined: set[int] = set()
    carried = False
    for source, name in enumerate(returned):
        own = _OWN.fullmatch(name.casefold())
        index = int(own["index"]) if own is not None else 0
        if own is None or index >= len(spec.measures if own["of"] == "m" else spec.dimensions):
            carried = True
            continue
        if carried:
            _unproved("a column of the answer's after those carried")
        if own["of"] == "m":
            waiting.append(_Waiting(source, (spec.measures[index].label,), "measure", None))
            continue
        label = spec.dimensions[index].label
        if own["beside"] == "name":
            joined.add(index)
            waiting.append(
                _Waiting(source, headers_beside("name", label), "dimension_label", index)
            )
        elif own["beside"] == "kind":
            waiting.append(
                _Waiting(source, headers_beside("identifier", label), "dimension_kind", index)
            )
        else:
            waiting.append(_Waiting(source, (label,), "dimension", index))
    doubles = shown_in_double(answer.sql, column_types(snapshot))
    schema = read_schema(answer.columns, answer.column_schema)
    found: list[ShownColumn] = []
    # The breakdown whose columns are being read: its place in the spec, and its value's column.
    beside: tuple[int, int] | None = None
    for place, header in enumerate(answer.columns):
        role = schema.columns[place].role if schema is not None else "unknown"
        following = waiting[0] if waiting else None
        own_column = (
            following is not None
            and header in following.headers
            and role in (following.role, "unknown")
        )
        names: Mapping[str, str] = {}
        if (
            beside is not None
            and beside[0] not in joined
            and role in ("dimension_label", "unknown")
            and header in headers_beside("name", spec.dimensions[beside[0]].label)
        ):
            names = _code_names(snapshot, spec.dimensions[beside[0]])
        if own_column and names:
            _unproved("two columns of one title")
        if own_column and following is not None:
            waiting.pop(0)
            value = following.role == "dimension"
            short = following.source in doubles and _shown_short(answer, place)
            found.append(ShownColumn(following.source, group=value, short=short))
            if following.dimension is None:
                beside = None
            elif value:
                beside = (following.dimension, following.source)
        elif names and beside is not None:
            found.append(ShownColumn(beside[1], names=names))
            beside = None
        else:
            _unproved("a column the SQL does not return")
    if waiting:
        _unproved("a column the answer does not show")
    return found


def _shown_short(answer: Answer, place: int) -> bool:
    """Whether the column's shown values are the short decimals their doubles stand for: no digit
    more, as an answer kept before they were read back has."""
    return all(
        row[place] is None or as_short_decimal(row[place]) == row[place] for row in answer.rows
    )


def _code_names(snapshot: KnowledgeSnapshot, dimension: Dimension) -> Mapping[str, str]:
    """The names an answer shows beside a breakdown's codes (answer._layout): its code list's
    where that names them, else its column's own labels."""
    table = next((t for t in snapshot.tables if t.id == dimension.table), None)
    column = (
        next((c for c in table.columns if c.name == dimension.column), None)
        if table is not None
        else None
    )
    if column is None:
        return {}
    if naming_domain(snapshot, column.code_domain):
        return next(d.values for d in snapshot.code_domains if d.id == column.code_domain)
    return column_labels(snapshot, dimension.table, dimension.column or "")


def _written(
    answer: Answer, snapshot: KnowledgeSnapshot, returned: Sequence[str]
) -> list[ShownColumn]:
    """A later path's columns are its SQL's, by the names it gave them; a code's label
    (shown_values.shown) or a key's name (key_names.named_keys) was put beside some."""
    added = len(answer.columns) - len(returned)
    titles = [c.casefold() for c in answer.columns]
    if added < 0 or (added and len(set(titles)) != len(titles)):
        _unproved("columns the answer does not show, or two of one title")
    groups = _groups(answer.sql, snapshot)
    origins = _origins(snapshot, answer.sql) if added else []
    waiting = list(enumerate(returned))
    found: list[ShownColumn] = []
    before: int | None = None
    for header in answer.columns:
        if waiting and header.casefold() == waiting[0][1].casefold():
            before, _ = waiting.pop(0)
            found.append(ShownColumn(before, group=before in groups))
            continue
        if before is None:
            _unproved("a column the SQL does not return")
        origin = groups.get(before)
        labels = column_labels(snapshot, *origin) if origin is not None else {}
        if labels and header in headers_beside("name", answer.columns[len(found) - 1]):
            # A group of no value has no label, though one be said of the empty text.
            named = {code: label for code, label in labels.items() if code}
            found.append(ShownColumn(before, names=named))
        elif (key := _key_named(snapshot, origins, before, header)) is not None:
            found.append(ShownColumn(before, named_by=key))
        else:
            _unproved("a column the SQL does not return")
        before = None
    if waiting:
        _unproved("a column the answer does not show")
    return found


def _key_named(
    snapshot: KnowledgeSnapshot,
    origins: Sequence[tuple[str, str] | None],
    source: int,
    header: str,
) -> Named | None:
    """The table whose names are shown under `header` beside the key that `source` reads."""
    origin = origins[source] if source < len(origins) else None
    named = name_of(snapshot, *origin) if origin is not None else None
    if named is None:
        return None
    column = next((c for c in snapshot.table(named[0]).columns if c.name == named[2]), None)
    return Named(*named) if column is not None and header == (column.label or column.name) else None


def _named_as_shown(answer: Answer, columns: Sequence[ShownColumn]) -> None:
    """The knowledge names each value the shown rows hold as they show it: a code named otherwise
    since, or by a document read no more, is not this answer's table."""
    values = {c.source: i for i, c in enumerate(columns) if c.names is None and c.named_by is None}
    for place, column in enumerate(columns):
        if column.names is None:
            continue
        beside = values[column.source]
        for row in answer.rows:
            value = row[beside]
            if column.names.get("" if value in (None, NO_VALUE) else value) != row[place]:
                _unproved("a code named otherwise")
