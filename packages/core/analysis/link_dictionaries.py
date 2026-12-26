"""Small reference tables read whole (part of link): which are code dictionaries, and the
child domains that are the codes of one group of a dictionary, joined with that group as
a condition.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.link_columns import (
    DATE_SHARE,
    UNIQUE_SHARE,
    Column,
    DefinedValues,
    Markers,
    _key_like,
    dated_share,
    no_value,
)
from core.analysis.link_dates import _day, date_key
from core.analysis.link_relationships import (
    PARTIAL_CONTAINMENT,
    Condition,
    Evidence,
    Pair,
    Relationship,
)
from core.analysis.link_sketches import identifier_like
from core.analysis.profile import ColumnProfile, TableProfile, ident
from core.sources.json_files import SYSTEM
from core.stats import wilson

# A column of numbers held alike by two groups of a dictionary (10001 is a code of many):
# which group's codes they are is not measured, so the column takes no domain (scoped_
# candidates), said beside the link stage's result.
DOMAIN_AMBIGUOUS = "link.domain_ambiguous"

DICTIONARY_MAX_ROWS = 20_000
# The share of a dictionary's groups (of two rows or more) the key must be unique in for
# the column to be one of groups (group_of).
GROUPED_SHARE = 0.5
# Of the child's values a table holds in any row, the share one group of it must hold for
# them to be that group's codes (group_of). A table of records splits the keys it names
# over its groups as its rows fall (a trader's orders: a third of the traders have a market
# order, a third a limit one): a group holding a third of them is a part of the
# records, and a join within it would drop the rest.
GROUP_HOLDS = 0.9
DICTIONARY_MAX_SCOPE = 500


def is_reference(table: TableProfile) -> bool:
    """Small tables read whole (no date pinned): code dictionaries and reference masters."""
    return (
        table.status in {"profiled", "partial"}
        and (table.partition is None or not table.partition.temporal_keys)
        and table.partition_rows is not None
        and 0 < table.partition_rows <= DICTIONARY_MAX_ROWS
    )


# A day's copy is loaded within minutes; the rows of a log happened across the day.
LOG_SPAN = timedelta(hours=1)
_STAMP = re.compile(r"^(\d{4})-?(\d{2})-?(\d{2})[ T](\d{2}):(\d{2})")


def _stamp(value: str) -> datetime | None:
    found = _STAMP.match(value)
    if not found:
        return None
    try:
        year, month, day, hour, minute = (int(g) for g in found.groups())
        return datetime(year, month, day, hour, minute)
    except ValueError:
        return None


def logs_its_day(table: TableProfile) -> bool:
    """A dated table whose rows are stamped across the day it holds is a log of that
    day's events. A dimension reloaded daily carries dates from its history, and load
    stamps a few minutes apart."""
    key = date_key(table)
    if key is None:
        return False
    day = _day(key[1])
    assert day is not None
    for column in table.columns:
        if column.name == key[0] or not column.values:
            continue
        stamps = [_stamp(v.value) for v in column.values]
        if None in stamps:
            continue
        times = [t for t in stamps if t is not None]
        on_day = all(abs((t.date() - day).days) <= 1 for t in times)
        if on_day and max(times) - min(times) >= LOG_SPAN:
            return True
    return False


# A table of events (orders, stock movements) is no dictionary of codes however few its
# rows: its rows are each of their own moment. Read from its profile: EVENT_ROWS rows or
# more, and a column of dates or times holding EVENT_MOMENTS distinct ones and a moment
# for every few rows (EVENT_MOMENT_SHARE: an order's lines share its moment), the row
# per moment of a log. A code list loaded at once, or dated by when each code applies
# (valid_from, an effective date: a few codes a day), is no log of them. Else a purchase
# order's lines, 6,000 rows, read as a dictionary whose line 1 numbers the orders: a
# movement's quantity becomes an order's code.
EVENT_ROWS = 1_000
EVENT_MOMENTS = 100
EVENT_MOMENT_SHARE = 0.25

# When a row applies, not when it happened: a code's validity or effective date.
_APPLIES = re.compile(
    r"(?:^|_)(?:valid|validity|effective|eff|apply|applied|appl|expir(?:y|es|ed)?)(?:_|$)"
    r"|적용|유효"
)


def applies_date(name: str) -> bool:
    return bool(_APPLIES.search(_snake(name)))


def _dated(column: ColumnProfile) -> bool:
    kind = column.type.lower()
    return kind.startswith(("date", "timestamp")) or dated_share(column) >= DATE_SHARE


# A row's own bookkeeping, not what it records: when it was written or last changed
# (created_at, upd_dttm, reg_dt, lastModified). A code list edited row by row stamps
# each row so.
_AUDIT = re.compile(
    r"(?:^|_)(?:create[sd]?|creation|update[sd]?|modif(?:y|ied)|mod|upd|reg|regist(?:er(?:ed)?)?"
    r"|ins(?:ert(?:ed)?)?|last_?(?:modified|updated|changed)|load(?:ed)?|etl|chg|change[sd]?)"
    r"_?(?:at|on|by_?dt|dt|dttm|date|datetime|time|ts|tm|timestamp|ymd|ymdhms)?$"
)


def _snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def audit_stamp(name: str) -> bool:
    return bool(_AUDIT.search(_snake(name)))


def _code_like(column: ColumnProfile) -> bool:
    """A key-like column whose values repeat across the rows: codes of several groups."""
    return (
        _key_like(column)
        and not _dated(column)
        and 2 <= column.distinct < UNIQUE_SHARE * column.non_null
    )


def records_events(table: TableProfile) -> bool:
    """Whether the table's rows are events, each of its own moment (EVENT_ROWS): a column
    of many moments, other than an audit stamp (created_at) of a table holding codes
    (a common code list of 5,000 rows edited one row at a time is still a list) or a
    date the row applies from (valid_from, effective_date)."""
    if (table.partition_rows or 0) < EVENT_ROWS:
        return False
    codes = any(_code_like(c) for c in table.columns)
    return any(
        _dated(c)
        and c.distinct >= max(EVENT_MOMENTS, EVENT_MOMENT_SHARE * c.non_null)
        and not (codes and audit_stamp(c.name))
        and not applies_date(c.name)
        for c in table.columns
    )


def keyed_by_identifiers(table: TableProfile) -> bool:
    """Whether a column of the table holds a value of its own on every row, each an
    identifier (link_sketches.identifier_like: a UUID, a long token): its rows are
    entities (patients, providers, payers), not codes, however few. A key the JSON
    importer writes into every row (json_files.SYSTEM: _record_id, _parent_id) is
    unique and token-like by construction, and says nothing of what the rows are: a
    4-row code list read from JSON carries one too."""
    return any(
        c.name.lower() not in SYSTEM
        and c.non_null > 0
        and c.distinct >= UNIQUE_SHARE * c.non_null
        and c.values
        and all(identifier_like(v.value) for v in c.values)
        for c in table.columns
    )


def is_dictionary(table: TableProfile) -> bool:
    """Small enough to read whole for code groups: its newest partition, when it has
    dated partitions (a dimension reloaded every day is a dictionary too; a small log of
    one day's events is not), and not a table of events (records_events). A table of
    entities keyed by identifiers (keyed_by_identifiers) is read too, its groups held to
    whole_scopes: a code table under a surrogate id is a code table."""
    return (
        table.status in {"profiled", "partial"}
        and table.partition_rows is not None
        and 0 < table.partition_rows <= DICTIONARY_MAX_ROWS
        and not logs_its_day(table)
        and not records_events(table)
    )


# The share of a table of entities' rows a scope's groups of two codes or more must
# hold (whole_scopes): a column of values one row each is no split into lists.
LISTED_SHARE = 0.9


def whole_scopes(table: TableProfile) -> bool:
    """Whether a scope of the table's groups must split all of it into lists of codes
    (split_into_lists): so for a table keyed by identifiers of its own
    (keyed_by_identifiers). Its rows are entities, and a column unique among some of
    them is an attribute, not a code (a tenant's id among its PRIMARY admins, one admin
    each, beside its SECONDARY ones, many; a provider's gender among the two of 125
    encounters). A code table under a surrogate id (a UUID, a document
    store's ObjectId beside group, code and label) is split so by its group."""
    return keyed_by_identifiers(table)


def split_into_lists(sizes: Iterable[int], repeated: bool) -> bool:
    """Whether a scope's groups, of `sizes` codes each, split a table into lists: no code
    `repeated` within a group, and LISTED_SHARE of the rows in groups of two codes or
    more (not a column of one value per row or so: a profile's name, a count of 5)."""
    sizes = list(sizes)
    total = sum(sizes)
    return not repeated and total > 0 and sum(n for n in sizes if n >= 2) >= LISTED_SHARE * total


def _scope_like(column: ColumnProfile) -> bool:
    """A column a dictionary's groups may be scoped by: key-like codes, not a count or an
    amount (a provider's number of encounters is no group of codes), nor a column an
    importer wrote (core.sources.json_files.SYSTEM: a parent record's key, a position in
    its array, is no group of codes; one record's array is no code list)."""
    return (
        2 <= column.distinct <= DICTIONARY_MAX_SCOPE
        and column.name not in SYSTEM
        and _key_like(column)
        and not measure_named(column.name)
        and not counts_quantities([v.value for v in column.values])
    )


def dictionary_tables(profiles: Iterable[TableProfile]) -> list[TableProfile]:
    return [p for p in profiles if is_dictionary(p)]


# Numbers this short fit inside any sequence of numeric codes: sharing them binds nothing.
# Longer ones (2000001) are identifiers like any other.
SHORT_NUMBER_DIGITS = 3


def short_numbers(values: Iterable[str]) -> bool:
    return all(
        v.lstrip("-").isdigit() and len(v.lstrip("-")) <= SHORT_NUMBER_DIGITS for v in values
    )


# A column named for an amount or a count: never codes, whatever its table holds.
_MEASURE = re.compile(
    r"(?:^|_)(?:qty|quantity|quantities|amount|amt|count|cnt|price|cost|sum|total)(?:_|$)"
    r"|수량|금액|개수|가격"
)


def measure_named(name: str) -> bool:
    return bool(_MEASURE.search(_snake(name)))


# Each table's columns holding one value alone in the whole of what is linked (a game's
# purchases: game_id 2), by lowercased name: which group of a dictionary its codes are
# of, when the group's scope is such a column (Fixed). A sample showing one value says
# nothing of the rows it did not read: the table is read whole, or measured (fixed_sql).
Fixed = dict[str, dict[str, str]]


def _read_whole(table: TableProfile) -> bool:
    return (
        table.sample_percent >= 100
        and table.partition_rows is not None
        and table.sample_rows >= table.partition_rows
    )


def fixed_sql(table: TableProfile, names: list[str], where: str = "") -> str:
    """Each column's distinct values and its least, over the rows linked: one value
    alone where the count is 1."""
    reads = ", ".join(
        f"count(DISTINCT {ident(n)}), min(CAST({ident(n)} AS VARCHAR))" for n in names
    )
    return f"SELECT {reads} FROM {ident(table.database)}.{ident(table.table)}{where}"


def fixed_values(
    profiles: Iterable[TableProfile],
    query: Callable[[str], QueryResult] | None = None,
    filters: dict[str, str] | None = None,
    scopes: set[str] | None = None,
    errors: list[str] | None = None,
) -> Fixed:
    """The columns of one value alone (Fixed), of those named as a scope may be named
    (`scopes`, lowercased; None: any): the sample's one value, where the sample is the
    whole table; else measured with `query` (none given: not known, not fixed)."""
    found: Fixed = {}
    for p in profiles:
        table_id = f"{p.database}.{p.table}"
        sampled = {
            c.name: c.values[0].value
            for c in p.columns
            if c.distinct == 1
            and c.values_complete
            and len(c.values) == 1
            and (scopes is None or c.name.lower() in scopes)
        }
        if not sampled:
            continue
        if _read_whole(p):
            found[table_id] = {n.lower(): v for n, v in sampled.items()}
            continue
        if query is None:
            continue
        names = sorted(sampled)
        try:
            [row] = query(fixed_sql(p, names, (filters or {}).get(table_id, ""))).rows
        except (QueryFailed, ValueError) as error:
            if errors is not None:
                errors.append(f"{table_id}: {error}")
            continue
        measured = {
            n.lower(): sampled[n]
            for i, n in enumerate(names)
            if str(row[2 * i]) == "1" and row[2 * i + 1] == sampled[n]
        }
        if measured:
            found[table_id] = measured
    return found


def counts_quantities(values: Iterable[str]) -> bool:
    """Numbers of varying width, some past SHORT_NUMBER_DIGITS (5, 40, 1200): amounts
    or counts, or a sequence counted from 1, not codes, which a group writes at one
    width (10001, 10002). A quantity's values held by a group of order numbers name
    no order."""
    digits = [v.lstrip("-") for v in values]
    if not digits or not all(d.isdigit() for d in digits):
        return False
    widths = {len(d) for d in digits}
    return len(widths) > 1 and max(widths) > SHORT_NUMBER_DIGITS


def _own_keys(rows: list[list[str | None]], width: int) -> set[int]:
    """The columns of a dictionary's rows that are its own key: no value repeats in the
    whole table. A group of them is a part of the table's rows, not a list of codes
    (vendor ids under an address type): a reference to such a key joins it plainly."""
    keys = set()
    for i in range(width):
        values = [row[i] for row in rows if row[i] is not None]
        if len(values) >= 2 and len(set(values)) == len(values):
            keys.add(i)
    return keys


def dictionary_sql(table: TableProfile, where: str = "") -> str:
    columns = ", ".join(f"CAST({ident(c.name)} AS VARCHAR)" for c in table.columns)
    return (
        f"SELECT {columns} FROM {ident(table.database)}.{ident(table.table)}{where}"
        f" LIMIT {DICTIONARY_MAX_ROWS}"
    )


def _reads_other(group: dict[str, int], picked: dict[str, int], values: set[str]) -> bool:
    """Whether `group` reads another dictionary row than `picked` for one of `values`."""
    return any(v in group and group[v] != picked.get(v) for v in values)


def _ascii_identifier(profile: ColumnProfile) -> bool:
    return all(v.value.isascii() and " " not in v.value for v in profile.values)


def group_of(
    rel: Relationship,
    dictionary: TableProfile,
    rows: list[list[str | None]],
    columns: list[Column],
    markers: Markers | None = None,
    *,
    defined_values: DefinedValues | None = None,
    fixed: Fixed | None = None,
) -> Condition | None:
    """The group of a dictionary a key into it belongs to, when the key repeats across
    its groups (a country code of two games' lists) but not within one: a column fixed
    to one value under which the key is unique and which holds the child's values
    best (the least-held of its columns, the most), all but a few of those the table
    holds in any row (GROUP_HOLDS) unless the child's own table names it. None: no such
    group."""
    names = [c.name for c in dictionary.columns]
    position = {name: i for i, name in enumerate(names)}
    if any(p.parent not in position for p in rel.pairs):
        return None
    parents = [position[p.parent] for p in rel.pairs]
    marked = (markers or {}).get(f"{dictionary.database}.{dictionary.table}", {})
    defined = (defined_values or {}).get(f"{dictionary.database}.{dictionary.table}", {})
    by_name = {str(c): c for c in columns}
    child_ids = [f"{rel.child_table}.{p.child}" for p in rel.pairs]
    if any(c not in by_name or not by_name[c].values for c in child_ids):
        return None
    children = [by_name[c] for c in child_ids]
    own = (fixed or {}).get(rel.child_table, {})
    # Numbers of varying width are a count or an amount unless the child's table names
    # the group itself (an item id 1..N of the game its purchases hold): tested below.
    quantities = any(counts_quantities(child.values) for child in children)
    if quantities and any(measure_named(p.child) for p in rel.pairs):
        return None
    partition_keys = set(dictionary.partition.last if dictionary.partition else {})
    whole = whole_scopes(dictionary)
    listed = [
        child.values & {r[j] for r in rows} for child, j in zip(children, parents, strict=True)
    ]
    found: list[tuple[tuple[float, int, int], Condition]] = []
    for i, column in enumerate(dictionary.columns):
        if i in parents or not _scope_like(column):
            continue
        groups: dict[str, list[list[str | None]]] = defaultdict(list)
        for row in rows:
            held_value = row[i]
            if held_value is not None and not no_value(
                held_value,
                marked.get(column.name, frozenset()),
                defined.get(column.name, frozenset()),
            ):
                groups[held_value].append(row)
        # A column of groups is one under which the key is a key in its groups (at least
        # GROUPED_SHARE of those of two rows or more): the group and the key together key
        # the table, each group a list of codes. One under which it is unique in a few
        # small groups only (providers' gender within the two with 125 encounters) is no
        # group: the key is an attribute of its rows, and a row's name no code's.
        several = [m for m in groups.values() if len(m) >= 2]
        keyed = [m for m in several if len({tuple(r[j] for j in parents) for r in m}) == len(m)]
        if several and len(keyed) < GROUPED_SHARE * len(several):
            continue
        if whole and not split_into_lists(
            (len(m) for m in groups.values()), len(keyed) < len(several)
        ):
            continue
        for value, members in groups.items():
            keys = [tuple(r[j] for j in parents) for r in members]
            if len(set(keys)) != len(keys):
                continue  # the key repeats within the group too
            held = min(
                len(child.values & {r[j] for r in members}) / len(child.values)
                for child, j in zip(children, parents, strict=True)
            )
            if held < PARTIAL_CONTAINMENT:
                continue
            if own.get(column.name.lower()) != value and any(
                len(known & {r[j] for r in members}) < GROUP_HOLDS * len(known)
                for known, j in zip(listed, parents, strict=True)
            ):
                continue
            preference = (held, int(column.name in partition_keys), -len(members))
            found.append((preference, Condition(column=column.name, value=value)))
    found.sort(key=lambda f: f[0], reverse=True)
    if quantities:
        found = [f for f in found if own.get(f[1].column.lower()) == f[1].value]
    if not found:
        return None
    # Two groups holding the child's values alike are not chosen between: which the
    # key belongs to is not measured, only guessed (another column naming the same
    # groups, a group id and its name, is the same group: one of them is kept).
    rivals = [f for f in found if f[0][0] == found[0][0][0]]
    kept = {_members(rows, position[c.column], c.value) for _, c in rivals}
    return found[0][1] if len(kept) == 1 else None


def _members(rows: list[list[str | None]], index: int, value: str) -> frozenset[int]:
    return frozenset(n for n, row in enumerate(rows) if row[index] == value)


# A group of a dictionary: its scope (the columns fixed), their values, its code column.
GroupKey = tuple[tuple[int, ...], tuple[str, ...], int]


def _owned(names: list[str], key: GroupKey, own: dict[str, str]) -> bool:
    """Whether a child's table holds the group's scope, each column alone at its value
    (a game's purchases, game_id 2, of the items of game 2)."""
    scope, scope_values, _ = key
    return all(own.get(names[i].lower()) == v for i, v in zip(scope, scope_values, strict=True))


def scoped_candidates(
    columns: list[Column],
    dictionary: TableProfile,
    rows: list[list[str | None]],
    joined: set[tuple[str, str]],
    markers: Markers | None = None,
    ambiguous: list[str] | None = None,
    held: dict[str, set[str]] | None = None,
    *,
    defined_values: DefinedValues | None = None,
    fixed: Fixed | None = None,
) -> list[Relationship]:
    """Child domains that are the codes of one group of a dictionary table.

    A group is a scope: one column (or the table's categorical partition keys
    together) fixed to one value. Within the group the codes must be unique. A small
    complete child domain contained in one group joins with that group as a condition.
    `joined` holds (child column, parent table) pairs already related by a plain key.

    A child of numbers takes its group only when the evidence picks it: the Wilson lower
    bound of the group's share of its values above the share of every rival, a group
    that would read another dictionary row (another label) for a value it holds (5 of 5
    against 1 of 5 picks; 3 of 3 against another 3 of 3, or 2 of 3, does not). A group
    holding a code twice is no rival: no value is read through it, its row not one (an
    attribute of every row, a use flag of Y, holds every code twice over; counted, every
    column of numbers would be ambiguous, 324 such groups on one warehouse's dictionary). Numbers
    are codes of many groups alike (10001), so neither the first group nor the smallest
    is taken for it: the column takes none, appended to `ambiguous` (DOMAIN_AMBIGUOUS
    and the column), and stays a plain code.

    Groups ranking alike for a child are chosen between the same way in every run
    (tie_break): first one whose scope value the child's table holds (`held`: each
    table's profiled values, a service id beside its codes), then the least scope value.
    """
    names = [c.name for c in dictionary.columns]
    table_id = f"{dictionary.database}.{dictionary.table}"
    known = (markers or {}).get(table_id, {})
    marked = [known.get(name, frozenset()) for name in names]
    defined = [(defined_values or {}).get(table_id, {}).get(name, frozenset()) for name in names]
    position = {name: i for i, name in enumerate(names)}
    single = [(i,) for i, c in enumerate(dictionary.columns) if _scope_like(c)]
    partition_keys = tuple(
        position[k]
        for k in (dictionary.partition.last if dictionary.partition else {})
        if k in position
    )
    scopes: list[tuple[int, ...]] = [
        *single,
        *([partition_keys] if len(partition_keys) > 1 else []),
    ]
    own_keys = _own_keys(rows, len(names))
    codes = [
        i
        for i, c in enumerate(dictionary.columns)
        if _key_like(c) and c.distinct > 1 and i not in own_keys and c.name not in SYSTEM
    ]

    def preference(scope: tuple[int, ...]) -> tuple[int, int]:
        """Partition keys first, then identifier-like columns (ids over display names)."""
        in_partition = all(i in partition_keys for i in scope)
        identifier = all(_ascii_identifier(dictionary.columns[i]) for i in scope)
        return (int(in_partition), int(identifier))

    # Each group: its codes, each with the dictionary row it reads (a code twice in one
    # group reads two: the group is duplicated, and no key into it).
    groups: dict[GroupKey, dict[str, int]] = defaultdict(dict)
    duplicated: set[GroupKey] = set()
    for at, row in enumerate(rows):
        for scope in scopes:
            scope_values = tuple(
                v
                for i in scope
                if (v := row[i]) is not None and not no_value(v, marked[i], defined[i])
            )
            if len(scope_values) != len(scope):
                continue
            for c_index in codes:
                code = row[c_index]
                if c_index in scope or code is None:
                    continue
                key = (scope, scope_values, c_index)
                if code in groups[key]:
                    duplicated.add(key)
                groups[key][code] = at
    # A scope under which a code column is a key in few of its groups is no column of
    # groups of that code, as group_of reads it (GROUPED_SHARE of those of two rows or
    # more): the code is an attribute of the rows, unique among a few of them (a region
    # among the users of one rare service). One of a table of entities (whole_scopes)
    # must split all of it into lists. Either way none of its groups of that column is
    # one.
    sizes: dict[tuple[tuple[int, ...], int], list[int]] = defaultdict(list)
    several: dict[tuple[tuple[int, ...], int], list[bool]] = defaultdict(list)
    for key, group in groups.items():
        pair = (key[0], key[2])
        sizes[pair].append(len(group))
        if len(group) >= 2 or key in duplicated:
            several[pair].append(key not in duplicated)
    repeated = {(scope, c_index) for scope, _, c_index in duplicated}
    whole = whole_scopes(dictionary)
    unsplit = {
        pair
        for pair, counts in sizes.items()
        if (whole and not split_into_lists(counts, pair in repeated))
        or (several[pair] and sum(several[pair]) < GROUPED_SHARE * len(several[pair]))
    }
    duplicated |= {key for key in groups if (key[0], key[2]) in unsplit}
    held_by = held or {}

    def tie_break(child: Column, key: GroupKey) -> tuple[int, tuple[str, ...], int]:
        """Among groups ranking alike: one whose scope values the child's table holds,
        then the least scope values, then the code column: never the order the
        dictionary's rows came back in (a read has none)."""
        _, scope_values, c_index = key
        own = sum(v in held_by.get(child.table_id, set()) for v in scope_values)
        return (-own, scope_values, c_index)

    # A child is compared with the groups holding one of its values alone: a group that
    # shares none ranks nowhere and is no rival. Each group's place among the groups as
    # the rows made them breaks what tie_break leaves tied, as a sort of them all would
    # keep it; and whether its codes are all numbers is read once. Every group sorted
    # again for every child, 71 dictionaries took minutes of a 953-column link.
    made = {key: n for n, key in enumerate(groups)}
    numbers = {key: all(v.lstrip("-").isdigit() for v in group) for key, group in groups.items()}
    holding: dict[str, list[GroupKey]] = defaultdict(list)
    for key, group in groups.items():
        if key not in duplicated:
            for code in group:
                holding[code].append(key)

    found = []
    for child in columns:
        if child.table_id == table_id or not child.complete or len(child.values) < 2:
            continue
        quantities = counts_quantities(child.values)
        if quantities and measure_named(child.name):
            continue
        if (str(child), table_id) in joined:
            continue
        own = (fixed or {}).get(child.table_id, {})

        best = None
        mine = None
        shares: list[tuple[float, dict[str, int]]] = []
        short = short_numbers(child.values)
        sharing = Counter(key for value in child.values for key in holding.get(value, ()))
        for key in sorted(sharing, key=lambda k: (tie_break(child, k), made[k])):
            group = groups[key]
            if short and numbers[key]:
                continue
            shared = sharing[key]
            share = shared / len(child.values)
            shares.append((share, group))
            if shared >= 2 and share >= 0.9:
                rank = (share, preference(key[0]), -len(group))
                if best is None or rank > best[0]:
                    best = (rank, key, shared, share)
                if _owned(names, key, own) and (mine is None or rank > mine[0]):
                    mine = (rank, key, shared, share)
        if mine is not None:
            # The child's own table says which group its codes are of: no rival guessed
            # between (ids 1..N of every game's items alike), and numbers of any width
            # are that group's ids.
            best = mine
        elif quantities:
            # Numbers of varying width no table names the group of: a count or an
            # amount, or a sequence of the child's own (5, 40, 1200), not codes.
            continue
        elif best and all(v.lstrip("-").isdigit() for v in child.values):
            # A rival reads another row than the picked group for a value the column holds
            # (another label): a group reading the same rows (the same group named by its
            # id or its name, a level of a hierarchy over or under it) is no rival.
            picked = groups[best[1]]
            low = wilson(best[2], len(child.values))[0]
            if any(
                share >= low and _reads_other(group, picked, child.values)
                for share, group in shares
            ):
                if ambiguous is not None:
                    ambiguous.append(f"{DOMAIN_AMBIGUOUS} {child}")
                best = None
        if best:
            _, (scope, scope_values, c_index), shared, share = best
            found.append(
                Relationship(
                    child_table=child.table_id,
                    parent_table=table_id,
                    pairs=[Pair(child=child.name, parent=names[c_index])],
                    evidence=[
                        Evidence(
                            child=str(child),
                            parent=f"{table_id}.{names[c_index]}",
                            shared=shared,
                            containment=round(share, 4),
                            sketch_level=0,
                        )
                    ],
                    parent_conditions=[
                        Condition(column=names[i], value=v)
                        for i, v in zip(scope, scope_values, strict=True)
                    ],
                )
            )
    return found


def plain_keys_over_groups(relationships: list[Relationship]) -> list[Relationship]:
    """A column joined plainly to a key (N:1 or 1:1, no condition) is that key's reference:
    a group of a dictionary also holding its values (vendor ids under one address type)
    is a coincidence of the values, dropped. Run once the joins are confirmed, so that
    a plain join left unconfirmed (a parent of few keys) keeps the group's."""
    plain = {
        (r.child_table, r.pairs[0].child)
        for r in relationships
        if r.status == "join"
        and len(r.pairs) == 1
        and not r.parent_conditions
        and r.cardinality in ("N:1", "1:1")
    }
    return [
        r
        for r in relationships
        if not (
            r.parent_conditions and len(r.pairs) == 1 and (r.child_table, r.pairs[0].child) in plain
        )
    ]
