"""The values a column is compared by (link, steps 2 and 4): a large domain's hash sketch,
read over the whole partition below one threshold in every table; a sketch too thin beside
a far larger key looked up in the key's column exactly; values held by many columns
dropped from comparison (part of link).
"""

import hashlib
import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.link_columns import Column, sketch_shift
from core.analysis.link_keys import _numeric, names_agree, row_numbers
from core.analysis.profile import Shape, ident, literal
from core.sources.json_files import SYSTEM

MIN_SHARED = 3
SPREAD_SHARE = 0.03
SPREAD_MIN, SPREAD_MAX = 4, 25
_MIN64 = -(2**63)


def hash64(value: str) -> int:
    """Signed 64-bit prefix of md5, matching Athena's from_big_endian_64(substr(md5(..),1,8))."""
    return int.from_bytes(
        hashlib.md5(value.encode(), usedforsecurity=False).digest()[:8], "big", signed=True
    )


def sketch_limit(shift: int) -> int:
    """Values with hash64 <= limit are kept at `shift`; limits nest as shift grows."""
    kept: int = 2 ** (64 - shift)
    return _MIN64 + kept - 1


# A sketch keeps at most this many values of a column, the lowest hashes: a column whose
# values the sample underestimated (device ids seen twice each) would otherwise return
# thousands and cut the others short at the rows a source query returns (50,000,
# adapters.warehouse.analysis.source_query). SKETCH_COLUMNS: columns per sketch query, so a
# query's rows stay under it.
SKETCH_CAP = 4096
SKETCH_COLUMNS = 11


def sketch_sql(database: str, table: str, where: str, columns: list[Column]) -> str:
    """Per column, the values whose hash falls under its level, over the whole partition:
    the SKETCH_CAP lowest of them."""
    keys = ", ".join(literal(c.name) for c in columns)
    casts = ", ".join(f"CAST({ident(c.name)} AS VARCHAR)" for c in columns)
    selected = ", ".join(ident(c.name) for c in columns)
    limits = " ".join(f"WHEN {literal(c.name)} THEN {sketch_limit(c.shift)}" for c in columns)
    return (
        f"WITH s AS (SELECT {selected} FROM {ident(database)}.{ident(table)}{where}), "
        "u AS (SELECT m.k, m.v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        "WHERE m.v IS NOT NULL AND length(m.v) BETWEEN 1 AND 100), "
        "hashed AS (SELECT DISTINCT k, v, "
        "from_big_endian_64(substr(md5(to_utf8(v)), 1, 8)) AS h FROM u), "
        f"kept AS (SELECT k, v, h FROM hashed WHERE h <= CASE k {limits} END) "
        "SELECT k, v FROM (SELECT k, v, row_number() OVER (PARTITION BY k ORDER BY h) AS n "
        f"FROM kept) WHERE n <= {SKETCH_CAP}"
    )


def _coarsened(column: Column) -> None:
    """A sketch that came back full holds the lowest hashes only: kept at the finest level
    all of whose values it holds (levels nest, so it compares as any other)."""
    highest = max(hash64(v) for v in column.values)
    shift = column.shift + 1
    while sketch_limit(shift) > highest:
        shift += 1
    column.shift = shift
    column.values = {v for v in column.values if hash64(v) <= sketch_limit(shift)}
    column.distinct = max(len(column.values), 1) << shift


def fill_sketches(
    columns: list[Column], filters: dict[str, str], query: Callable[[str], QueryResult]
) -> list[str]:
    """Read the hash sketch of every large column, one query per table, in parallel."""
    errors: list[str] = []
    unread: set[str] = set()  # columns whose sketch query failed: not read again

    def read(group: list[Column]) -> None:
        table_id = group[0].table_id
        database, table = table_id.split(".", 1)
        try:
            result = query(sketch_sql(database, table, filters.get(table_id, ""), group))
        except QueryFailed as error:
            errors.append(f"sketch {table_id}: {error}")
            unread.update(str(c) for c in group)
            return
        found: dict[str, set[str]] = defaultdict(set)
        of = {c.name: c for c in group}
        for name, value in result.rows:
            if name in of and of[name].keeps(value):
                found[name].add(value)
        for column in group:
            column.values = found[column.name]
            if len(column.values) >= SKETCH_CAP:
                _coarsened(column)

    def read_all(chosen: list[Column]) -> None:
        by_table: dict[str, list[Column]] = defaultdict(list)
        for column in chosen:
            by_table[column.table_id].append(column)
        groups = [
            group[start : start + SKETCH_COLUMNS]
            for group in by_table.values()
            for start in range(0, len(group), SKETCH_COLUMNS)
        ]
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(read, groups))

    read_all([c for c in columns if not c.complete])
    # A sample that saw no value twice (a player per row of a table of holdings) estimates
    # as many values as rows, and the sketch then keeps a few of them: the few say how
    # many there are (each kept stands for 2^shift), and are read again at that level.
    thin = []
    for column in columns:
        if column.complete or not column.shift or len(column.values) >= THIN_SKETCH:
            continue
        if str(column) in unread:
            continue
        held = max(len(column.values), 1) << column.shift
        finer = sketch_shift(held)
        if finer < column.shift:
            column.shift, column.distinct = finer, held
            thin.append(column)
    read_all(thin)
    return errors


# Compared at the coarser of two levels, a small domain's sketch keeps few values beside a
# large key's (a few thousand players against millions): fewer than this, and the child's
# own sketch is looked up in the parent exactly, where the child's name points at the
# parent's key (a lookup scans the parent's column again; the values then decide).
# LOOKUP_VALUES: values per lookup query.
THIN_SKETCH = 16
LOOKUP_VALUES = 5000

Lookups = dict[tuple[str, str], tuple[int, float]]


def lookup_sql(
    database: str, table: str, where: str, columns: list[Column], values: list[str]
) -> str:
    """Per column, which of `values` it holds, over the whole partition."""
    keys = ", ".join(literal(c.name) for c in columns)
    casts = ", ".join(f"CAST({ident(c.name)} AS VARCHAR)" for c in columns)
    selected = ", ".join(ident(c.name) for c in columns)
    return (
        f"WITH s AS (SELECT {selected} FROM {ident(database)}.{ident(table)}{where}), "
        "u AS (SELECT m.k, m.v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        "WHERE m.v IS NOT NULL) "
        f"SELECT DISTINCT k, v FROM u WHERE v IN ({', '.join(literal(v) for v in values)})"
    )


def _thin_at(child: Column, parent: Column) -> bool:
    """Whether the child's sketch, compared at the parent's coarser level, keeps too few
    values to tell whether the parent holds them."""
    if child.table_id == parent.table_id or parent.complete:
        return False
    if not parent.unique or parent.shift <= child.shift or len(child.values) < MIN_SHARED:
        return False
    if child.shape is not None and parent.shape is not None and child.shape != parent.shape:
        return False
    limit = sketch_limit(parent.shift)
    return sum(hash64(v) <= limit for v in child.values) < THIN_SKETCH


def _thin(child: Column, parent: Column, own: frozenset[str]) -> bool:
    """_thin_at, the child's name pointing at the parent."""
    return _thin_at(child, parent) and names_agree(child, parent, own)


def look_up_named(
    pairs: Sequence[tuple[Column, Column]],
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
) -> tuple[Lookups, list[str]]:
    """look_up_thin's reading for pairs a short name suggests (link_suggestions): those of
    them whose sketches are too thin to compare."""
    return _looked_up([pair for pair in pairs if _thin_at(*pair)], filters, query)


def _looked_up(
    pairs: list[tuple[Column, Column]],
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
) -> tuple[Lookups, list[str]]:
    """Each pair's child values looked up in its parent's column: one query per parent
    table (and per LOOKUP_VALUES values)."""
    wanted: dict[str, dict[str, Column]] = defaultdict(dict)
    asked: dict[str, set[str]] = defaultdict(set)
    for child, parent in pairs:
        wanted[parent.table_id][parent.name] = parent
        asked[parent.table_id] |= child.values
    held: dict[str, set[str]] = defaultdict(set)  # parent column -> values found
    errors: list[str] = []

    def read(table_id: str) -> None:
        database, table = table_id.split(".", 1)
        group = list(wanted[table_id].values())
        values = sorted(asked[table_id])
        for start in range(0, len(values), LOOKUP_VALUES):
            part = values[start : start + LOOKUP_VALUES]
            sql = lookup_sql(database, table, filters.get(table_id, ""), group, part)
            try:
                rows = query(sql).rows
            except QueryFailed as error:
                errors.append(f"lookup {table_id}: {error}")
                return
            for name, value in rows:
                assert value is not None  # the lookup reads no NULL
                held[f"{table_id}.{name}"].add(value)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(read, wanted))
    found: Lookups = {}
    for child, parent in pairs:
        shared = len(child.values & held[str(parent)])
        found[(str(child), str(parent))] = (shared, shared / len(child.values))
    return found, errors


# A candidate whose child holds at least MIN_SHARED values, this share found in the
# parent's key (link_relationships.MIN_CONTAINMENT): its table's other columns may be
# other roles of the same key (look_up_roles).
ROLE_CONTAINMENT = 0.5
# Role lookups a run makes, at most (pairs): the link stage's time is its rounds'.
MAX_ROLE_LOOKUPS = 200


def look_up_roles(
    columns: list[Column],
    keyed: Sequence[tuple[Column, Column, object]],
    looked_up: Lookups,
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
) -> tuple[Lookups, list[str]]:
    """A key a child names in two roles (flights' origin and dest, both airports' codes):
    where one column of a table is a candidate of a parent's key (`keyed`, found in it at
    ROLE_CONTAINMENT), the table's other columns of text codes too thin for the key's
    sketch (_thin_at) are looked up in it, however their names read: one lookup per
    parent table, after the candidates, from those candidates only (MAX_ROLE_LOOKUPS
    pairs). Never a number (1 to 7 is in every key counted from 1), nor an importer's
    structural column (its row and parent keys join by structure, not role)."""
    by_table: dict[str, list[Column]] = defaultdict(list)
    for column in columns:
        by_table[column.table_id].append(column)
    pairs: list[tuple[Column, Column]] = []
    seen: set[tuple[str, str]] = set(looked_up)
    for found, parent, evidence in sorted(keyed, key=lambda k: (str(k[0]), str(k[1]))):
        shared = getattr(evidence, "shared", 0)
        share = getattr(evidence, "containment", 0.0)
        if shared < MIN_SHARED or share < ROLE_CONTAINMENT or parent.name in SYSTEM:
            continue
        for other in by_table[found.table_id]:
            pair = (str(other), str(parent))
            if (
                other is found
                or pair in seen
                or other.name in SYSTEM
                or _numeric(other)
                or not _thin_at(other, parent)
            ):
                continue
            seen.add(pair)
            pairs.append((other, parent))
            if len(pairs) >= MAX_ROLE_LOOKUPS:
                break
        if len(pairs) >= MAX_ROLE_LOOKUPS:
            break
    if not pairs:
        return {}, []
    return _looked_up(pairs, filters, query)


def look_up_thin(
    columns: list[Column], filters: dict[str, str], query: Callable[[str], QueryResult]
) -> tuple[Lookups, list[str]]:
    """(child, parent) -> (shared, share of the child's sketch the parent holds), for the
    pairs whose sketches are too thin at a common level: the child's own sketch looked up
    in the parent's column, one query per parent table (and per LOOKUP_VALUES values)."""
    pairs: list[tuple[Column, Column]] = []
    own = row_numbers(columns)
    # Only coarser, incomplete unique parents of a compatible shape can need a lookup.
    # No name filter here: _thin still uses the existing evidence, including aliases.
    parents: dict[Shape | None, list[tuple[int, int]]] = defaultdict(list)
    for index, parent in enumerate(columns):
        if parent.unique and not parent.complete:
            parents[parent.shape].append((parent.shift, index))
    for group in parents.values():
        group.sort()
    for child in columns:
        if len(child.values) < MIN_SHARED:
            continue
        shapes = parents.keys() if child.shape is None else (None, child.shape)
        candidates: list[int] = []
        for shape in shapes:
            group = parents.get(shape, [])
            start = bisect_right(group, (child.shift, len(columns)))
            candidates.extend(index for _, index in group[start:])
        for index in sorted(candidates):
            parent = columns[index]
            if _thin(child, parent, own):
                pairs.append((child, parent))
    return _looked_up(pairs, filters, query)


# An identifier: a UUID, or a long token of letters and digits. Held by many columns it
# is one subject's key every table names (a patient's id in each of a record's tables),
# not a value that says nothing ("0", "Y").
_IDENTIFIER = re.compile(
    r"^(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"|(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{16,})$"
)


def identifier_like(value: str) -> bool:
    return bool(_IDENTIFIER.match(value))


def drop_widespread(columns: list[Column]) -> list[str]:
    """The values held by more columns than a share of them (SPREAD_SHARE), dropped from
    comparison: they say nothing of a reference ("0", "1", "Y"). Never an identifier
    (identifier_like): one many tables name is a hub's key."""
    holders: dict[str, int] = defaultdict(int)
    for column in columns:
        if column.complete:
            for value in column.values:
                if not identifier_like(value):
                    holders[value] += 1
    limit = max(SPREAD_MIN, min(int(len(columns) * SPREAD_SHARE), SPREAD_MAX))
    widespread = {v for v, n in holders.items() if n > limit}
    for column in columns:
        column.values -= widespread
    return sorted(widespread)


def compare(child: Column, parent: Column) -> tuple[int, float]:
    """(shared values, share of the child's values found in the parent), at a common level."""
    shift = max(child.shift, parent.shift)
    limit = sketch_limit(shift)
    a = child.values if shift == 0 else {v for v in child.values if hash64(v) <= limit}
    b = parent.values if shift == 0 else {v for v in parent.values if hash64(v) <= limit}
    if not a:
        return 0, 0.0
    shared = len(a & b)
    return shared, shared / len(a)
