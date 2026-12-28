"""The columns of a table that name another row of it, measured, to be asked about and told as
those of another table's keys are (keys_held, held_names, interpret.evidence).

A record may say which earlier one it goes back to: the letter it answers, the booking it takes
the place of. No other table is named by it, so the link stage has no pair of tables to find, and
such a column is called by as short a name as any. Its interpreter read one as the number of a
thing of its own, a kind of thing its business never had; the document's rule about records
written again then found no column to tell them by, and every question counted each of them
(2026-12-29: one of six such columns in sixteen businesses, and nine questions of nine).

What the rows hold tells it, without the name. Every value is the key of another row of the table,
an earlier one each time, some rows have none, and the two rows hold the same in a column where
two rows taken otherwise do not. A place in a list, a floor, a quantity or another table's number
may all be among the keys, for lists are numbered from one, but the row that happens to bear that
number is like any row. Where rows are numbered as they come, it is like all those near it in what
comes with them (their day, their branch): so what the two are alike in is held against the row
just before the one named, and against how often the column holds one value. And a number that the
first of several bears as well is the number of them all, a group's: it names a row by itself, and
is no other's.

Each column that its table's profile lets be one is asked of once, by two reads of the columns
compared; none past what a table may be read for this (`MOST_BYTES`). One that is not asked of,
or whose query fails, is told of as it was before: not at all.
"""

import json
import logging
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.keys_held import HeldKeys
from core.analysis.link_columns import Column, candidate_columns
from core.analysis.link_relationships import Relationship
from core.analysis.profile import (
    ColumnProfile,
    TableProfile,
    ident,
    literal,
    no_value_marker,
)
from core.query.join_contract import comparison_supported

log = logging.getLogger(__name__)

# The columns of one table asked of at most, and those two of its rows are compared in.
COLUMNS_A_TABLE = 4
COMPARED = 8
# The most one table is read for each.
MOST_BYTES = 2 * 1024**3
# How many of its rows have to be named, for what they are alike in to say anything.
NAMED_LEAST = 5
# Two rows are alike in a column where this share of the pairs hold the same in it, where no more
# than this share do of a row and the one before the one it names, and where so many of them would
# hold the same by chance this seldom.
ALIKE = 0.95
BESIDE = 0.5
BY_CHANCE = 1e-6
# How many of the columns they are alike in are shown, the most telling first.
ALIKE_SHOWN = 4
# Of a sample's values, those that may look like no key and still leave a column to be asked of:
# the sample shows some of the keys, not the first and the last of them.
UNLIKE = 0.05


class Asked(NamedTuple):
    """A column that may name rows of its table, by its key: the value that stands for none in
    it (None: only an empty one), and the columns the two rows are compared in, each with the
    share of its rows that hold its most frequent value."""

    column: Column
    key: Column
    none: str | None
    compared: list[tuple[str, float]]


def own_rows(
    profiles: Iterable[TableProfile],
    filters: Mapping[str, str],
    query: Callable[[str], QueryResult],
    relationships: Iterable[Relationship] = (),
) -> dict[str, list[HeldKeys]]:
    """Of each table (by its full name) the columns that name another of its rows, in the order
    of the table. `filters`: the partition each is read in, as the link stage reads it. One that
    a join of the table with itself says already is not told again."""
    said = {
        (r.child_table, r.pairs[0].child)
        for r in relationships
        if r.child_table == r.parent_table and r.status == "join" and len(r.pairs) == 1
    }
    to_ask = [
        (profile, asked)
        for profile in profiles
        for asked in _to_ask(profile, {c for t, c in said if t == _name(profile)})
    ]

    def ask(one: tuple[TableProfile, Asked]) -> HeldKeys | None:
        profile, asked = one
        try:
            rows = query(own_rows_sql(profile, asked, filters.get(_name(profile), ""))).rows
        except QueryFailed as error:
            log.warning(
                "own_rows.not_read %s",
                json.dumps({"transient": bool(error.transient), "error": str(error)[:200]}),
            )
            return None
        return _named(profile, asked, [int(v or 0) for v in rows[0]])

    found: dict[str, list[HeldKeys]] = {}
    if not to_ask:
        return found
    with ThreadPoolExecutor(max_workers=6) as pool:
        for (profile, _), held in zip(to_ask, pool.map(ask, to_ask), strict=True):
            if held is not None:
                found.setdefault(_name(profile), []).append(held)
    log.info(
        "own_rows.measured %s",
        json.dumps({"asked": len(to_ask), "named": sum(len(h) for h in found.values())}),
    )
    return found


def with_own_rows(
    held: Mapping[str, Sequence[HeldKeys]], own: Mapping[str, Sequence[HeldKeys]]
) -> dict[str, list[HeldKeys]]:
    """What the columns of each table are asked about: the other tables whose keys they hold, and
    its own rows. One measured to name its own is asked about those alone: what another table's
    keys are is a like number, and its rows were not compared."""
    asked = {}
    for table in {*held, *own}:
        names = {h.column for h in own.get(table, ())}
        others = [h for h in held.get(table, ()) if h.column not in names]
        asked[table] = [*others, *own.get(table, ())]
    return asked


def _name(profile: TableProfile) -> str:
    return f"{profile.database}.{profile.table}"


def _to_ask(profile: TableProfile, said: Collection[str]) -> Iterator[Asked]:
    """The columns of a table that its profile lets name rows of it: of a key's type and look,
    some of whose rows have none."""
    columns = [c for c in candidate_columns([profile]) if not c.days]
    keys = [c for c in columns if c.profile.non_null == c.profile.distinct == profile.sample_rows]
    asked, told = 0, {*said, *(k.name for k in keys)}
    for column in columns:
        if column.name in told or column.distinct < NAMED_LEAST:
            continue
        none = _stands_for_none(column.profile)
        empty = none is not None or column.profile.non_null < profile.sample_rows
        whole = profile.sample_percent >= 100
        key = next((k for k in keys if empty and _may_name(column, k, none, whole)), None)
        if key is None or not (compared := _to_compare(profile, column.name, key.name)):
            continue
        if _bytes(profile, [column.name, key.name, *(n for n, _ in compared)]) > MOST_BYTES:
            log.info("own_rows.too_large %s", json.dumps({"rows": profile.partition_rows}))
            continue
        yield Asked(column, key, none, compared)
        if (asked := asked + 1) == COLUMNS_A_TABLE:
            return


def _stands_for_none(column: ColumnProfile) -> str | None:
    """The value a column says "none" by, where one does: what no other of its values looks
    like (profile.no_value_marker), or the zero of a column of numbers."""
    if not _is_number(column.type):
        marked = no_value_marker(column)
        return marked.value if marked is not None else None
    return "0" if any(v.value == "0" for v in [*column.values, *column.frequent]) else None


def _is_number(kind: str) -> bool:
    return not kind.lower().startswith(("string", "varchar", "char"))


def _may_name(column: Column, key: Column, none: str | None, whole: bool) -> bool:
    """Whether the values a column's sample shows could be keys: one of them where every key is
    known (`whole`: the sample is the table), else a number between the least and the greatest
    shown of them, or a text that looks as one of them does."""
    if not comparison_supported(column.profile.type, key.profile.type):
        return False
    values = {v.value for v in column.profile.values if v.value != none}
    keys = {v.value for v in key.profile.values}
    if whole and key.profile.values_complete:
        return values <= keys
    if _is_number(key.profile.type):
        numbers = [int(k) for k in keys]
        unlike = sum(not min(numbers) <= int(v) <= max(numbers) for v in values)
    else:
        looks = {_looks(k) for k in keys}
        unlike = sum(_looks(v) not in looks for v in values)
    return unlike <= max(1, UNLIKE * len(values))


def _looks(value: str) -> str:
    return re.sub(r"[^\W\d_]", "a", re.sub(r"\d", "9", value))


def _to_compare(profile: TableProfile, *but: str) -> list[tuple[str, float]]:
    """The columns two rows of a table may tell by that they are of one thing, the most telling
    first: none that each row has its own value of, nor one that most of them hold alike."""
    found = []
    for column in profile.columns:
        if column.name in but or column.json_fields or column.distinct < 2:
            continue
        most = max((v.count for v in [*column.values, *column.frequent]), default=0)
        share = most / column.non_null if column.non_null else 1.0
        if column.distinct < column.non_null and share <= BESIDE:
            found.append((column.name, share))
    return sorted(found, key=lambda c: (c[1], c[0]))[:COMPARED]


def _bytes(profile: TableProfile, columns: Sequence[str]) -> int:
    """What two reads of some columns of a table's partition come to, 0 where its size is not
    known."""
    if known := profile.column_bytes:
        return 2 * sum(known.get(name, 0) for name in columns)
    return 2 * (profile.partition_bytes or 0)


def own_rows_sql(profile: TableProfile, asked: Asked, where: str) -> str:
    """One row: how many rows have a value of the column; how many rows that makes joined to the
    row each names, how many different ones they name, and how many of them an earlier one; and of
    each column compared, how many pairs hold the same and how many hold any, then as many of a
    row and the one before the one it names."""
    source = f"{ident(profile.database)}.{ident(profile.table)}{where}"
    key, value = ident(asked.key.name), ident(asked.column.name)
    # Keys written without zeros before them (M9, M10) are in the order of their numbers.
    order, earlier = "k", "p.k < x.k"
    if text := not _is_number(asked.key.profile.type):
        order = "length(k), k"
        earlier = f"length(p.k) < length(x.k) OR (length(p.k) = length(x.k) AND {earlier})"
    if asked.none is not None:
        value = f"NULLIF({value}, {literal(asked.none) if text else asked.none})"
    over = range(len(asked.compared))
    read = "".join(f", {ident(name)} AS d{i}" for i, (name, _) in enumerate(asked.compared))
    before = "".join(f", lag(d{i}) OVER (ORDER BY {order}) AS b{i}" for i in over)
    counted = "".join(
        f", count_if({of}{i} = x.d{i}), count_if({of}{i} IS NOT NULL AND x.d{i} IS NOT NULL)"
        for i in over
        for of in ("p.d", "p.b")
    )
    return (
        "SELECT count(DISTINCT x.k), count(*), count(DISTINCT p.k), "
        f"count_if({earlier}){counted} "
        f"FROM (SELECT {key} AS k, {value} AS v{read} FROM {source}) x LEFT JOIN "
        f"(SELECT *{before} FROM (SELECT {key} AS k{read} FROM {source})) p ON p.k = x.v "
        "WHERE x.v IS NOT NULL"
    )


def _named(profile: TableProfile, asked: Asked, counted: list[int]) -> HeldKeys | None:
    """The column as it is told of, where its rows bear out that it names others of them
    (module doc)."""
    rows, joined, named, earlier, *of = counted
    if not rows == joined == earlier or named < NAMED_LEAST:
        return None
    alike = []
    for i, (name, most) in enumerate(asked.compared):
        same, both, near, beside = of[4 * i : 4 * i + 4]
        chance = max(most, near / beside if beside else 1.0)
        if (
            2 * both >= rows
            and same >= ALIKE * both
            and chance <= BESIDE
            and chance**same <= BY_CHANCE
        ):
            alike.append((chance, name))
    if not alike:
        return None
    return HeldKeys(
        column=asked.column.name,
        table=_name(profile),
        key=asked.key.name,
        found=1.0,
        keys=profile.partition_rows or profile.sample_rows,
        values=named,
        rows=rows,
        alike=[name for _, name in sorted(alike)][:ALIKE_SHOWN],
    )


def as_told(held: HeldKeys) -> dict[str, Any]:
    """What a model reads of one."""
    return {
        "key": held.key,
        "rows_of_the_table": held.keys,
        "rows_with_a_value": held.rows,
        "rows_named": held.values,
        "alike": held.alike,
    }
