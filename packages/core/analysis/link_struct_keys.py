"""Composite keys an importer flattened from one key field, a table's time-and-entity keys
counted (time_entity_sets), and the joins they propose.

A document store keys a record by a struct (`_id: {model, build, code, patch}`); the
importer writes it as one column a leaf (id_model, id_build, id_code, id_patch, the
convention sources/json_files.py writes, and a warehouse copy of a document store keeps),
beside its own row key `_record_id`. The struct is the record's business key, and another
table naming the same record holds the same attributes as columns of their own (model,
build, sales_code, patch). No one column of the struct is unique, so the link stage's
own candidates (a child's values contained in a parent's unique ones) never form it, and
a composite is formed from values only toward reference tables
(link_relationships.composites).

Here each such struct of a table holding the importer's row key (struct_keys: a column
group `<field>_<leaf>` whose field is a key word, KEY_FIELDS) proposes, toward it, every
table holding a column for each of its leaves (struct_candidates): one alike by name (the
leaf's name, or one ending in it: sales_code for code, as link_declared reads names),
else the one sharing the most profiled values with it. Every part must share a profiled
value with its leaf. Each is a candidate only: measured and judged as any (the fan-out
reads the parent whole, so the struct is counted unique over all its rows, and the child's
tuples found in it are counted). The table's key step counts the struct too
(verify.verify_keys) as its IRI keys read it (NULL as ''): unique so, it is the table's
composite key in the knowledge (unique_sets).
"""

from collections.abc import Callable, Sequence

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.link_declared import _alike, _norm
from core.analysis.link_relationships import NEAR_UNIQUE_SHARE, Evidence, Pair, Relationship
from core.analysis.profile import ColumnProfile, TableProfile, ident
from core.query.join_contract import comparison_supported
from core.sources.json_files import ROW_ID, SYSTEM

# The fields whose struct is a record's key: `_id` (written id_*), key, pk and their kind.
KEY_FIELDS = frozenset({"id", "key", "pk", "uid", "oid", "guid", "uuid"})
# A struct of more leaves than this is a record, not a key.
MAX_STRUCT_KEY = 8
# A part found by its values alone shares at least this many with its leaf, and as many
# as this share of the fewer of the two (MIN_VALUE_SHARE): a name says more than values.
MIN_VALUE_SHARED = 8
MIN_VALUE_SHARE = 0.5
# Types a key's leaf is not: a list or a map is no value to meet another's.
_NOT_KEYS = ("array", "map", "struct", "row")


def _leafy(type_: str) -> bool:
    return bool(type_) and not type_.lower().startswith(_NOT_KEYS)


def struct_keys(columns: Sequence[tuple[str, str]]) -> list[list[str]]:
    """The groups of columns (name, type), in their order, that one key field's struct
    was flattened into, on a table holding the importer's row key: `<field>_<leaf>` of
    a field in KEY_FIELDS (a leading underscore dropped: _id is written id), two leaves
    at least, MAX_STRUCT_KEY at most, each a plain value."""
    names = {name for name, _ in columns}
    if ROW_ID not in names:
        return []
    groups: dict[str, list[str]] = {}
    for name, type_ in columns:
        if name in SYSTEM or "_" not in name.lstrip("_"):
            continue
        field, leaf = name.lstrip("_").split("_", 1)
        if field in KEY_FIELDS and leaf and _leafy(type_):
            groups.setdefault(field, []).append(name)
    return [g for g in groups.values() if 2 <= len(g) <= MAX_STRUCT_KEY]


def _leaf(column: str) -> str:
    return _norm(column.lstrip("_").split("_", 1)[1])


def _values(column: ColumnProfile, held: dict[int, set[str]]) -> set[str]:
    """Every value the profile knows of the column, read once a run (`held`)."""
    found = held.get(id(column))
    if found is None:
        found = held[id(column)] = {v.value for v in column.listed()}
    return found


# A leaf's columns weighed, at most: its best few by name, else by values.
MAX_OPTIONS = 4

Option = tuple[
    int, int, str, float
]  # (tier: 0 same name, 1 ending in it, 2 values; shared, column, share)


def _options(
    leaf: ColumnProfile,
    child: TableProfile,
    values: dict[int, set[str]],
    name: str | None = None,
) -> list[Option]:
    """The child's columns one leaf may be (module docstring), best first, whatever the
    other leaves take: those of its name (the same name, then one ending in it), each
    sharing a profiled value with it; only where none is alike by name, those sharing
    the most values (MIN_VALUE_SHARED, MIN_VALUE_SHARE). Ties by the column's name.
    `name`: the leaf's name compared (a struct's leaf, its field's prefix dropped, unless
    said: a counted key's column is its whole name)."""
    held = _values(leaf, values)
    comparable = [
        c
        for c in child.columns
        if c.name not in SYSTEM
        and _leafy(c.type)
        and comparison_supported(c.type, leaf.type)
        and comparison_supported(leaf.type, c.type)
    ]

    def shared(column: ColumnProfile) -> tuple[int, float]:
        theirs = _values(column, values)
        both = len(held & theirs)
        fewer = min(len(held), len(theirs))
        return both, both / fewer if fewer else 0.0

    name = _leaf(leaf.name) if name is None else _norm(name)
    tiers = {
        c.name: 0 if _norm(c.name) == name else 1
        for c in comparable
        if _norm(c.name) == name or _alike(name, _norm(c.name))
    }
    found: list[Option] = []
    for column in comparable:
        count, share = shared(column)
        if tiers:
            if column.name in tiers and count:
                found.append((tiers[column.name], count, column.name, share))
        elif count >= MIN_VALUE_SHARED and share >= MIN_VALUE_SHARE:
            found.append((2, count, column.name, share))
    found.sort(key=lambda o: (o[0], -o[1], o[2]))
    return found[:MAX_OPTIONS]


def _assigned(options: dict[str, list[Option]]) -> dict[str, Option] | None:
    """One column for every leaf, no column twice, chosen as a set (never in the order the
    leaves stand): the fewest weaker tiers, then the most values shared, then the
    smallest column names in the leaves' name order. None when no column fits a leaf."""
    leaves = sorted(options)
    best: tuple[tuple[int, int, tuple[str, ...]], dict[str, Option]] | None = None

    def walk(at: int, chosen: dict[str, Option], used: set[str]) -> None:
        nonlocal best
        if at == len(leaves):
            rank = (
                sum(o[0] for o in chosen.values()),
                -sum(o[1] for o in chosen.values()),
                tuple(chosen[leaf][2] for leaf in leaves),
            )
            if best is None or rank < best[0]:
                best = (rank, dict(chosen))
            return
        leaf = leaves[at]
        for option in options[leaf]:
            if option[2] not in used:
                chosen[leaf] = option
                walk(at + 1, chosen, used | {option[2]})
                del chosen[leaf]

    walk(0, {}, set())
    return best[1] if best else None


def _proposed(
    parent: TableProfile,
    key: list[str],
    profiles: Sequence[TableProfile],
    values: dict[int, set[str]],
    whole_names: bool,
) -> list[Relationship]:
    """A composite key of `parent` proposed from every other table holding a column for
    each of its parts (_assigned), the parts in their names' order."""
    by_name = {c.name: c for c in parent.columns}
    found: list[Relationship] = []
    for child in profiles:
        if child is parent:
            continue
        chosen = _assigned(
            {
                leaf: _options(by_name[leaf], child, values, leaf if whole_names else None)
                for leaf in key
            }
        )
        if chosen is None:
            continue
        found.append(
            Relationship(
                child_table=f"{child.database}.{child.table}",
                parent_table=f"{parent.database}.{parent.table}",
                pairs=[Pair(child=chosen[leaf][2], parent=leaf) for leaf in sorted(key)],
                evidence=[
                    Evidence(
                        child=chosen[leaf][2],
                        parent=leaf,
                        shared=chosen[leaf][1],
                        containment=round(chosen[leaf][3], 4),
                        sketch_level=0,
                    )
                    for leaf in sorted(key)
                ],
            )
        )
    return found


def struct_candidates(profiles: Sequence[TableProfile]) -> list[Relationship]:
    """The joins each flattened key struct proposes toward its table (module docstring):
    one per other table holding a column for each of its leaves (_assigned). Not
    directed: the measurement says whether the struct is a key."""
    found: list[Relationship] = []
    values: dict[int, set[str]] = {}
    for parent in profiles:
        for key in struct_keys([(c.name, c.type) for c in parent.columns]):
            found += _proposed(parent, key, profiles, values, whole_names=False)
    return found


# A table's time-and-entity keys (a station's hourly reading: origin and time_hour): a
# column of times, and a column of few codes (MAX_ENTITY_VALUES, its sample complete),
# counted at most MAX_COUNTED_SETS of them a table.
TIME_TYPES = ("timestamp", "date")
MAX_ENTITY_VALUES = 40
MAX_COUNTED_SETS = 6


def _keyed_alone(profile: TableProfile) -> bool:
    """Whether one column of the table is one a row in its sample: a single-column key may
    be it, and a composite is not looked for."""
    rows = profile.sample_rows or profile.partition_rows or 0
    return any(c.non_null == rows > 0 and c.distinct == c.non_null for c in profile.columns)


def time_entity_sets(profile: TableProfile) -> list[list[str]]:
    """The (time column, entity column) pairs a table with no single-column key is counted
    by (module docstring of TIME_TYPES), in the table's column order."""
    if _keyed_alone(profile):
        return []
    times = [
        c.name
        for c in profile.columns
        if c.name not in SYSTEM and c.type.lower().startswith(TIME_TYPES) and c.non_null
    ]
    entities = [
        c.name
        for c in profile.columns
        if c.name not in SYSTEM
        and comparison_supported(c.type, "string")
        and c.values_complete
        and 2 <= c.distinct <= MAX_ENTITY_VALUES
    ]
    return [[t, e] for t in times for e in entities][:MAX_COUNTED_SETS]


def time_entity_sql(profile: TableProfile, sets: list[list[str]], where: str) -> str:
    """One read of the whole table (or its partition, `where`): its rows, and each set's
    distinct tuples and rows with a part NULL."""
    parts = []
    for columns in sets:
        tuple_ = ", ".join(ident(c) for c in columns)
        nulls = " OR ".join(f"{ident(c)} IS NULL" for c in columns)
        parts += [f"count(DISTINCT ROW({tuple_}))", f"count_if({nulls})"]
    return (
        f"SELECT count(*), {', '.join(parts)} "
        f"FROM {ident(profile.database)}.{ident(profile.table)}{where}"
    )


def counted_keys(
    profiles: Sequence[TableProfile],
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
) -> tuple[dict[str, list[list[str]]], list[str]]:
    """Table -> its time-and-entity sets counted unique over every row, or all but unique
    (NEAR_UNIQUE_SHARE), no part NULL; and the reads that failed."""
    found: dict[str, list[list[str]]] = {}
    errors: list[str] = []
    for profile in profiles:
        sets = time_entity_sets(profile)
        if not sets:
            continue
        table_id = f"{profile.database}.{profile.table}"
        try:
            row = [
                int(v or 0)
                for v in query(time_entity_sql(profile, sets, filters.get(table_id, ""))).rows[0]
            ]
        except QueryFailed as error:
            errors.append(f"composite key {table_id}: {error}")
            continue
        rows, counts = row[0], row[1:]
        # Unique, or all but (link_relationships.near_unique: a few keys held twice, the
        # join's measurement then says whether it is one, and the join says so).
        unique = [
            columns
            for columns, distinct, nulls in zip(sets, counts[::2], counts[1::2], strict=True)
            if rows > 0 and nulls == 0 and rows - distinct <= NEAR_UNIQUE_SHARE * distinct
        ]
        if unique:
            found[table_id] = unique
    return found, errors


def counted_candidates(
    profiles: Sequence[TableProfile], keys: dict[str, list[list[str]]]
) -> list[Relationship]:
    """The joins a table's counted composite keys propose: from every other table holding
    a column of each part's name (or ending in it), else of its values (_options)."""
    found: list[Relationship] = []
    values: dict[int, set[str]] = {}
    for parent in profiles:
        for key in keys.get(f"{parent.database}.{parent.table}", []):
            found += _proposed(parent, key, profiles, values, whole_names=True)
    return found
